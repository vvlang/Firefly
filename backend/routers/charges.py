import json
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from backend.adapters.charge_capture import (
    classify_charge_url,
    order_id_from_detail_url,
    parse_capture,
    parse_charge_payload,
)
from backend.adapters.firefly_app import FireflyAppAdapter, _assert_readonly_firefly_url
from backend.db import get_db, get_setting, set_setting
from backend.models import ChargeUpdate, ManualChargeCreate
from backend.security import verify_token
from backend.services.charge_ledger import (
    upsert_charge_window as _upsert_charge_window,
)
from backend.services.charge_ledger import (
    upsert_official_charge_order as _upsert_official_charge_order,
)

router = APIRouter(prefix="/api/v1/charges", tags=["charges"])

# 官方接口对完整 URL 签名（path + 整串 query），任何改写都会 sign_failed。
# 因此服务端只能原样重放抓包时已签好的 URL，或由手机 App 侧捕获响应后推送。
SIGNATURE_NOTE = (
    "官方接口对完整 URL（含 path 与全部 query 参数）做 sha256 签名，实测追加或修改任一参数都会返回 sign_failed，"
    "因此服务端无法自行翻页，也无法拼接其它订单的详情地址。"
    "取全量订单请用：①Stash 覆写捕获充电接口响应自动推送；②一次粘贴多段抓包批量导入；③原样重放已保存的列表 URL（仅首页）。"
)


class ChargeCaptureImportRequest(BaseModel):
    raw_text: str


class ChargeOrderSyncRequest(BaseModel):
    order_url: str = ""
    authorization: str = ""
    user_agent: str = ""
    response_body: Optional[Any] = None
    body_text: str = ""
    source: str = ""


class ChargeSyncAllRequest(BaseModel):
    raw_text: str = ""
    include_saved: bool = True


def _summarize(
    results: list[dict[str, Any]],
    errors: list[dict[str, Any]],
    pending: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    pending = pending or []
    energy = 0.0
    cost = 0.0
    for r in results:
        energy += float(r.get("energy_kwh") or 0)
        cost += float(r.get("cost_cny") or 0)
    return {
        "total": len(results) + len(errors),
        "imported": len(results),
        "created": sum(1 for r in results if r.get("action") == "created"),
        "updated": sum(1 for r in results if r.get("action") == "updated"),
        "merged": sum(1 for r in results if r.get("action") == "merged"),
        "skipped": sum(1 for r in results if r.get("action") == "skipped"),
        "failed": len(errors),
        "pending": len(pending),
        "energy_kwh": round(energy, 3),
        "cost_cny": round(cost, 2),
    }


def _item(source: str, res: dict[str, Any]) -> dict[str, Any]:
    session = res.get("session") or {}
    return {
        "source": source,
        "action": res.get("action"),
        "order_id": res.get("order_id") or "",
        "location_name": session.get("location_name") or "",
        "charge_type": session.get("charge_type") or "",
        "energy_kwh": session.get("energy_added_kwh"),
        "cost_cny": session.get("cost_cny"),
        "session_id": session.get("id"),
        # 保留完整记录，兼容旧前端的单笔字段
        "session": session,
    }


def _assert_official_charge_url(url: str) -> str:
    """只允许回放官方充电接口地址。

    classify_charge_url 已经把非 app.firefly.com.cn 的地址判为 None，
    这里再挡一层，避免 NAS 被当成跳板去请求任意内网地址。
    """
    kind = classify_charge_url(url)
    if kind is None:
        raise ValueError("安全策略拦截：只允许回放官方充电接口地址（app.firefly.com.cn）")
    return kind


async def _import_from_urls(
    detail_urls: list[str],
    list_urls: list[str],
    authorization: str,
    skip_order_ids: Optional[set[str]] = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """原样重放已签名的官方 URL，把返回的订单逐笔幂等入账。

    只重放、不改写任何参数（改写会触发 sign_failed）。
    """
    skip_order_ids = skip_order_ids or set()
    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    adapter = FireflyAppAdapter()

    for url in detail_urls:
        order_id = order_id_from_detail_url(url)
        if order_id and order_id in skip_order_ids:
            continue
        try:
            _assert_official_charge_url(url)
            _assert_readonly_firefly_url(url, ("/charge/order/",))
            order = await adapter.fetch_charge_order(url, authorization=authorization or None)
            results.append(_item("remote_get", _upsert_official_charge_order(order)))
        except Exception as e:
            errors.append({"order_url": url, "error": str(e)})

    for url in list_urls:
        try:
            _assert_official_charge_url(url)
            _assert_readonly_firefly_url(url, ("/charge/",))
            payload = await adapter.fetch_charge_order_list(url, authorization=authorization or None)
            full_orders, refs = parse_charge_payload(payload)
            for order in full_orders:
                oid = str(order.get("order_id") or "")
                if oid and oid in skip_order_ids:
                    continue
                results.append(_item("list_payload", _upsert_official_charge_order(order)))
            for ref in refs:
                pending.append({
                    "order_id": str(ref.get("order_id") or ""),
                    "reason": "列表返回的订单字段不全，且服务端无法拼接其它订单的详情地址（sign 覆盖 path）",
                })
        except Exception as e:
            errors.append({"order_url": url, "error": str(e)})

    return results, errors, pending


@router.post("/import-capture")
async def import_charge_capture(body: ChargeCaptureImportRequest):
    """一键批量导入：一次粘贴多段抓包 / 订单列表 JSON / 车况抓包，逐笔幂等入账并汇总结果。"""
    parsed = parse_capture(body.raw_text or "")
    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []

    inline_ids: set[str] = set()
    for order in parsed.full_orders:
        try:
            res = _upsert_official_charge_order(order)
            inline_ids.add(res.get("order_id") or "")
            results.append(_item("inline_json", res))
        except Exception as e:
            errors.append({"order_id": str(order.get("order_id") or ""), "error": str(e)})
    for ref in parsed.order_refs:
        pending.append({
            "order_id": str(ref.get("order_id") or ""),
            "reason": "抓包中的订单字段不全，需补一份该订单的详情抓包",
        })

    remote_results, remote_errors, remote_pending = await _import_from_urls(
        parsed.charge_detail_urls,
        parsed.charge_list_urls,
        parsed.authorization,
        skip_order_ids=inline_ids,
    )
    results.extend(remote_results)
    errors.extend(remote_errors)
    pending.extend(remote_pending)

    if parsed.charge_window:
        try:
            results.append(_item("status_window", _upsert_charge_window(parsed.charge_window)))
        except Exception as e:
            errors.append({"source": "status_window", "error": str(e)})

    if not results and not errors:
        return {
            "ok": False,
            "error": (
                "未识别到充电订单。可粘贴：①含 app.firefly.com.cn/.../charge/order/... 的抓包全文（可多段拼接）；"
                "②充电订单列表页的响应 JSON；③icar.firefly.com.cn 车况抓包（可还原最近一次充电时段）。"
            ),
            "summary": _summarize(results, errors, pending),
            "pending": pending,
            "signature_note": SIGNATURE_NOTE,
        }

    summary = _summarize(results, errors, pending)
    first = results[0] if results else {}
    return {
        "ok": bool(results),
        "batch": True,
        "summary": summary,
        "results": results,
        "errors": errors,
        "pending": pending,
        "signature_note": SIGNATURE_NOTE,
        # 兼容旧前端的单笔字段
        "source": first.get("source"),
        "action": first.get("action"),
        "session": first.get("session"),
        "error": errors[0]["error"] if errors and not results else None,
    }


@router.post("/sync-all")
async def sync_all_charge_orders(body: ChargeSyncAllRequest = ChargeSyncAllRequest()):
    """一键导入所有充电信息。

    两类来源：
      1) 传入 raw_text：把多段抓包一次性导入（等价于批量导入）；
      2) 使用设置中已保存的官方 URL（每次粘贴抓包都会累积）原样重放一次。
         受签名限制只能取到「抓到过的那一页」，翻页需在手机侧完成（Stash 捕获）。
    """
    cfg = get_setting("firefly_config", {}) or {}
    authorization = str(cfg.get("authorization") or "")
    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []

    detail_urls: list[str] = list(cfg.get("charge_detail_urls") or [])
    list_urls: list[str] = list(cfg.get("charge_list_urls") or [])

    if body.raw_text.strip():
        parsed = parse_capture(body.raw_text)
        authorization = parsed.authorization or authorization
        inline_ids: set[str] = set()
        for order in parsed.full_orders:
            try:
                res = _upsert_official_charge_order(order)
                inline_ids.add(res.get("order_id") or "")
                results.append(_item("inline_json", res))
            except Exception as e:
                errors.append({"order_id": str(order.get("order_id") or ""), "error": str(e)})
        for ref in parsed.order_refs:
            pending.append({
                "order_id": str(ref.get("order_id") or ""),
                "reason": "抓包中的订单字段不全，需补一份该订单的详情抓包",
            })
        urls_changed = False
        for url in parsed.charge_detail_urls:
            if url not in detail_urls:
                detail_urls.append(url)
                urls_changed = True
        for url in parsed.charge_list_urls:
            if url not in list_urls:
                list_urls.append(url)
                urls_changed = True
        if urls_changed:
            cfg["charge_detail_urls"] = detail_urls[-60:]
            cfg["charge_list_urls"] = list_urls[-60:]
            set_setting("firefly_config", cfg)
        remote_results, remote_errors, remote_pending = await _import_from_urls(
            parsed.charge_detail_urls,
            parsed.charge_list_urls,
            parsed.authorization,
            skip_order_ids=inline_ids,
        )
        results.extend(remote_results)
        errors.extend(remote_errors)
        pending.extend(remote_pending)
    elif body.include_saved:
        remote_results, remote_errors, remote_pending = await _import_from_urls(
            detail_urls, list_urls, authorization
        )
        results.extend(remote_results)
        errors.extend(remote_errors)
        pending.extend(remote_pending)

    if not results and not errors:
        return {
            "ok": False,
            "error": (
                "没有可用的订单来源。请先在「系统设置」粘贴一次充电订单抓包（保存鉴权与官方 URL），"
                "或直接把多段抓包粘贴到本页的批量导入框。"
            ),
            "signature_note": SIGNATURE_NOTE,
        }

    summary = _summarize(results, errors, pending)
    return {
        "ok": bool(results),
        "batch": True,
        "summary": summary,
        "results": results,
        "errors": errors,
        "pending": pending,
        "sources": {"detail_urls": len(detail_urls), "list_urls": len(list_urls)},
        "signature_note": SIGNATURE_NOTE,
    }


@router.post("/remember-url")
async def remember_charge_url(
    body: ChargeOrderSyncRequest,
    x_sync_token: Optional[str] = Header(default=None),
):
    """登记一条「已被官方签好名」的充电接口地址。

    Stash 请求脚本负责调用本接口：它只记录地址，不触发重放。
    官方签名长期有效，因此这些地址之后可以随时原样重放核对。
    """
    if not verify_token(x_sync_token):
        raise HTTPException(status_code=401, detail="Invalid X-Sync-Token")

    url = (body.order_url or "").strip()
    if not url:
        return {"ok": False, "error": "缺少 order_url"}
    try:
        _assert_official_charge_url(url)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    cfg = get_setting("firefly_config", {}) or {}
    detail_urls: list[str] = list(cfg.get("charge_detail_urls") or [])
    list_urls: list[str] = list(cfg.get("charge_list_urls") or [])
    kind = classify_charge_url(url)
    bucket = detail_urls if kind == "detail" else list_urls
    if url not in bucket:
        bucket.append(url)
        bucket[:] = bucket[-60:]
        cfg["charge_detail_urls" if kind == "detail" else "charge_list_urls"] = bucket
        set_setting("firefly_config", cfg)

    order_id = order_id_from_detail_url(url)
    return {
        "ok": True,
        "kind": kind,
        "order_id": order_id,
        "detail_urls": len(detail_urls),
        "list_urls": len(list_urls),
    }


@router.get("/stash-status")
def get_stash_status():
    """Stash 自动捕获进度：让用户知道「翻页有没有生效」。"""
    cfg = get_setting("firefly_config", {}) or {}
    progress = get_setting("charge_sync_progress", {}) or {}
    detail_urls = list(cfg.get("charge_detail_urls") or [])
    list_urls = list(cfg.get("charge_list_urls") or [])
    return {
        "ok": True,
        "detail_urls": len(detail_urls),
        "list_urls": len(list_urls),
        "detail_order_ids": [order_id_from_detail_url(u) for u in detail_urls],
        "captured_orders": int(progress.get("captured_orders") or 0),
        "captured_batches": int(progress.get("captured_batches") or 0),
        "last_captured_at": progress.get("last_captured_at"),
        "last_source": progress.get("last_source"),
        "signature_note": SIGNATURE_NOTE,
    }


@router.post("/sync-order")
async def sync_charge_order(
    body: ChargeOrderSyncRequest,
    x_sync_token: Optional[str] = Header(default=None),
):
    """接收 Stash 推送的充电订单（单笔详情或整页列表响应），批量幂等入账。"""
    # P1 修复：原先 `if expected and ...` 在密钥为空时直接放行（等于关掉鉴权）。
    # 现在统一走 verify_token，密钥缺失/为空/为占位弱口令一律拒绝（失败关闭）。
    if not verify_token(x_sync_token):
        raise HTTPException(status_code=401, detail="Invalid X-Sync-Token")

    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []

    payload: Any = body.response_body
    if payload is None and body.body_text.strip():
        try:
            payload = json.loads(body.body_text)
        except Exception:
            payload = None

    if payload is not None:
        full_orders, refs = parse_charge_payload(payload)
        for order in full_orders:
            try:
                results.append(_item("push_body", _upsert_official_charge_order(order)))
            except Exception as e:
                errors.append({"order_id": str(order.get("order_id") or ""), "error": str(e)})
        for ref in refs:
            pending.append({
                "order_id": str(ref.get("order_id") or ""),
                "reason": "推送的响应体字段不全，需补一份该订单的详情抓包",
            })

        # 记录捕获进度（供前端展示「翻页有没有生效」）
        progress = get_setting("charge_sync_progress", {}) or {}
        progress["captured_orders"] = int(progress.get("captured_orders") or 0) + len(full_orders)
        progress["captured_batches"] = int(progress.get("captured_batches") or 0) + 1
        progress["last_captured_at"] = datetime.now().isoformat(timespec="seconds")
        progress["last_source"] = body.source or "stash"
        set_setting("charge_sync_progress", progress)

    if not results and body.order_url:
        try:
            adapter = FireflyAppAdapter()
            kind = classify_charge_url(body.order_url)
            if kind == "list":
                # 订单集合接口：原样重放一次，把这一页里的订单全部入账
                _assert_readonly_firefly_url(body.order_url, ("/charge/",))
                payload = await adapter.fetch_charge_order_list(body.order_url, authorization=body.authorization or None)
                full_orders, refs = parse_charge_payload(payload)
                for order in full_orders:
                    try:
                        results.append(_item("remote_list", _upsert_official_charge_order(order)))
                    except Exception as e:
                        errors.append({"order_id": str(order.get("order_id") or ""), "error": str(e)})
                for ref in refs:
                    pending.append({
                        "order_id": str(ref.get("order_id") or ""),
                        "reason": "列表返回的订单字段不全，需补一份该订单的详情抓包",
                    })
            else:
                _assert_official_charge_url(body.order_url)
                _assert_readonly_firefly_url(body.order_url, ("/charge/order/",))
                order_data = await adapter.fetch_charge_order(body.order_url, authorization=body.authorization or None)
                results.append(_item("remote_get", _upsert_official_charge_order(order_data)))
        except Exception as e:
            errors.append({"order_url": body.order_url, "error": str(e)})

    if not results and not errors:
        return {
            "ok": False,
            "error": "未解析到订单数据：请推送含 order_id 的订单 JSON（整页列表也可，一次可入账多笔）。",
            "signature_note": SIGNATURE_NOTE,
        }

    summary = _summarize(results, errors, pending)
    first = results[0] if results else {}
    return {
        "ok": bool(results),
        "batch": True,
        "summary": summary,
        "results": results,
        "errors": errors,
        "pending": pending,
        "source": first.get("source"),
        "action": first.get("action"),
        "session": first.get("session"),
    }


@router.get("")
def list_charges(limit: int = 50, offset: int = 0, charge_type: str = ""):
    with get_db() as conn:
        if charge_type in ("dc_fast", "ac_slow", "swap"):
            rows = conn.execute(
                "SELECT * FROM charge_sessions WHERE charge_type = ? ORDER BY started_at DESC LIMIT ? OFFSET ?",
                (charge_type, min(limit, 200), max(offset, 0)),
            ).fetchall()
            total = conn.execute(
                "SELECT COUNT(*) AS c FROM charge_sessions WHERE charge_type = ?",
                (charge_type,),
            ).fetchone()["c"]
        else:
            rows = conn.execute(
                "SELECT * FROM charge_sessions ORDER BY started_at DESC LIMIT ? OFFSET ?",
                (min(limit, 200), max(offset, 0)),
            ).fetchall()
            total = conn.execute("SELECT COUNT(*) AS c FROM charge_sessions").fetchone()["c"]
    return {"total": total, "items": [dict(r) for r in rows]}


@router.get("/{session_id}")
def get_charge_detail(session_id: int):
    with get_db() as conn:
        sess = conn.execute("SELECT * FROM charge_sessions WHERE id = ?", (session_id,)).fetchone()
        if not sess:
            raise HTTPException(status_code=404, detail="Charge session not found")
        points = conn.execute(
            "SELECT * FROM charge_points WHERE session_id = ? ORDER BY timestamp ASC",
            (session_id,),
        ).fetchall()
    return {"session": dict(sess), "points": [dict(p) for p in points]}


@router.post("")
def create_manual_charge(body: ManualChargeCreate):
    try:
        dt_s = datetime.fromisoformat(body.started_at)
        dt_e = datetime.fromisoformat(body.ended_at)
        dur = max(1.0, round((dt_e - dt_s).total_seconds() / 60.0, 1))
    except Exception:
        dur = 5.0 if body.charge_type == "swap" else 45.0
    price = round(body.cost_cny / body.energy_added_kwh, 2) if body.energy_added_kwh > 0 else 0.0
    with get_db() as conn:
        cur = conn.execute(
            """
            INSERT INTO charge_sessions (
                started_at, ended_at, status, charge_type,
                start_soc, end_soc, start_range_km, end_range_km,
                energy_added_kwh, duration_min, cost_cny, price_per_kwh,
                latitude, longitude, location_name, notes
            ) VALUES (?, ?, 'completed', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                body.started_at,
                body.ended_at,
                body.charge_type,
                body.start_soc,
                body.end_soc,
                round(body.start_soc * 4.2, 1),
                round(body.end_soc * 4.2, 1),
                body.energy_added_kwh,
                dur,
                body.cost_cny,
                price,
                body.latitude,
                body.longitude,
                body.location_name,
                body.notes,
            ),
        )
        row = conn.execute("SELECT * FROM charge_sessions WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


@router.patch("/{session_id}")
def update_charge(session_id: int, body: ChargeUpdate):
    with get_db() as conn:
        sess = conn.execute("SELECT * FROM charge_sessions WHERE id = ?", (session_id,)).fetchone()
        if not sess:
            raise HTTPException(status_code=404, detail="Charge session not found")
        new_energy = body.energy_added_kwh if body.energy_added_kwh is not None else float(sess["energy_added_kwh"] or 0.0)
        new_cost = body.cost_cny if body.cost_cny is not None else float(sess["cost_cny"] or 0.0)
        new_price = round(new_cost / new_energy, 3) if new_energy > 0 else float(sess["price_per_kwh"] or 0.0)
        conn.execute(
            """
            UPDATE charge_sessions SET
                charge_type = COALESCE(?, charge_type),
                energy_added_kwh = COALESCE(?, energy_added_kwh),
                cost_cny = COALESCE(?, cost_cny),
                price_per_kwh = ?,
                location_name = COALESCE(?, location_name),
                notes = COALESCE(?, notes)
            WHERE id = ?
            """,
            (body.charge_type, body.energy_added_kwh, body.cost_cny, new_price, body.location_name, body.notes, session_id),
        )
        updated = conn.execute("SELECT * FROM charge_sessions WHERE id = ?", (session_id,)).fetchone()
    return dict(updated)


@router.delete("/{session_id}")
def delete_charge(session_id: int):
    with get_db() as conn:
        conn.execute("DELETE FROM charge_sessions WHERE id = ?", (session_id,))
    return {"ok": True}
