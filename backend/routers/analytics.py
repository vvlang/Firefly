from fastapi import APIRouter

from backend.db import get_db
from backend.services.battery_health import compute_battery_health

router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])


@router.get("/battery-health")
def analytics_battery_health():
    return compute_battery_health()


@router.get("/overview")
def analytics_overview():
    with get_db() as conn:
        daily = conn.execute(
            """
            SELECT
                substr(started_at, 1, 10) AS day,
                ROUND(SUM(distance_km), 1) AS distance_km,
                ROUND(SUM(energy_used_kwh), 2) AS energy_kwh,
                ROUND(AVG(NULLIF(consumption_kwh_per_100km, 0)), 2) AS avg_consumption,
                COUNT(*) AS trip_count
            FROM trips
            WHERE status = 'completed'
            GROUP BY substr(started_at, 1, 10)
            ORDER BY day DESC
            LIMIT 30
            """
        ).fetchall()

        temp_buckets = conn.execute(
            """
            SELECT
                CASE
                    WHEN avg_outside_temp_c < 5 THEN '< 5°C'
                    WHEN avg_outside_temp_c < 15 THEN '5-15°C'
                    WHEN avg_outside_temp_c < 25 THEN '15-25°C'
                    ELSE '> 25°C'
                END AS bucket,
                ROUND(AVG(consumption_kwh_per_100km), 2) AS avg_consumption,
                COUNT(*) AS trips
            FROM trips
            WHERE status = 'completed' AND avg_outside_temp_c IS NOT NULL AND consumption_kwh_per_100km > 0
            GROUP BY bucket
            """
        ).fetchall()

        speed_buckets = conn.execute(
            """
            SELECT
                CASE
                    WHEN avg_speed_kmh < 30 THEN '城区低速 (<30)'
                    WHEN avg_speed_kmh < 60 THEN '城市快速 (30-60)'
                    WHEN avg_speed_kmh < 90 THEN '环路/高架 (60-90)'
                    ELSE '高速巡航 (>90)'
                END AS bucket,
                ROUND(AVG(consumption_kwh_per_100km), 2) AS avg_consumption,
                COUNT(*) AS trips
            FROM trips
            WHERE status = 'completed' AND consumption_kwh_per_100km > 0
            GROUP BY bucket
            """
        ).fetchall()

        parked = conn.execute(
            """
            SELECT * FROM parked_sessions
            ORDER BY started_at DESC
            LIMIT 30
            """
        ).fetchall()

        charge_by_type = conn.execute(
            """
            SELECT
                charge_type,
                COUNT(*) AS sessions,
                ROUND(SUM(energy_added_kwh), 2) AS total_kwh,
                ROUND(SUM(cost_cny), 2) AS total_cost
            FROM charge_sessions
            WHERE status = 'completed'
            GROUP BY charge_type
            """
        ).fetchall()

    return {
        "battery_health": compute_battery_health(),
        "daily": [dict(r) for r in reversed(daily)],
        "temp_buckets": [dict(r) for r in temp_buckets],
        "speed_buckets": [dict(r) for r in speed_buckets],
        "parked_sessions": [dict(r) for r in parked],
        "charge_by_type": [dict(r) for r in charge_by_type],
    }
