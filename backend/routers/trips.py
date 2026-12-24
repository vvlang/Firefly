from fastapi import APIRouter, HTTPException

from backend.db import get_db
from backend.models import TripUpdate
from backend.services.collector import collector

router = APIRouter(prefix="/api/v1/trips", tags=["trips"])


@router.post("/sync-history")
async def sync_history(max_months: int = 24):
    return collector.start_history_sync(max_months=max_months)


@router.get("/sync-status")
def get_sync_status():
    return collector.history_sync_state


@router.get("")
def list_trips(limit: int = 500, offset: int = 0):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM trips ORDER BY started_at DESC LIMIT ? OFFSET ?",
            (min(limit, 1000), max(offset, 0)),
        ).fetchall()
        total = conn.execute("SELECT COUNT(*) AS c FROM trips").fetchone()["c"]
    return {"total": total, "items": [dict(r) for r in rows]}


@router.get("/{trip_id}")
def get_trip_detail(trip_id: int):
    with get_db() as conn:
        trip = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
        if not trip:
            raise HTTPException(status_code=404, detail="Trip not found")
        points = conn.execute(
            "SELECT * FROM trip_points WHERE trip_id = ? ORDER BY timestamp ASC",
            (trip_id,),
        ).fetchall()
    return {"trip": dict(trip), "points": [dict(p) for p in points]}


@router.patch("/{trip_id}")
def update_trip(trip_id: int, body: TripUpdate):
    with get_db() as conn:
        trip = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
        if not trip:
            raise HTTPException(status_code=404, detail="Trip not found")
        conn.execute(
            """
            UPDATE trips SET
                notes = COALESCE(?, notes),
                start_address = COALESCE(?, start_address),
                end_address = COALESCE(?, end_address)
            WHERE id = ?
            """,
            (body.notes, body.start_address, body.end_address, trip_id),
        )
        updated = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
    return dict(updated)


@router.delete("/{trip_id}")
def delete_trip(trip_id: int):
    with get_db() as conn:
        conn.execute("DELETE FROM trips WHERE id = ?", (trip_id,))
    return {"ok": True}
