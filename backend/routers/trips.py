from collections import defaultdict
from typing import Optional

from fastapi import APIRouter, HTTPException

from backend.db import get_db
from backend.models import TripUpdate
from backend.services.china_cities import resolve_city
from backend.services.collector import collector

router = APIRouter(prefix="/api/v1/trips", tags=["trips"])


def _valid_coord(lat: Optional[float], lng: Optional[float]) -> bool:
    if lat is None or lng is None:
        return False
    return -90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0 and not (abs(lat) < 0.01 and abs(lng) < 0.01)


def _downsample_latlngs(pts: list[list[float]], max_pts: int) -> list[list[float]]:
    """均匀抽稀轨迹点，始终保留首尾点，确保多轨迹地图流畅渲染。"""
    n = len(pts)
    if n <= max_pts or max_pts < 2:
        return pts
    step = (n - 1) / (max_pts - 1)
    out = [pts[int(round(i * step))] for i in range(max_pts - 1)]
    out.append(pts[-1])
    return out


@router.post("/sync-history")
async def sync_history(max_months: int = 24):
    return collector.start_history_sync(max_months=max_months)


@router.get("/sync-status")
def get_sync_status():
    return collector.history_sync_state


@router.get("/footprint")
def get_trips_footprint(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    city: Optional[str] = None,
):
    """按时间段汇总行程总里程、走过的城市以及所有行程轨迹（自适应抽稀）。"""
    with get_db() as conn:
        bounds = conn.execute(
            "SELECT MIN(started_at) AS min_dt, MAX(started_at) AS max_dt FROM trips"
        ).fetchone()
        date_min = (bounds["min_dt"] or "")[:10] if bounds and bounds["min_dt"] else None
        date_max = (bounds["max_dt"] or "")[:10] if bounds and bounds["max_dt"] else None

        clauses: list[str] = []
        params: list[object] = []
        if start_date:
            clauses.append("started_at >= ?")
            params.append(f"{start_date.strip()[:10]}T00:00:00")
        if end_date:
            clauses.append("started_at <= ?")
            params.append(f"{end_date.strip()[:10]}T23:59:59")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        trips = [
            dict(r)
            for r in conn.execute(
                f"SELECT * FROM trips {where_sql} ORDER BY started_at DESC",
                params,
            ).fetchall()
        ]

        # 一次性批量读取该时间段内所有轨迹点，避免 N+1 查询
        points_by_trip: dict[int, list[list[float]]] = defaultdict(list)
        if trips:
            trip_ids = [t["id"] for t in trips]
            # SQLite 单次 IN 参数上限 999，分块查询
            for i in range(0, len(trip_ids), 400):
                chunk = trip_ids[i : i + 400]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"""
                    SELECT trip_id, latitude, longitude
                    FROM trip_points
                    WHERE trip_id IN ({placeholders})
                    ORDER BY trip_id ASC, timestamp ASC
                    """,
                    chunk,
                ).fetchall()
                for r in rows:
                    lat, lng = r["latitude"], r["longitude"]
                    if _valid_coord(lat, lng):
                        points_by_trip[r["trip_id"]].append([round(float(lat), 5), round(float(lng), 5)])

    # 1. 解析每条行程经过的城市，并汇总该时间段的城市足迹
    city_stats: dict[str, dict] = {}
    trip_cities_map: dict[int, set[str]] = {}

    for t in trips:
        tid = t["id"]
        visited_in_trip: dict[str, dict] = {}

        # 起终点
        for lat_k, lng_k, addr_k in (
            ("start_lat", "start_lng", "start_address"),
            ("end_lat", "end_lng", "end_address"),
        ):
            info = resolve_city(t.get(lat_k), t.get(lng_k), t.get(addr_k))
            if info:
                visited_in_trip[info["city"]] = info

        # 轨迹中间抽样点（最多取 8 个点识别途经城市，如高速跨城）
        raw_pts = points_by_trip.get(tid) or []
        if len(raw_pts) > 4:
            sample_pts = _downsample_latlngs(raw_pts, min(10, len(raw_pts)))[1:-1]
            for pt in sample_pts:
                info = resolve_city(pt[0], pt[1])
                if info and info["city"] not in visited_in_trip:
                    visited_in_trip[info["city"]] = info

        trip_cities_map[tid] = set(visited_in_trip.keys())
        started_at = t.get("started_at") or ""
        for cname, info in visited_in_trip.items():
            entry = city_stats.get(cname)
            if entry is None:
                city_stats[cname] = {
                    "city": cname,
                    "province": info["province"],
                    "lat": info["lat"],
                    "lng": info["lng"],
                    "visit_count": 1,
                    "first_visited_at": started_at,
                    "last_visited_at": started_at,
                }
            else:
                entry["visit_count"] += 1
                if started_at and (not entry["first_visited_at"] or started_at < entry["first_visited_at"]):
                    entry["first_visited_at"] = started_at
                if started_at and (not entry["last_visited_at"] or started_at > entry["last_visited_at"]):
                    entry["last_visited_at"] = started_at

    cities = sorted(city_stats.values(), key=lambda c: (-c["visit_count"], c["city"]))

    # 2. 若指定了城市筛选，仅保留经过该城市的行程用于轨迹和统计
    city_filter = (city or "").strip()
    filtered_trips = (
        [t for t in trips if city_filter in trip_cities_map.get(t["id"], set())]
        if city_filter
        else trips
    )

    total_trips = len(filtered_trips)
    total_distance_km = round(sum(float(t.get("distance_km") or 0.0) for t in filtered_trips), 1)
    total_duration_min = round(sum(float(t.get("duration_min") or 0.0) for t in filtered_trips), 1)
    total_energy_kwh = round(sum(float(t.get("energy_used_kwh") or 0.0) for t in filtered_trips), 2)

    valid_dist = sum(
        float(t.get("distance_km") or 0.0)
        for t in filtered_trips
        if (t.get("distance_km") or 0) > 0 and (t.get("energy_used_kwh") or 0) > 0
    )
    valid_energy = sum(
        float(t.get("energy_used_kwh") or 0.0)
        for t in filtered_trips
        if (t.get("distance_km") or 0) > 0 and (t.get("energy_used_kwh") or 0) > 0
    )
    avg_consumption = round((valid_energy / valid_dist) * 100.0, 2) if valid_dist > 0 else 0.0

    # 3. 自适应抽稀轨迹，确保前端地图总顶点数控制在 ~14,000 以内
    per_trip_cap = max(20, min(160, 14000 // max(1, total_trips)))
    tracks: list[dict] = []
    for t in filtered_trips:
        tid = t["id"]
        raw_pts = points_by_trip.get(tid) or []
        if len(raw_pts) >= 2:
            pts = _downsample_latlngs(raw_pts, per_trip_cap)
        else:
            pts = []
            if _valid_coord(t.get("start_lat"), t.get("start_lng")):
                pts.append([round(float(t["start_lat"]), 5), round(float(t["start_lng"]), 5)])
            if _valid_coord(t.get("end_lat"), t.get("end_lng")):
                end_pt = [round(float(t["end_lat"]), 5), round(float(t["end_lng"]), 5)]
                if not pts or pts[-1] != end_pt:
                    pts.append(end_pt)
        if len(pts) >= 2:
            tracks.append(
                {
                    "trip_id": tid,
                    "started_at": t.get("started_at"),
                    "ended_at": t.get("ended_at"),
                    "start_address": t.get("start_address"),
                    "end_address": t.get("end_address"),
                    "distance_km": t.get("distance_km") or 0,
                    "duration_min": t.get("duration_min") or 0,
                    "consumption_kwh_per_100km": t.get("consumption_kwh_per_100km") or 0,
                    "cities": sorted(trip_cities_map.get(tid, set())),
                    "points": pts,
                }
            )

    return {
        "start_date": start_date,
        "end_date": end_date,
        "city_filter": city_filter or None,
        "date_min": date_min,
        "date_max": date_max,
        "total_trips": total_trips,
        "total_distance_km": total_distance_km,
        "total_duration_min": total_duration_min,
        "total_energy_kwh": total_energy_kwh,
        "avg_consumption": avg_consumption,
        "cities": cities,
        "tracks": tracks,
        "trip_ids": [t["id"] for t in filtered_trips],
    }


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
