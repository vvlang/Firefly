from datetime import datetime

from fastapi import APIRouter, HTTPException

from backend.db import get_db
from backend.models import ChargeUpdate, ManualChargeCreate

router = APIRouter(prefix="/api/v1/charges", tags=["charges"])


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
