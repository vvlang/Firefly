"""
充电账本写入层：官方订单与车端充电时段的幂等入账。

放在 services 层，供 routers/charges.py（导入接口）与 routers/settings.py（粘贴抓包）共用，
避免两个路由模块互相依赖。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from backend.db import get_db


def infer_charge_type(order: dict[str, Any], avg_power_kw: float) -> str:
    """按官方订单字段推断补能类型。"""
    raw_type = str(order.get("type") or "charge").lower()
    if "swap" in raw_type or "battery_swap" in raw_type:
        return "swap"
    group = str(order.get("group_name") or "")
    if avg_power_kw >= 15.0 or "超充" in group or "快充" in group:
        return "dc_fast"
    return "ac_slow"


def upsert_official_charge_order(order: dict[str, Any]) -> dict[str, Any]:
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
    charge_type = infer_charge_type(order, avg_power_kw)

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
            "SELECT id FROM charge_sessions WHERE external_order_id = ?",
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
                    location_name = ?, notes = ?, data_source = 'official'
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
            return {"action": "updated", "order_id": order_id, "session": dict(row)}

        # 融合候选：时间高度重叠（±15 分钟）且尚未绑定订单号的本地记录。
        # 时间比较放在 Python 里做：库里存的是本地时间字符串，SQLite 的 strftime('%s', ...)
        # 会把它当成 UTC，换算后差一个时区偏移（容器为 UTC+8），窗口永远匹配不上。
        # 优先同类型；否则只允许融合进「只有时段、还没有度数与费用」的占位记录（例如车端充电时段），
        # 但绝不把换电单融合进充电记录（或反之），避免补能类型串味。
        merged_id: Optional[int] = None
        if start_ts:
            start_dt = datetime.fromtimestamp(start_ts)
            scored: list[tuple[float, Any]] = []
            for cand in conn.execute(
                """
                SELECT id, started_at, charge_type, energy_added_kwh, cost_cny
                FROM charge_sessions
                WHERE external_order_id IS NULL
                ORDER BY id DESC
                """
            ).fetchall():
                try:
                    cand_dt = datetime.fromisoformat(cand["started_at"])
                except Exception:
                    continue
                delta = abs((cand_dt - start_dt).total_seconds())
                if delta <= 900:
                    scored.append((delta, cand))
            scored.sort(key=lambda item: item[0])
            is_swap = charge_type == "swap"
            same_type = [c for _, c in scored if c["charge_type"] == charge_type]
            stubs = [
                c for _, c in scored
                if (c["energy_added_kwh"] or 0) == 0
                and (c["cost_cny"] or 0) == 0
                and (c["charge_type"] == "swap") == is_swap
            ]
            pick = same_type[0] if same_type else (stubs[0] if stubs else None)
            if pick is not None:
                merged_id = pick["id"]

        if merged_id is not None:
            conn.execute(
                """
                UPDATE charge_sessions SET
                    external_order_id = ?, charge_type = ?,
                    energy_added_kwh = ?, duration_min = ?,
                    cost_cny = ?, electricity_price = ?, service_price = ?,
                    price_per_kwh = ?, operator_name = ?, spot_name = ?, charge_model = ?,
                    location_name = ?, notes = ?, data_source = 'official'
                WHERE id = ?
                """,
                (
                    order_id, charge_type,
                    energy_kwh, dur_min,
                    cost_cny, elec_price, svc_price,
                    price_per_kwh, operator_name, spot_name, charge_model,
                    location_name, notes, merged_id,
                ),
            )
            row = conn.execute("SELECT * FROM charge_sessions WHERE id = ?", (merged_id,)).fetchone()
            return {"action": "merged", "order_id": order_id, "session": dict(row)}

        cur = conn.execute(
            """
            INSERT INTO charge_sessions (
                external_order_id, started_at, ended_at, status, charge_type,
                start_soc, end_soc, start_range_km, end_range_km,
                energy_added_kwh, max_power_kw, avg_power_kw, duration_min,
                cost_cny, electricity_price, service_price, price_per_kwh,
                operator_name, spot_name, charge_model,
                latitude, longitude, location_name, notes, data_source
            ) VALUES (?, ?, ?, ?, ?, 0, NULL, 0, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, 'official')
            """,
            (
                order_id, started_at, ended_at, status, charge_type,
                energy_kwh, avg_power_kw, avg_power_kw, dur_min,
                cost_cny, elec_price, svc_price,
                price_per_kwh, operator_name, spot_name, charge_model,
                location_name, notes,
            ),
        )
        row = conn.execute("SELECT * FROM charge_sessions WHERE id = ?", (cur.lastrowid,)).fetchone()
        return {"action": "created", "order_id": order_id, "session": dict(row)}


def upsert_charge_window(window: dict[str, Any]) -> dict[str, Any]:
    """把「车端上报的最近一次充电时段」落成一条占位记录。

    车端 soc_status 只提供充电起止时间（毫秒时间戳）与本次充电电量，
    充电结束后 chrg_eny 会被清零，因此多数情况下只能还原时段；
    官方订单稍后导入时会按时间窗把它融合并补上真实度数与费用。
    """
    start_ts = int(window.get("start_ts") or 0)
    if not start_ts:
        raise ValueError("车端充电时段缺少起始时间")
    started_at = datetime.fromtimestamp(start_ts).isoformat(timespec="seconds")
    stop_ts = int(window.get("stop_ts") or start_ts)
    ended_at = datetime.fromtimestamp(stop_ts).isoformat(timespec="seconds")
    duration_min = round(float(window.get("duration_min") or 0.0), 1)
    energy_kwh = round(float(window.get("energy_kwh") or 0.0), 3)
    charge_type = str(window.get("charge_type") or "ac_slow")

    with get_db() as conn:
        # 同样在 Python 里比较时间，避免 SQLite 时区错位（库里是本地时间字符串）
        existing = None
        start_dt = datetime.fromtimestamp(start_ts)
        for cand in conn.execute(
            "SELECT id, started_at FROM charge_sessions ORDER BY id DESC"
        ).fetchall():
            try:
                cand_dt = datetime.fromisoformat(cand["started_at"])
            except Exception:
                continue
            if abs((cand_dt - start_dt).total_seconds()) <= 180:
                existing = cand
                break
        if existing:
            row = conn.execute("SELECT * FROM charge_sessions WHERE id = ?", (existing["id"],)).fetchone()
            return {"action": "skipped", "order_id": "", "session": dict(row)}

        cur = conn.execute(
            """
            INSERT INTO charge_sessions (
                started_at, ended_at, status, charge_type,
                start_soc, end_soc, start_range_km, end_range_km,
                energy_added_kwh, max_power_kw, avg_power_kw, duration_min,
                cost_cny, price_per_kwh,
                latitude, longitude, location_name, notes, charge_model
            ) VALUES (?, ?, 'completed', ?, 0, NULL, 0, NULL, ?, 0, 0, ?, 0, 0, 0, 0, ?, ?, ?)
            """,
            (
                started_at, ended_at, charge_type,
                energy_kwh,
                duration_min,
                "车端充电时段",
                "车端上报的最近一次充电时段（来自 status 抓包），度数与费用待官方订单补全",
                "车端充电时段",
            ),
        )
        row = conn.execute("SELECT * FROM charge_sessions WHERE id = ?", (cur.lastrowid,)).fetchone()
        return {"action": "created", "order_id": "", "session": dict(row)}
