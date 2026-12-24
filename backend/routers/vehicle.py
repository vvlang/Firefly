from typing import Optional

from fastapi import APIRouter, Header, HTTPException

from backend.adapters.simulator import seed_demo_data_if_empty
from backend.db import get_db, get_latest_snapshot, get_setting
from backend.models import VehicleTelemetry
from backend.security import verify_token
from backend.services.battery_profile import battery_status
from backend.services.collector import collector

router = APIRouter(prefix="/api/v1", tags=["vehicle"])


@router.get("/vehicle/status")
def get_vehicle_status():
    snap = get_latest_snapshot()
    basic = get_setting("firefly_basic_stats", {}) or {}
    with get_db() as conn:
        totals = conn.execute(
            """
            SELECT
                COUNT(*) AS total_trips,
                COALESCE(SUM(distance_km), 0) AS total_trip_km,
                COALESCE(AVG(NULLIF(consumption_kwh_per_100km, 0)), 0) AS avg_consumption
            FROM trips WHERE status = 'completed'
            """
        ).fetchone()
        charge_totals = conn.execute(
            """
            SELECT
                COUNT(*) AS total_sessions,
                COALESCE(SUM(energy_added_kwh), 0) AS total_kwh,
                COALESCE(SUM(cost_cny), 0) AS total_cost,
                SUM(CASE WHEN charge_type = 'swap' THEN 1 ELSE 0 END) AS swap_count
            FROM charge_sessions WHERE status = 'completed'
            """
        ).fetchone()

    return {
        "vehicle_name": get_setting("vehicle_name", "我的萤火虫 firefly"),
        # 电池：版本（42.1 kWh 磷酸铁锂 / 60 kWh 三元锂）、标称容量、实测可用容量、生效容量
        **battery_status(),
        "active_adapter": collector.get_active_adapter_name(),
        "last_poll_at": collector.last_poll_at,
        "last_error": collector.last_error,
        "basic_stats": basic,
        "snapshot": snap,
        "summary": {
            "total_trips": totals["total_trips"],
            "total_trip_km": round(totals["total_trip_km"], 1),
            "avg_consumption": round(totals["avg_consumption"], 2),
            "total_charge_sessions": charge_totals["total_sessions"],
            "total_energy_kwh": round(charge_totals["total_kwh"], 1),
            "total_cost_cny": round(charge_totals["total_cost"], 2),
            "swap_count": charge_totals["swap_count"] or 0,
        },
    }


@router.post("/vehicle/poll")
async def trigger_poll():
    return await collector.poll_once()


@router.post("/simulator/action/{mode}")
async def simulator_action(mode: str):
    if mode == "seed_demo":
        # 演示数据只在数据库完全为空时注入，避免污染真实账本
        with get_db() as conn:
            has_real_data = False
            for table in ("trips", "charge_sessions", "vehicle_snapshots", "parked_sessions"):
                count = conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"]
                if count > 0:
                    has_real_data = True
                    break
        if has_real_data:
            return {
                "ok": False,
                "message": "检测到已有真实数据，已跳过演示数据生成（避免污染真车账本）。如需演示请使用全新的实例。",
            }
        seed_demo_data_if_empty()
        return {"ok": True, "message": "已生成演示行程数据"}
    new_mode = collector.simulator.trigger_mode(mode)
    res = await collector.poll_once()
    return {"ok": True, "mode": new_mode, "poll": res}


@router.post("/ingest/telemetry")
async def ingest_telemetry(
    payload: VehicleTelemetry,
    x_webhook_token: Optional[str] = Header(default=None),
):
    # P1 修复：密钥为空时原先直接放行，等于关掉鉴权；现在失败关闭。
    if not verify_token(x_webhook_token):
        raise HTTPException(status_code=401, detail="Invalid X-Webhook-Token")
    payload.raw_source = "webhook"
    return await collector.ingest_telemetry(payload)
