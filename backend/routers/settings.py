from typing import Any, Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from backend.adapters.charge_capture import parse_capture
from backend.adapters.firefly_app import (
    FireflyAppAdapter,
    _assert_readonly_firefly_url,
    build_journey_url_from_status,
)
from backend.adapters.http_generic import GenericHTTPAdapter
from backend.db import get_all_settings, get_db, get_setting, set_setting
from backend.models import (
    AdapterConfigUpdate,
    BatteryConfigUpdate,
    GeofenceCreate,
    NotifyConfigUpdate,
)
from backend.security import (
    TOKEN_MIN_LENGTH,
    generate_access_token,
    get_access_token,
    preserve_secret,
    redact_settings,
    verify_token,
    write_token_file,
)
from backend.services.battery_profile import apply_pack, battery_status
from backend.services.charge_ledger import upsert_charge_window, upsert_official_charge_order
from backend.services.collector import collector
from backend.services.geocoder import test_geocode_config
from backend.services.notifier import send_notification

router = APIRouter(prefix="/api/v1/settings", tags=["settings"])

# 通知推送里属于密钥的字段：读设置时被脱敏，写回时必须识别掩码，否则会被覆盖成 ****xxxx
_NOTIFY_SECRET_FIELDS = ("bark_url", "wecom_webhook", "serverchan_key", "custom_webhook_url")

# http_config.headers 里属于凭据的请求头（小写比较）
_SENSITIVE_HEADER_NAMES = ("authorization", "x-api-key", "api-key", "x-auth-token", "token", "cookie")


def _merge_masked_headers(
    old_headers: dict[str, Any], new_headers: dict[str, Any]
) -> dict[str, Any]:
    """合并回传的 http_config.headers：值等于原值掩码时保留真实值，其余照常覆盖。"""
    old_lookup = {str(k).lower(): v for k, v in (old_headers or {}).items()}
    merged: dict[str, Any] = {}
    for key, value in (new_headers or {}).items():
        lower = str(key).lower()
        if lower not in _SENSITIVE_HEADER_NAMES:
            merged[key] = value
            continue
        old_value = old_lookup.get(lower)
        if isinstance(value, str) and isinstance(old_value, str):
            kind = "authorization" if lower == "authorization" else "secret"
            merged[key] = preserve_secret(old_value, value, kind)
        else:
            merged[key] = value
    return merged


class CaptureParseRequest(BaseModel):
    raw_text: str


class PushCredentialsRequest(BaseModel):
    status_url: str
    authorization: str
    user_agent: str = "app_uni/2.11.1 (com.nio.fy; build:254; iOS 27.3.0) Alamofire/5.9.1"
    journey_url: str = ""


class GeocodeConfigUpdate(BaseModel):
    provider: str = "auto"  # auto | amap | tencent | off
    amap_key: str = ""
    tencent_key: str = ""
    tencent_sk: str = ""


_GEOCODE_SECRET_FIELDS = ("amap_key", "tencent_key", "tencent_sk")


def _merge_url_pool(existing: Any, incoming: list[str], limit: int = 60) -> list[str]:
    """把新抓到的官方 URL 并入已有池子（去重、保序、限长）。"""
    pool: list[str] = []
    for url in list(existing or []) + list(incoming or []):
        if url and url not in pool:
            pool.append(url)
    return pool[-limit:]


@router.get("")
def read_settings():
    """返回设置。

    安全要点：Bearer Token、同步密钥、推送地址等敏感字段一律脱敏返回，
    避免任何能访问本接口的人直接拿到车端账号凭证。
    """
    settings = get_all_settings()
    with get_db() as conn:
        fences = conn.execute("SELECT * FROM geofences ORDER BY id ASC").fetchall()
        logs = conn.execute("SELECT * FROM notification_logs ORDER BY id DESC LIMIT 20").fetchall()
    return {
        "settings": redact_settings(settings),
        "geofences": [dict(f) for f in fences],
        "notification_logs": [dict(l) for l in logs],
    }


@router.put("/adapter")
def update_adapter_settings(body: AdapterConfigUpdate):
    set_setting("active_adapter", body.active_adapter)
    set_setting("poll_interval_active_sec", body.poll_interval_active_sec)
    set_setting("poll_interval_idle_sec", body.poll_interval_idle_sec)
    set_setting("vehicle_name", body.vehicle_name)
    # 电池容量 / 版本 / CLTC 续航都不在本接口写入：
    #   - 容量是自动校准出来的（用户覆盖 > 实测 > 标称估算），这里写会把它锁死；
    #   - 版本识别依据车端数据，用户手动选择走 /settings/battery。

    if body.firefly_config:
        merged = dict(get_setting("firefly_config", {}) or {})
        incoming = dict(body.firefly_config)
        # 前端拿到的是脱敏串；用户没改这个字段时不要用掩码覆盖真实 Bearer Token
        old_auth = str(merged.get("authorization") or "")
        if "authorization" in incoming:
            incoming["authorization"] = preserve_secret(
                old_auth, incoming.get("authorization"), "authorization"
            )
        merged.update(incoming)
        set_setting("firefly_config", merged)

    if body.http_config:
        old_http = get_setting("http_config", {}) or {}
        new_http = dict(body.http_config)
        new_http["headers"] = _merge_masked_headers(
            old_http.get("headers") or {}, new_http.get("headers") or {}
        )
        set_setting("http_config", new_http)

    # 访问令牌与同步密钥是同一个设置（webhook_token）。
    # 这里有三条硬约束：
    #   1) 回传掩码（****abcd）视为「未修改」，保留原令牌——否则保存任意设置都会把
    #      令牌覆盖成 16 位掩码，旧令牌失效且强度骤降（实测掩码长度恰好 16，能穿过长度校验）；
    #   2) 不允许置空——清空会让 verify_token 对一切候选返回 False，整个控制台 401 锁死；
    #   3) 新令牌至少 TOKEN_MIN_LENGTH 位，且同步写入 access_token.txt 保持一致。
    if "webhook_token" in body.model_fields_set:
        current = get_access_token()
        raw = str(body.webhook_token or "").strip()
        token = preserve_secret(current, raw)
        if not token:
            raise HTTPException(
                status_code=400,
                detail=(
                    "访问令牌不能为空：清空后所有接口都会 401（包括本页面）。"
                    "如需更换请点「重新生成令牌」，或填入新的随机串。"
                ),
            )
        if len(token) < TOKEN_MIN_LENGTH:
            raise HTTPException(
                status_code=400,
                detail=f"访问令牌至少需要 {TOKEN_MIN_LENGTH} 位字符",
            )
        if token != current:
            set_setting("webhook_token", token)
            write_token_file(token)
    return {"ok": True}


@router.get("/battery")
def read_battery():
    """电池版本与容量状态（含自动识别结果与生效容量来源）。"""
    return {"ok": True, **battery_status()}


@router.put("/geocode")
def update_geocode_settings(body: GeocodeConfigUpdate):
    """保存高德 / 腾讯逆地理编码 API Key（支持掩码回传不覆盖真实 Key）。"""
    provider = (body.provider or "auto").strip().lower()
    if provider not in ("auto", "amap", "tencent", "off"):
        raise HTTPException(status_code=400, detail="provider 仅支持 auto / amap / tencent / off")

    old_cfg = get_setting("geocode_config", {}) or {}
    merged = {
        "provider": provider,
        "amap_key": preserve_secret(str(old_cfg.get("amap_key") or ""), body.amap_key.strip()),
        "tencent_key": preserve_secret(str(old_cfg.get("tencent_key") or ""), body.tencent_key.strip()),
        "tencent_sk": preserve_secret(str(old_cfg.get("tencent_sk") or ""), body.tencent_sk.strip()),
    }
    set_setting("geocode_config", merged)
    return {"ok": True, "geocode_config": redact_settings(merged)}


@router.post("/geocode/test")
async def test_geocode_settings(body: Optional[GeocodeConfigUpdate] = None):
    """测试高德/腾讯逆地理编码 Key 连通性（未传或传掩码时自动使用已保存的真实 Key）。"""
    saved = get_setting("geocode_config", {}) or {}
    if body is not None:
        cfg = {
            "provider": (body.provider or "auto").strip().lower(),
            "amap_key": preserve_secret(str(saved.get("amap_key") or ""), body.amap_key.strip()),
            "tencent_key": preserve_secret(str(saved.get("tencent_key") or ""), body.tencent_key.strip()),
            "tencent_sk": preserve_secret(str(saved.get("tencent_sk") or ""), body.tencent_sk.strip()),
        }
    else:
        cfg = saved
    return await test_geocode_config(cfg)


@router.put("/battery")
def update_battery(body: BatteryConfigUpdate):
    """设置电池版本与可用容量覆盖。

    版本：
      auto  → 依车端数据自动识别（满电 CLTC 续航 ~420 → 42.1 版，~560 → 60 版）
      42.1/60 → 手动锁定该版本，自动识别不再覆盖
    可用容量覆盖：传数字则锁定；传 null 清除，回到「实测优先」的自动模式。
    """
    if body.battery_pack == "auto":
        set_setting("battery_pack_user_set", False)
        # 立即用当前识别结果刷新一次；识别不出就保持原状
        detected = get_setting("battery_pack_detected", None)
        if detected:
            apply_pack(str(detected))
    else:
        apply_pack(body.battery_pack, user_set=True)

    if "battery_capacity_override_kwh" in body.model_fields_set:
        value = body.battery_capacity_override_kwh
        if value is None:
            set_setting("battery_capacity_override_kwh", None)
        else:
            if not (10.0 <= float(value) <= 150.0):
                raise HTTPException(
                    status_code=400,
                    detail="电池可用容量需在 10 ~ 150 kWh 之间",
                )
            set_setting("battery_capacity_override_kwh", round(float(value), 2))

    if body.cltc_range_km is not None:
        if not (100.0 <= float(body.cltc_range_km) <= 1200.0):
            raise HTTPException(status_code=400, detail="CLTC 续航需在 100 ~ 1200 km 之间")
        set_setting("cltc_range_km", float(body.cltc_range_km))

    return {"ok": True, **battery_status()}


@router.post("/access-token/rotate")
def rotate_access_token():
    """轮换访问令牌：生成新的强随机密钥并落库，旧密钥立即失效。"""
    token = generate_access_token()
    path = write_token_file(token)
    return {
        "ok": True,
        "token": token,
        "token_file": str(path) if path else None,
        "message": "新令牌已生效，旧令牌立即失效；请同步更新 Stash 覆写链接与手机端配置。",
    }


@router.get("/access-token/reveal")
def reveal_access_token():
    """查看当前访问令牌明文。

    本接口本身已被访问令牌闸门保护（必须携带有效令牌才能调用），
    因此只有在已登录的情况下才能取回明文，不会降低安全性。
    """
    token = get_access_token()
    if not token:
        raise HTTPException(status_code=404, detail="尚未配置访问令牌")
    return {"ok": True, "token": token}


@router.post("/adapter/test")
async def test_adapter(body: AdapterConfigUpdate):
    try:
        if body.active_adapter == "firefly_app":
            adapter = FireflyAppAdapter(override_config=body.firefly_config)
            telemetry = await adapter.fetch()
            journey = await adapter.fetch_latest_journey()
            return {
                "ok": True,
                "telemetry": telemetry.model_dump(),
                "journey_synced": bool(journey),
            }
        elif body.active_adapter == "http_generic":
            adapter = GenericHTTPAdapter(override_config=body.http_config)
            telemetry = await adapter.fetch()
            return {"ok": True, "telemetry": telemetry.model_dump()}
        else:
            return {"ok": True, "message": f"当前模式 {body.active_adapter} 无需远程连通性测试"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@router.put("/notifications")
def update_notify_settings(body: NotifyConfigUpdate):
    """保存通知配置。

    推送地址/密钥在 `GET /settings` 里是脱敏串（****xxxx）；前端整表回传时
    这些字段还是掩码，直接落库会让推送静默失效。这里用 preserve_secret 合并：
    等于掩码则保留旧值，明确改动才覆盖，传空串表示主动清空。
    """
    existing = get_setting("notify_config", {}) or {}
    merged = body.model_dump()
    for field in _NOTIFY_SECRET_FIELDS:
        merged[field] = preserve_secret(existing.get(field), merged.get(field))
    set_setting("notify_config", merged)
    return {"ok": True}


@router.post("/notifications/test")
async def test_notification():
    return await send_notification(
        "test",
        "✨ FireflyMate 推送测试成功",
        "你的飞牛 NAS 萤火虫车联网中心已连通通知渠道，充电完成、低电量及 Token 过期都会第一时间推送！",
        force=True,
    )


@router.post("/geofences")
def create_geofence(body: GeofenceCreate):
    with get_db() as conn:
        cur = conn.execute(
            """
            INSERT INTO geofences (name, latitude, longitude, radius_m, price_per_kwh, category)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (body.name, body.latitude, body.longitude, body.radius_m, body.price_per_kwh, body.category),
        )
        row = conn.execute("SELECT * FROM geofences WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


@router.put("/geofences/{fence_id}")
def update_geofence(fence_id: int, body: GeofenceCreate):
    with get_db() as conn:
        exists = conn.execute("SELECT id FROM geofences WHERE id = ?", (fence_id,)).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="地理围栏不存在")
        conn.execute(
            """
            UPDATE geofences
            SET name = ?, latitude = ?, longitude = ?, radius_m = ?, price_per_kwh = ?, category = ?
            WHERE id = ?
            """,
            (
                body.name.strip(),
                body.latitude,
                body.longitude,
                body.radius_m,
                body.price_per_kwh,
                body.category,
                fence_id,
            ),
        )
        row = conn.execute("SELECT * FROM geofences WHERE id = ?", (fence_id,)).fetchone()
    return dict(row)


@router.delete("/geofences/{fence_id}")
def delete_geofence(fence_id: int):
    with get_db() as conn:
        conn.execute("DELETE FROM geofences WHERE id = ?", (fence_id,))
    return {"ok": True}


@router.post("/parse-capture")
async def parse_and_apply_capture(body: CaptureParseRequest):
    """粘贴抓包：既可保存接入凭据，也会把抓包里的充电订单 / 车端充电时段顺手入账。"""
    raw_text = body.raw_text or ""
    parsed = parse_capture(raw_text)
    summary = {
        "status_url": parsed.status_urls[0] if parsed.status_urls else "",
        "journey_url": parsed.journey_urls[0] if parsed.journey_urls else "",
        "authorization": parsed.authorization,
        "user_agent": parsed.user_agent,
        "charge_detail_urls": parsed.charge_detail_urls,
        "charge_list_urls": parsed.charge_list_urls,
        "inline_order_count": len(parsed.full_orders),
        "charge_window": parsed.charge_window,
    }

    has_status = bool(summary["status_url"] and summary["authorization"])
    has_charge = bool(
        parsed.charge_detail_urls
        or parsed.charge_list_urls
        or parsed.full_orders
        or parsed.charge_window
    )
    if not has_status and not has_charge:
        return {
            "ok": False,
            "error": (
                "未识别到 status URL / Bearer Token / 充电订单数据。"
                "请粘贴包含 icar.firefly.com.cn/.../status 或 app.firefly.com.cn/.../charge/order/... 的 Stream 抓包全文。"
            ),
            "parsed": summary,
        }

    cur_cfg = get_setting("firefly_config", {}) or {}
    new_cfg = {**cur_cfg}
    telemetry_dump: Optional[dict[str, Any]] = None
    journey_url = ""

    try:
        if has_status:
            _assert_readonly_firefly_url(summary["status_url"], ("/status",))
            new_cfg.update({
                "status_url": summary["status_url"],
                "authorization": summary["authorization"],
                "user_agent": summary["user_agent"] or cur_cfg.get("user_agent") or "app_uni/2.11.1 (com.nio.fy; build:254; iOS 27.3.0) Alamofire/5.9.1",
                "timeout_sec": 12,
            })
            adapter = FireflyAppAdapter(override_config=new_cfg)
            raw_status = await adapter.fetch_raw_status()
            telemetry_dump = adapter.parse_status_payload(raw_status).model_dump()

            journey_url = summary["journey_url"] or build_journey_url_from_status(summary["status_url"], raw_status)
            if journey_url:
                new_cfg["journey_url"] = journey_url
            set_setting("active_adapter", "firefly_app")

        # 官方充电 URL 池：每次粘贴都会累积，之后「一键导入所有」可原样重放这些已签名地址
        new_cfg["charge_detail_urls"] = _merge_url_pool(cur_cfg.get("charge_detail_urls"), parsed.charge_detail_urls)
        new_cfg["charge_list_urls"] = _merge_url_pool(cur_cfg.get("charge_list_urls"), parsed.charge_list_urls)
        set_setting("firefly_config", new_cfg)

        # 抓包内联的订单直接入账（无需联网重放，签名过期也能用）
        imported: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        for order in parsed.full_orders:
            try:
                res = upsert_official_charge_order(order)
                imported.append({
                    "order_id": res.get("order_id") or "",
                    "action": res.get("action"),
                    "location_name": (res.get("session") or {}).get("location_name") or "",
                })
            except Exception as e:
                errors.append({"order_id": str(order.get("order_id") or ""), "error": str(e)})
        if parsed.charge_window:
            try:
                res = upsert_charge_window(parsed.charge_window)
                imported.append({
                    "order_id": "",
                    "action": res.get("action"),
                    "location_name": "车端充电时段",
                })
            except Exception as e:
                errors.append({"source": "status_window", "error": str(e)})

        if has_status:
            await collector.poll_once()

        return {
            "ok": True,
            "journey_auto_derived": bool(journey_url),
            "telemetry": telemetry_dump,
            "firefly_config": new_cfg,
            "parsed": summary,
            "imported": imported,
            "import_errors": errors,
        }
    except Exception as e:
        return {"ok": False, "error": str(e), "parsed": summary}


@router.post("/push-credentials")
async def push_credentials_from_stash(
    body: PushCredentialsRequest,
    x_sync_token: Optional[str] = Header(default=None),
):
    # P1 修复：密钥为空时原先直接放行，等于关掉鉴权；现在失败关闭。
    if not verify_token(x_sync_token):
        raise HTTPException(status_code=401, detail="Invalid X-Sync-Token")

    _assert_readonly_firefly_url(body.status_url, ("/status",))
    cur_cfg = get_setting("firefly_config", {}) or {}
    new_cfg = {
        **cur_cfg,
        "status_url": body.status_url.strip(),
        "authorization": body.authorization.strip(),
        "user_agent": body.user_agent.strip() or cur_cfg.get("user_agent") or "app_uni/2.11.1 (com.nio.fy; build:254; iOS 27.3.0) Alamofire/5.9.1",
        "timeout_sec": 12,
    }
    adapter = FireflyAppAdapter(override_config=new_cfg)
    raw_status = await adapter.fetch_raw_status()
    journey_url = body.journey_url.strip() or build_journey_url_from_status(new_cfg["status_url"], raw_status)
    if journey_url:
        new_cfg["journey_url"] = journey_url

    set_setting("active_adapter", "firefly_app")
    set_setting("firefly_config", new_cfg)
    await collector.poll_once()
    return {"ok": True, "journey_auto_derived": bool(journey_url)}


@router.get("/stash.stoverride", response_class=PlainTextResponse)
def get_stash_override(request: Request):
    """生成 Stash 覆写配置。

    安全要点：
      - 本接口位于 /api/v1/ 下，已被访问令牌闸门保护，只有持有令牌的本人能获取；
      - 响应带 Cache-Control: no-store，避免含密钥的内容被中间代理/浏览器缓存；
      - 不再使用写死的默认密钥（那个值是公开的）。
    """
    base_url = str(request.base_url).rstrip("/")
    token = get_access_token()
    script_url = f"{base_url}/api/v1/settings/stash-script.js"
    yaml_text = f"""name: FireflyMate 萤火虫无感同步
desc: 仅针对 icar.firefly.com.cn 与 app.firefly.com.cn 充电接口开启只读捕获：自动续期 status Token，并把充电订单详情/订单列表的响应体推送到飞牛 NAS 批量入账（不修改、不控车）。

http:
  mitm:
    - "icar.firefly.com.cn"
    - "app.firefly.com.cn"
  script:
    - match: ^https://icar\\.firefly\\.com\\.cn/api/2/rvs/vehicle/[^/]+/status\\?
      name: fireflymate-sync
      type: request
      require-body: false
      timeout: 5
      argument: "{base_url}|{token}"
    - match: ^https://app\\.firefly\\.com\\.cn/cas/app/api/v1/charge/.*
      name: fireflymate-charge-sync
      type: request
      require-body: false
      timeout: 5
      argument: "{base_url}|{token}"
    - match: ^https://app\\.firefly\\.com\\.cn/cas/app/api/v1/charge/.*
      name: fireflymate-charge-body
      type: response
      require-body: true
      timeout: 8
      argument: "{base_url}|{token}"

script-providers:
  fireflymate-sync:
    url: {script_url}
    interval: 86400
  fireflymate-charge-sync:
    url: {base_url}/api/v1/settings/stash-charge-script.js
    interval: 86400
  fireflymate-charge-body:
    url: {base_url}/api/v1/settings/stash-charge-body-script.js
    interval: 86400
"""
    return PlainTextResponse(
        content=yaml_text,
        media_type="text/yaml; charset=utf-8",
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


@router.get("/stash-charge-body-script.js", response_class=PlainTextResponse)
def get_stash_charge_body_script():
    """Stash 响应脚本：捕获充电接口的响应体（含整页订单列表），推给 NAS 批量入账。

    官方接口对完整 URL 签名，服务端无法自行翻页；由手机 App 负责发起并翻页，
    本脚本只负责把「已经由官方签好名的那一页」的响应体原样送到 NAS，
    NAS 侧递归解析，一次可入账多笔订单。

    去重键用「URL + 响应体长度」而不是只用长度：
    不同页若订单数相同，响应体长度会完全一样，只用长度会把第 2 页误判成重复而丢弃。
    """
    js = """// FireflyMate Stash 充电订单响应体同步脚本（只读取响应体，原样放行）
(function () {
  try {
    const arg = (typeof $argument === 'string' ? $argument : '').split('|');
    const baseUrl = (arg[0] || '').replace(/\\/$/, '');
    const syncToken = arg[1] || '';
    const url = ($request && $request.url) || '';
    const status = ($response && $response.status) || 0;
    const body = ($response && $response.body) || '';

    if (!baseUrl || status !== 200 || !body) { $done({}); return; }
    if (url.indexOf('/cas/app/api/v1/charge/') < 0) { $done({}); return; }
    if (body.indexOf('order_id') < 0) { $done({}); return; }

    // 去重键包含完整 URL（列表页 URL 带分页参数，详情页带订单号），
    // 避免不同页因响应体长度相同而被误判为重复
    const key = 'ff_chgbody_' + url.replace(/[^a-zA-Z0-9]/g, '_').slice(-120) + '_' + body.length;
    const lastTs = parseInt($persistentStore.read(key) || '0', 10);
    const now = Date.now();
    // 同一页 30 秒内不重复推送
    if (now - lastTs < 30 * 1000) { $done({}); return; }
    $persistentStore.write(String(now), key);

    const orderCount = (body.match(/"order_id"/g) || []).length;
    $httpClient.post(
      {
        url: baseUrl + '/api/v1/charges/sync-order',
        headers: {
          'Content-Type': 'application/json',
          'X-Sync-Token': syncToken,
        },
        body: JSON.stringify({ order_url: url, body_text: body, source: 'stash_response' }),
        timeout: 8,
      },
      function (err, resp) {
        if (!err && resp && resp.status === 200) {
          $notification.post('FireflyMate', '充电订单已自动入账', '本次同步 ' + orderCount + ' 笔订单');
        }
      }
    );
  } catch (e) {}
  $done({});
})();
"""
    return PlainTextResponse(content=js, media_type="application/javascript; charset=utf-8")


@router.get("/stash-charge-script.js", response_class=PlainTextResponse)
def get_stash_charge_script():
    """Stash 请求脚本：记录「已被官方签好名」的充电接口地址。

    与响应体脚本分工：
      - 响应体脚本（stash-charge-body-script.js）负责把订单数据推给 NAS 入账；
      - 本脚本只把「已签名的地址」告诉 NAS 存起来，之后可在设置页看到这些地址、
        并对其中任意一条发起重放（签名长期有效，可随时验证）。
    两者对同一请求各触发一次，但职责不重叠，不会重复入账。
    """
    js = """// FireflyMate Stash 充电接口地址登记脚本（只记录地址，原样放行）
(function () {
  try {
    const arg = (typeof $argument === 'string' ? $argument : '').split('|');
    const baseUrl = (arg[0] || '').replace(/\\/$/, '');
    const syncToken = arg[1] || '';
    const url = $request.url || '';
    const headers = $request.headers || {};
    const auth = headers['Authorization'] || headers['authorization'] || '';

    if (baseUrl && url.indexOf('/cas/app/api/v1/charge/') > 0 && auth) {
      const m = url.match(/\\/charge\\/order\\/([^/?]+)/);
      const oid = m ? m[1] : 'list';
      const lastKey = 'ff_charge_url_' + oid;
      const lastTs = parseInt($persistentStore.read(lastKey) || '0', 10);
      const now = Date.now();
      // 同一地址 60 秒内不重复登记
      if (now - lastTs > 60 * 1000) {
        $persistentStore.write(String(now), lastKey);
        $httpClient.post(
          {
            url: baseUrl + '/api/v1/charges/remember-url',
            headers: {
              'Content-Type': 'application/json',
              'X-Sync-Token': syncToken,
            },
            body: JSON.stringify({
              order_url: url,
              authorization: auth,
            }),
            timeout: 8,
          },
          function (err, resp) {
            if (!err && resp && resp.status === 200) {
              $notification.post('FireflyMate', '已登记充电接口地址', '订单 ' + oid + ' 的地址已保存，可随时重放');
            }
          }
        );
      }
    }
  } catch (e) {}
  $done({});
})();
"""
    return PlainTextResponse(content=js, media_type="application/javascript; charset=utf-8")


@router.get("/stash-script.js", response_class=PlainTextResponse)
def get_stash_script():
    js = """// FireflyMate Stash 只读凭据自动同步脚本（仅读取 status 请求并推送给自家 NAS，原样放行）
(function () {
  try {
    const arg = (typeof $argument === 'string' ? $argument : '').split('|');
    const baseUrl = (arg[0] || '').replace(/\\/$/, '');
    const syncToken = arg[1] || '';
    const url = $request.url || '';
    const headers = $request.headers || {};
    const auth = headers['Authorization'] || headers['authorization'] || '';
    const ua = headers['User-Agent'] || headers['user-agent'] || '';

    if (baseUrl && url.indexOf('/status?') > 0 && auth) {
      const lastSync = parseInt($persistentStore.read('fireflymate_last_sync') || '0', 10);
      const now = Date.now();
      // 10 分钟内去重，避免同一会话重复推送
      if (now - lastSync > 10 * 60 * 1000) {
        $persistentStore.write(String(now), 'fireflymate_last_sync');
        $httpClient.post(
          {
            url: baseUrl + '/api/v1/settings/push-credentials',
            headers: {
              'Content-Type': 'application/json',
              'X-Sync-Token': syncToken,
            },
            body: JSON.stringify({
              status_url: url,
              authorization: auth,
              user_agent: ua,
            }),
          },
          function (err, resp) {
            if (!err && resp && resp.status === 200) {
              $notification.post('FireflyMate', '萤火虫 Token 自动续期成功', '已同步至飞牛 NAS（只读模式）');
            }
          }
        );
      }
    }
  } catch (e) {}
  $done({});
})();
"""
    return PlainTextResponse(content=js, media_type="application/javascript; charset=utf-8")
