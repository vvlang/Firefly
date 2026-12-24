import re
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from backend.adapters.firefly_app import (
    FireflyAppAdapter,
    _assert_readonly_firefly_url,
    build_journey_url_from_status,
)
from backend.adapters.http_generic import GenericHTTPAdapter
from backend.db import get_all_settings, get_db, get_setting, set_setting
from backend.models import AdapterConfigUpdate, GeofenceCreate, NotifyConfigUpdate
from backend.services.collector import collector
from backend.services.notifier import send_notification

router = APIRouter(prefix="/api/v1/settings", tags=["settings"])


class CaptureParseRequest(BaseModel):
    raw_text: str


class PushCredentialsRequest(BaseModel):
    status_url: str
    authorization: str
    user_agent: str = "app_uni/2.11.1 (com.nio.fy; build:254; iOS 27.3.0) Alamofire/5.9.1"
    journey_url: str = ""


def _parse_raw_capture(raw_text: str) -> dict[str, str]:
    """从 Stream 抓包全文、HTTP 原始报文或 cURL 命令中自动提取 status_url / journey_url / authorization / user_agent"""
    result = {"status_url": "", "journey_url": "", "authorization": "", "user_agent": ""}
    # 提取完整 URL
    for m in re.finditer(r"https?://[^\s'\"<>]+", raw_text):
        u = m.group(0).rstrip(".,;)")
        if "icar.firefly.com.cn" in u and "/status" in u:
            result["status_url"] = u
        elif "gateway-front-external.nio.com" in u and "journey_merge" in u:
            result["journey_url"] = u

    # 若只有相对路径 GET /api/2/rvs/vehicle/.../status?... HTTP/1.1
    if not result["status_url"]:
        m_req = re.search(r"GET\s+(/api/\d+/rvs/vehicle/[^\s]+/status\?[^\s]+)", raw_text)
        if m_req:
            result["status_url"] = f"https://icar.firefly.com.cn{m_req.group(1)}"

    m_auth = re.search(r"Authorization\s*:\s*(Bearer\s+[^\r\n'\"\\]+)", raw_text, re.IGNORECASE)
    if m_auth:
        result["authorization"] = m_auth.group(1).strip()

    m_ua = re.search(r"User-Agent\s*:\s*([^\r\n'\"\\]+)", raw_text, re.IGNORECASE)
    if m_ua:
        result["user_agent"] = m_ua.group(1).strip()

    return result


@router.get("")
def read_settings():
    settings = get_all_settings()
    with get_db() as conn:
        fences = conn.execute("SELECT * FROM geofences ORDER BY id ASC").fetchall()
        logs = conn.execute("SELECT * FROM notification_logs ORDER BY id DESC LIMIT 20").fetchall()
    return {
        "settings": settings,
        "geofences": [dict(f) for f in fences],
        "notification_logs": [dict(l) for l in logs],
    }


@router.put("/adapter")
def update_adapter_settings(body: AdapterConfigUpdate):
    set_setting("active_adapter", body.active_adapter)
    set_setting("poll_interval_active_sec", body.poll_interval_active_sec)
    set_setting("poll_interval_idle_sec", body.poll_interval_idle_sec)
    set_setting("vehicle_name", body.vehicle_name)
    set_setting("battery_capacity_kwh", body.battery_capacity_kwh)
    set_setting("cltc_range_km", body.cltc_range_km)
    if body.firefly_config:
        set_setting("firefly_config", body.firefly_config)
    if body.http_config:
        set_setting("http_config", body.http_config)
    if body.webhook_token:
        set_setting("webhook_token", body.webhook_token)
    return {"ok": True}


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
    set_setting("notify_config", body.model_dump())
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


@router.delete("/geofences/{fence_id}")
def delete_geofence(fence_id: int):
    with get_db() as conn:
        conn.execute("DELETE FROM geofences WHERE id = ?", (fence_id,))
    return {"ok": True}


@router.post("/parse-capture")
async def parse_and_apply_capture(body: CaptureParseRequest):
    parsed = _parse_raw_capture(body.raw_text or "")
    if not parsed["status_url"] or not parsed["authorization"]:
        return {
            "ok": False,
            "error": "未识别到完整的 status URL 或 Authorization: Bearer Token，请粘贴包含 icar.firefly.com.cn/.../status 的 Stream 抓包全文或 cURL。",
            "parsed": parsed,
        }
    try:
        _assert_readonly_firefly_url(parsed["status_url"], ("/status",))
        cur_cfg = get_setting("firefly_config", {}) or {}
        new_cfg = {
            **cur_cfg,
            "status_url": parsed["status_url"],
            "authorization": parsed["authorization"],
            "user_agent": parsed["user_agent"] or cur_cfg.get("user_agent") or "app_uni/2.11.1 (com.nio.fy; build:254; iOS 27.3.0) Alamofire/5.9.1",
            "timeout_sec": 12,
        }
        adapter = FireflyAppAdapter(override_config=new_cfg)
        raw_status = await adapter.fetch_raw_status()
        telemetry = adapter.parse_status_payload(raw_status)

        journey_url = parsed["journey_url"] or build_journey_url_from_status(parsed["status_url"], raw_status)
        if journey_url:
            new_cfg["journey_url"] = journey_url

        set_setting("active_adapter", "firefly_app")
        set_setting("firefly_config", new_cfg)
        await collector.poll_once()
        return {
            "ok": True,
            "journey_auto_derived": bool(journey_url),
            "telemetry": telemetry.model_dump(),
            "firefly_config": new_cfg,
        }
    except Exception as e:
        return {"ok": False, "error": str(e), "parsed": parsed}


@router.post("/push-credentials")
async def push_credentials_from_stash(
    body: PushCredentialsRequest,
    x_sync_token: Optional[str] = Header(default=None),
):
    expected = str(get_setting("webhook_token", "") or "")
    if expected and x_sync_token != expected:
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
    base_url = str(request.base_url).rstrip("/")
    token = str(get_setting("webhook_token", "firefly-secret-token-change-me") or "")
    script_url = f"{base_url}/api/v1/settings/stash-script.js"
    yaml_text = f"""name: FireflyMate 萤火虫无感同步
desc: 仅针对 icar.firefly.com.cn 与 app.firefly.com.cn 充电订单开启单路径只读捕获，打开 firefly App 时自动将最新 status URL、Token 与充电订单同步到飞牛 NAS（不修改、不控车）。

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
    - match: ^https://app\\.firefly\\.com\\.cn/cas/app/api/v1/charge/order/[^/?]+\\?
      name: fireflymate-charge-sync
      type: request
      require-body: false
      timeout: 5
      argument: "{base_url}|{token}"

script-providers:
  fireflymate-sync:
    url: {script_url}
    interval: 86400
  fireflymate-charge-sync:
    url: {base_url}/api/v1/settings/stash-charge-script.js
    interval: 86400
"""
    return PlainTextResponse(content=yaml_text, media_type="text/yaml; charset=utf-8")


@router.get("/stash-charge-script.js", response_class=PlainTextResponse)
def get_stash_charge_script():
    js = """// FireflyMate Stash 充电订单只读同步脚本（仅读取 charge/order 请求并同步至自家 NAS，原样放行）
(function () {
  try {
    const arg = (typeof $argument === 'string' ? $argument : '').split('|');
    const baseUrl = (arg[0] || '').replace(/\\/$/, '');
    const syncToken = arg[1] || '';
    const url = $request.url || '';
    const headers = $request.headers || {};
    const auth = headers['Authorization'] || headers['authorization'] || '';

    if (baseUrl && url.indexOf('/cas/app/api/v1/charge/order/') > 0 && auth) {
      const m = url.match(/\\/charge\\/order\\/([^/?]+)/);
      const oid = m ? m[1] : '';
      const lastKey = 'ff_charge_' + oid;
      const lastTs = parseInt($persistentStore.read(lastKey) || '0', 10);
      const now = Date.now();
      if (oid && now - lastTs > 120 * 1000) {
        $persistentStore.write(String(now), lastKey);
        $httpClient.post(
          {
            url: baseUrl + '/api/v1/charges/sync-order',
            headers: {
              'Content-Type': 'application/json',
              'X-Sync-Token': syncToken,
            },
            body: JSON.stringify({
              order_url: url,
              authorization: auth,
            }),
          },
          function (err, resp) {
            if (!err && resp && resp.status === 200) {
              $notification.post('FireflyMate', '充电订单已自动入账', '订单 ' + oid + ' 已同步至飞牛 NAS');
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
