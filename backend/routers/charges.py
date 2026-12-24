import json
import re
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from backend.adapters.firefly_app import FireflyAppAdapter, _assert_readonly_firefly_url
from backend.db import get_db, get_setting
from backend.models import ChargeUpdate, ManualChargeCreate

router = APIRouter(prefix="/api/v1/charges", tags=["charges"])


class ChargeCaptureImportRequest(BaseModel):
    raw_text: str


class ChargeOrderSyncRequest(BaseModel):
    order_url: str
    authorization: str = ""
    user_agent: str = ""
    response_body: Optional[dict[str, Any]] = None


def _upsert_official_charge_order(order: dict[str, Any]) -> dict[str, Any]:
    """将官方 /cas/app/api/v1/charge/order/{id} 订单数据幂等写入 charge_sessions"""
    order_id = str(order.get("order_id") or "").strip()
    if not order_id:
        raise ValueError("充电订单数据缺少 order_id")

    start_ts = int(order.get("start_time") or order.get("create_time") or 0)
    end_ts = int(order.get("end_time") or order.get("finish_time") or start_ts)
    started_at = datetime.fromtimestamp(start_ts).isoformat(timespec="seconds") if start_ts else datetime.now().isoformat(timespec="seconds")
    ended_at = datetime.fromtimestamp(end_ts).isoformat(timespec="seconds") if end_ts else started_at

    dur_sec = float(order.get("charge_duration") or max(0, end_ts - start_ts))
    dur_min = round(max(1.0, dur_sec / 60.0), 1)
    energy_kwh = round(float(order.get("consume_power") or order.get("realtime_charged_energy") or 0.0), 3)
    cost_cny = round(float(order.get("actual_price") or 0.0), 2)
    elec_price = round(float(order["electricity_price"]), 2) if order.get("electricity_price") is not None else None
    svc_price = round(float(order["service_price"]), 2) if order.get("service_price") is not None else None
    avg_power_kw = round(energy_kwh / (dur_sec / 3600.0), 2) if dur_sec >= 60 and energy_kwh > 0 else 0.0
    price_per_kwh = round(cost_cny / energy_kwh, 2) if energy_kwh > 0 else 0.0

    raw_type = str(order.get("type") or "charge").lower()
    if "swap" in raw_type:
        charge_type = "swap"
    elif avg_power_kw >= 15.0 or "超充" in str(order.get("group_name") or "") or "快充" in str(order.get("group_name") or ""):
        charge_type = "dc_fast"
    else:
        charge_type = "ac_slow"

    location_name = str(order.get("group_name") or order.get("spot_name") or "蔚来充电站").strip()
    spot_name = str(order.get("spot_name") or "").strip()
    operator_name = str(order.get("operator_name") or "").strip()
    charge_model = str(order.get("charge_model") or "").strip()
    pay_desc = str(order.get("pay_status_desc") or order.get("status_desc") or "").strip()
    notes_parts = [p for p in [f"官方订单 {order_id}", pay_desc] if p]
    notes = " · ".join(notes_parts)
    status = "completed" if str(order.get("status") or "").lower() in ("finished", "completed", "paid") else "active"

    with get_db() as conn:
        existing = conn.execute(
            "SELECT id, start_soc, end_soc, latitude, longitude FROM charge_sessions WHERE external_order_id = ?",
            (order_id,),
        ).fetchone()

        if existing:
            conn.execute(
                """
                UPDATE charge_sessions SET
                    started_at = ?, ended_at = ?, status = ?, charge_type = ?,
                    energy_added_kwh = ?, avg_power_kw = CASE WHEN avg_power_kw > 0 THEN avg_power_kw ELSE ? END,
                    max_power_kw = CASE WHEN max_power_kw > 0 THEN max_power_kw ELSE ? END,
                    duration_min = ?, cost_cny = ?, electricity_price = ?, service_price = ?,
                    price_per_kwh = ?, operator_name = ?, spot_name = ?, charge_model = ?,
                    location_name = ?, notes = ?
                WHERE id = ?
                """,
                (
                    started_at, ended_at, status, charge_type,
                    energy_kwh, avg_power_kw, avg_power_kw,
                    dur_min, cost_cny, elec_price, svc_price,
                    price_per_kwh, operator_name, spot_name, charge_model,
                    location_name, notes, existing["id"],
                ),
            )
            row = conn.execute("SELECT * FROM charge_sessions WHERE id = ?", (existing["id"],)).fetchone()
            return {"action": "updated", "session": dict(row)}

        # 若存在时间高度重叠的本地自动记录（start_time 相差 15 分钟内且未绑定订单号），直接融合补全真实电费与度数
        if start_ts:
            nearby = conn.execute(
                """
                SELECT id FROM charge_sessions
                WHERE external_order_id IS NULL
                  AND ABS(strftime('%s', started_at) - ?) <= 900
                ORDER BY id DESC LIMIT 1
                """,
                (start_ts,),
            ).fetchone()
            if nearby:
                conn.execute(
                    """
                    UPDATE charge_sessions SET
                        external_order_id = ?, charge_type = ?,
                        energy_added_kwh = ?, duration_min = ?,
                        cost_cny = ?, electricity_price = ?, service_price = ?,
                        price_per_kwh = ?, operator_name = ?, spot_name = ?, charge_model = ?,
                        location_name = ?, notes = ?
                    WHERE id = ?
                    """,
                    (
                        order_id, charge_type,
                        energy_kwh, dur_min,
                        cost_cny, elec_price, svc_price,
                        price_per_kwh, operator_name, spot_name, charge_model,
                        location_name, notes, nearby["id"],
                    ),
                )
                row = conn.execute("SELECT * FROM charge_sessions WHERE id = ?", (nearby["id"],)).fetchone()
                return {"action": "merged", "session": dict(row)}

        cur = conn.execute(
            """
            INSERT INTO charge_sessions (
                external_order_id, started_at, ended_at, status, charge_type,
                start_soc, end_soc, start_range_km, end_range_km,
                energy_added_kwh, max_power_kw, avg_power_kw, duration_min,
                cost_cny, electricity_price, service_price, price_per_kwh,
                operator_name, spot_name, charge_model,
                latitude, longitude, location_name, notes
            ) VALUES (?, ?, ?, ?, ?, 0, NULL, 0, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?)
            """,
            (
                order_id, started_at, ended_at, status, charge_type,
                energy_kwh, avg_power_kw, avg_power_kw, dur_min,
                cost_cny, elec_price, svc_price, price_per_kwh,
                operator_name, spot_name, charge_model,
                location_name, notes,
            ),
        )
        row = conn.execute("SELECT * FROM charge_sessions WHERE id = ?", (cur.lastrowid,)).fetchone()
        return {"action": "created", "session": dict(row)}


def _extract_order_from_raw_text(raw_text: str) -> tuple[str, str, Optional[dict[str, Any]]]:
    """从 Stream 抓包全文 / cURL / JSON 响应中提取 (order_url, authorization, inline_order_data)"""
    order_url = ""
    auth = ""
    inline_data: Optional[dict[str, Any]] = None

    for m in re.finditer(r"https?://[^\s'\"<>]+", raw_text):
        u = m.group(0).rstrip(".,;)")
        if "app.firefly.com.cn" in u and "/charge/order/" in u:
            order_url = u
            break

    m_auth = re.search(r"Authorization\s*:\s*(Bearer\s+[^\r\n'\"\\]+)", raw_text, re.IGNORECASE)
    if m_auth:
        auth = m_auth.group(1).strip()

    # 尝试解析内联 JSON 响应（避免无须联网重放或签名已失效时也能直接导入）
    decoder = json.JSONDecoder()
    for idx in (i for i, ch in enumerate(raw_text) if ch == "{"):
        try:
            obj, _ = decoder.raw_decode(raw_text[idx:])
            if isinstance(obj, dict):
                if isinstance(obj.get("data"), dict) and obj["data"].get("order_id") and obj["data"].get("consume_power") is not None:
                    inline_data = obj["data"]
                    break
                if obj.get("order_id") and obj.get("consume_power") is not None:
                    inline_data = obj
                    break
        except Exception:
            continue

    return order_url, auth, inline_data


@router.post("/import-capture")
async def import_charge_capture(body: ChargeCaptureImportRequest):
    order_url, auth, inline_data = _extract_order_from_raw_text(body.raw_text or "")
    try:
        if inline_data:
            res = _upsert_official_charge_order(inline_data)
            return {"ok": True, "source": "inline_json", **res}
        if order_url:
            _assert_readonly_firefly_url(order_url, ("/charge/order/",))
            adapter = FireflyAppAdapter()
            order_data = await adapter.fetch_charge_order(order_url, authorization=auth or None)
            res = _upsert_official_charge_order(order_data)
            return {"ok": True, "source": "remote_get", **res}
        return {
            "ok": False,
            "error": "未识别到充电订单 URL 或 JSON 数据，请粘贴包含 app.firefly.com.cn/.../charge/order/... 的 Stream 抓包全文。",
        }
    except Exception as e:
        return {"ok": False, "error": str(e)}


@router.post("/sync-order")
async def sync_charge_order(
    body: ChargeOrderSyncRequest,
    x_sync_token: Optional[str] = Header(default=None),
):
    expected = str(get_setting("webhook_token", "") or "")
    if expected and x_sync_token != expected:
        raise HTTPException(status_code=401, detail="Invalid X-Sync-Token")

    if body.response_body and isinstance(body.response_body, dict):
        data = body.response_body.get("data") if isinstance(body.response_body.get("data"), dict) else body.response_body
        if data.get("order_id"):
            res = _upsert_official_charge_order(data)
            return {"ok": True, "source": "push_body", **res}

    _assert_readonly_firefly_url(body.order_url, ("/charge/order/",))
    adapter = FireflyAppAdapter()
    order_data = await adapter.fetch_charge_order(body.order_url, authorization=body.authorization or None)
    res = _upsert_official_charge_order(order_data)
    return {"ok": True, "source": "remote_get", **res}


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
        conn.execute(
            """
            UPDATE charge_sessions SET
                charge_type = COALESCE(?, charge_type),
                energy_added_kwh = COALESCE(?, energy_added_kwh),
                cost_cny = COALESCE(?, cost_cny),
                location_name = COALESCE(?, location_name),
                notes = COALESCE(?, notes)
            WHERE id = ?
            """,
            (body.charge_type, body.energy_added_kwh, body.cost_cny, body.location_name, body.notes, session_id),
        )
        updated = conn.execute("SELECT * FROM charge_sessions WHERE id = ?", (session_id,)).fetchone()
    return dict(updated)


@router.delete("/{session_id}")
def delete_charge(session_id: int):
    with get_db() as conn:
        conn.execute("DELETE FROM charge_sessions WHERE id = ?", (session_id,))
    return {"ok": True}
