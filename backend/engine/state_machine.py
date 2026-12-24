from datetime import datetime
from typing import Any, Optional

from backend.db import get_db, get_latest_snapshot, get_setting
from backend.engine.geo import haversine_m, match_geofence, wgs84_to_gcj02
from backend.models import VehicleTelemetry
from backend.services.notifier import send_notification


class VehicleStateMachine:
    """核心状态机：负责行程自动切分、充电/换电记录、停放掉电检测与告警触发"""

    def __init__(self) -> None:
        self._last_low_soc_alert_at: Optional[datetime] = None
        self._vampire_alerted_park_ids: set[int] = set()

    def _battery_kwh(self) -> float:
        return float(get_setting("battery_capacity_kwh", 42.1))

    async def process(self, telemetry: VehicleTelemetry, emit_notifications: bool = True) -> dict[str, Any]:
        # 1. 统一坐标系为 GCJ-02（国内高德底图原生对齐）
        lat, lng = telemetry.latitude, telemetry.longitude
        if telemetry.coord_type == "wgs84":
            lat, lng = wgs84_to_gcj02(lat, lng)

        fence = match_geofence(lat, lng)
        address = telemetry.address or (fence["name"] if fence else None)
        ts_str = telemetry.timestamp.isoformat(timespec="seconds")

        prev = get_latest_snapshot()

        # 1.5 GPS 差分车速、防漂移与休眠重复帧过滤
        step_dist_m = 0.0
        dt_sec = 0.0
        if prev:
            step_dist_m = haversine_m(prev["latitude"], prev["longitude"], lat, lng)
            if telemetry.sample_time_ms and prev.get("sample_time_ms"):
                dt_sec = (telemetry.sample_time_ms - prev["sample_time_ms"]) / 1000.0
            else:
                try:
                    dt_sec = (telemetry.timestamp - datetime.fromisoformat(prev["timestamp"])).total_seconds()
                except Exception:
                    dt_sec = 0.0

            # 若车辆未充电且车端 sample_time_ms 完全没变，说明车辆处于休眠未上报新帧，跳过冗余快照写入
            if (
                telemetry.raw_source == "firefly_app"
                and telemetry.sample_time_ms
                and prev.get("sample_time_ms") == telemetry.sample_time_ms
                and not telemetry.is_charging
                and telemetry.state in ("parked", "asleep", "offline")
            ):
                await self._handle_parked(telemetry, lat, lng, address, emit_notifications)
                return {"state": telemetry.state, "events": ["unchanged_sample_skipped"]}

            # 若原生接口未返回瞬时车速，用 GPS 位移 / sample_time 时间差精确反推车速
            if telemetry.speed_kmh <= 0.1 and dt_sec >= 2.0 and step_dist_m >= 5.0:
                calc_speed = (step_dist_m / dt_sec) * 3.6
                if 2.0 <= calc_speed <= 220.0:
                    telemetry.speed_kmh = round(calc_speed, 1)
                    if telemetry.state == "parked" and step_dist_m >= 35.0 and calc_speed >= 5.0:
                        telemetry.state = "driving"

            # 行驶态若无原生放电功率，按 SOC 变化估算区间放电功率（负值表示放电）
            if (
                (telemetry.state == "driving" or telemetry.speed_kmh >= 2.0)
                and not telemetry.is_charging
                and abs(telemetry.power_kw) < 0.05
                and dt_sec >= 5.0
                and prev["soc"] > telemetry.soc
            ):
                delta_kwh = (prev["soc"] - telemetry.soc) / 100.0 * self._battery_kwh()
                est_kw = delta_kwh / (dt_sec / 3600.0)
                if 0.5 <= est_kw <= 140.0:
                    telemetry.power_kw = round(-est_kw, 2)

        # 2. 写入最新快照
        with get_db() as conn:
            conn.execute(
                """
                INSERT INTO vehicle_snapshots (
                    timestamp, sample_time_ms, state, connected, soc, est_range_km, actual_range_km, odometer_km,
                    latitude, longitude, speed_kmh, power_kw,
                    inside_temp_c, outside_temp_c, battery_temp_c,
                    is_charging, is_plugged_in, locked, doors_open, windows_open, trunk_open, ac_on,
                    defender_mode, pet_mode, camping_mode, fota_version,
                    tire_fl, tire_fr, tire_rl, tire_rr,
                    tire_temp_fl, tire_temp_fr, tire_temp_rl, tire_temp_rr,
                    address, raw_source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts_str,
                    telemetry.sample_time_ms,
                    telemetry.state,
                    1 if telemetry.connected else 0,
                    round(telemetry.soc, 2),
                    round(telemetry.est_range_km, 1),
                    round(telemetry.actual_range_km, 1) if telemetry.actual_range_km is not None else None,
                    round(telemetry.odometer_km, 2),
                    lat,
                    lng,
                    round(telemetry.speed_kmh, 1),
                    round(telemetry.power_kw, 2),
                    telemetry.inside_temp_c,
                    telemetry.outside_temp_c,
                    telemetry.battery_temp_c,
                    1 if telemetry.is_charging else 0,
                    1 if telemetry.is_plugged_in else 0,
                    1 if telemetry.locked else 0,
                    1 if telemetry.doors_open else 0,
                    1 if telemetry.windows_open else 0,
                    1 if telemetry.trunk_open else 0,
                    1 if telemetry.ac_on else 0,
                    1 if telemetry.defender_mode else 0,
                    1 if telemetry.pet_mode else 0,
                    1 if telemetry.camping_mode else 0,
                    telemetry.fota_version,
                    telemetry.tire_pressure.fl,
                    telemetry.tire_pressure.fr,
                    telemetry.tire_pressure.rl,
                    telemetry.tire_pressure.rr,
                    telemetry.tire_temp.fl,
                    telemetry.tire_temp.fr,
                    telemetry.tire_temp.rl,
                    telemetry.tire_temp.rr,
                    address,
                    telemetry.raw_source,
                ),
            )

        events: list[str] = []

        # 3. 检测蔚来/萤火虫特色：换电事件（显式 swapping 或短时间内非充电状态 SOC 骤升 >= 25%）
        is_swap_jump = False
        if prev and not telemetry.is_charging and not prev["is_charging"]:
            try:
                prev_dt = datetime.fromisoformat(prev["timestamp"])
                dt_min = (telemetry.timestamp - prev_dt).total_seconds() / 60.0
                if 0 <= dt_min <= 20 and (telemetry.soc - prev["soc"]) >= 25.0 and telemetry.speed_kmh < 2.0:
                    is_swap_jump = True
            except Exception:
                pass

        if telemetry.state == "swapping" or is_swap_jump:
            await self._close_active_trip(telemetry, lat, lng, address, emit_notifications)
            await self._close_active_charge(telemetry, emit_notifications)
            await self._close_active_parked(telemetry, emit_notifications)
            if is_swap_jump and prev:
                await self._record_swap_session(prev, telemetry, lat, lng, fence, emit_notifications)
                events.append("swap_recorded")
            return {"state": "swapping", "events": events}

        # 4. 充电态
        if telemetry.is_charging or telemetry.state == "charging":
            await self._close_active_trip(telemetry, lat, lng, address, emit_notifications)
            await self._close_active_parked(telemetry, emit_notifications)
            self._handle_charging(telemetry, lat, lng, fence)
            events.append("charging")
        # 5. 行驶态
        elif telemetry.state == "driving" or telemetry.speed_kmh >= 2.0:
            await self._close_active_charge(telemetry, emit_notifications)
            await self._close_active_parked(telemetry, emit_notifications)
            self._handle_driving(telemetry, lat, lng, address)
            events.append("driving")
        # 6. 停放 / 休眠态
        else:
            await self._close_active_trip(telemetry, lat, lng, address, emit_notifications)
            await self._close_active_charge(telemetry, emit_notifications)
            await self._handle_parked(telemetry, lat, lng, address, emit_notifications)
            events.append("parked")

        # 7. 低电量提醒
        if emit_notifications:
            await self._check_low_soc_alert(telemetry)

        return {"state": telemetry.state, "events": events}

    def _handle_driving(
        self,
        t: VehicleTelemetry,
        lat: float,
        lng: float,
        address: Optional[str],
    ) -> None:
        ts_str = t.timestamp.isoformat(timespec="seconds")
        with get_db() as conn:
            active = conn.execute(
                "SELECT * FROM trips WHERE status = 'active' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if not active:
                cur = conn.execute(
                    """
                    INSERT INTO trips (
                        started_at, status, start_soc, start_range_km, start_odometer_km,
                        start_lat, start_lng, start_address, max_speed_kmh, avg_outside_temp_c
                    ) VALUES (?, 'active', ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ts_str,
                        round(t.soc, 2),
                        round(t.est_range_km, 1),
                        round(t.odometer_km, 2),
                        lat,
                        lng,
                        address or f"{lat:.4f}, {lng:.4f}",
                        round(t.speed_kmh, 1),
                        t.outside_temp_c,
                    ),
                )
                trip_id = cur.lastrowid
            else:
                trip_id = active["id"]

            conn.execute(
                """
                INSERT INTO trip_points (trip_id, timestamp, latitude, longitude, speed_kmh, soc, power_kw, outside_temp_c)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trip_id,
                    ts_str,
                    lat,
                    lng,
                    round(t.speed_kmh, 1),
                    round(t.soc, 2),
                    round(t.power_kw, 2),
                    t.outside_temp_c,
                ),
            )

            # 实时更新活跃行程指标（优先使用高精度 GPS 累计里程，避免整数 odometer 导致短途失真）
            trip = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
            start_dt = datetime.fromisoformat(trip["started_at"])
            duration_min = max(0.1, (t.timestamp - start_dt).total_seconds() / 60.0)

            pts = conn.execute(
                "SELECT latitude, longitude FROM trip_points WHERE trip_id = ? ORDER BY id ASC",
                (trip_id,),
            ).fetchall()
            gps_dist_km = 0.0
            for i in range(1, len(pts)):
                seg = haversine_m(pts[i - 1]["latitude"], pts[i - 1]["longitude"], pts[i]["latitude"], pts[i]["longitude"])
                if seg <= 5000:  # 过滤异常 GPS 跳点
                    gps_dist_km += seg / 1000.0

            odo_dist_km = max(0.0, t.odometer_km - trip["start_odometer_km"])
            dist = max(odo_dist_km, gps_dist_km)
            soc_used = max(0.0, trip["start_soc"] - t.soc)
            energy_kwh = soc_used / 100.0 * self._battery_kwh()
            consumption = (energy_kwh / dist * 100.0) if dist >= 0.3 else 0.0
            avg_speed = (dist / (duration_min / 60.0)) if duration_min > 0.2 else t.speed_kmh
            max_speed = max(trip["max_speed_kmh"] or 0.0, t.speed_kmh)

            conn.execute(
                """
                UPDATE trips SET
                    end_soc = ?, end_range_km = ?, end_odometer_km = ?,
                    distance_km = ?, duration_min = ?, energy_used_kwh = ?,
                    consumption_kwh_per_100km = ?, avg_speed_kmh = ?, max_speed_kmh = ?,
                    end_lat = ?, end_lng = ?, end_address = ?
                WHERE id = ?
                """,
                (
                    round(t.soc, 2),
                    round(t.est_range_km, 1),
                    round(t.odometer_km, 2),
                    round(dist, 2),
                    round(duration_min, 1),
                    round(energy_kwh, 2),
                    round(consumption, 2),
                    round(avg_speed, 1),
                    round(max_speed, 1),
                    lat,
                    lng,
                    address or f"{lat:.4f}, {lng:.4f}",
                    trip_id,
                ),
            )

    async def _close_active_trip(
        self,
        t: VehicleTelemetry,
        lat: float,
        lng: float,
        address: Optional[str],
        emit_notifications: bool,
    ) -> None:
        finished_trip: Optional[dict[str, Any]] = None
        with get_db() as conn:
            active = conn.execute(
                "SELECT * FROM trips WHERE status = 'active' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if not active:
                return
            trip_id = active["id"]
            start_dt = datetime.fromisoformat(active["started_at"])
            duration_min = max(0.1, (t.timestamp - start_dt).total_seconds() / 60.0)
            odo_dist = max(0.0, t.odometer_km - active["start_odometer_km"])
            dist = max(odo_dist, float(active["distance_km"] or 0.0))

            # 如果里程过短（<0.15km）且点数很少，视为挪车抖动，直接移除避免污染账本
            if dist < 0.15:
                conn.execute("DELETE FROM trips WHERE id = ?", (trip_id,))
                return

            soc_used = max(0.0, active["start_soc"] - t.soc)
            energy_kwh = soc_used / 100.0 * self._battery_kwh()
            consumption = (energy_kwh / dist * 100.0) if dist > 0 else 0.0
            avg_speed = dist / (duration_min / 60.0)

            temps = conn.execute(
                "SELECT AVG(outside_temp_c) AS avg_t FROM trip_points WHERE trip_id = ? AND outside_temp_c IS NOT NULL",
                (trip_id,),
            ).fetchone()
            avg_temp = round(temps["avg_t"], 1) if temps and temps["avg_t"] is not None else t.outside_temp_c

            conn.execute(
                """
                UPDATE trips SET
                    ended_at = ?, status = 'completed',
                    end_soc = ?, end_range_km = ?, end_odometer_km = ?,
                    distance_km = ?, duration_min = ?, energy_used_kwh = ?,
                    consumption_kwh_per_100km = ?, avg_speed_kmh = ?,
                    avg_outside_temp_c = ?, end_lat = ?, end_lng = ?, end_address = ?
                WHERE id = ?
                """,
                (
                    t.timestamp.isoformat(timespec="seconds"),
                    round(t.soc, 2),
                    round(t.est_range_km, 1),
                    round(t.odometer_km, 2),
                    round(dist, 2),
                    round(duration_min, 1),
                    round(energy_kwh, 2),
                    round(consumption, 2),
                    round(avg_speed, 1),
                    avg_temp,
                    lat,
                    lng,
                    address or active["end_address"] or f"{lat:.4f}, {lng:.4f}",
                    trip_id,
                ),
            )
            finished_trip = dict(conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone())

        if finished_trip and emit_notifications:
            await send_notification(
                "trip_summary",
                "🚗 萤火虫行程已完成",
                f"里程 {finished_trip['distance_km']} km · 耗时 {finished_trip['duration_min']} 分钟\n"
                f"电耗 {finished_trip['consumption_kwh_per_100km']} kWh/100km · 剩余电量 {finished_trip['end_soc']}%",
            )

    def _handle_charging(
        self,
        t: VehicleTelemetry,
        lat: float,
        lng: float,
        fence: Optional[dict[str, Any]],
    ) -> None:
        ts_str = t.timestamp.isoformat(timespec="seconds")
        price_per_kwh = float(fence["price_per_kwh"]) if fence else 1.2
        location_name = fence["name"] if fence else (t.address or "公共充电站")
        inferred_type = t.charge_type or ("dc_fast" if abs(t.power_kw) >= 15.0 else "ac_slow")

        with get_db() as conn:
            active = conn.execute(
                "SELECT * FROM charge_sessions WHERE status = 'active' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if not active:
                cur = conn.execute(
                    """
                    INSERT INTO charge_sessions (
                        started_at, status, charge_type, start_soc, start_range_km,
                        max_power_kw, avg_power_kw, price_per_kwh,
                        latitude, longitude, location_name, outside_temp_c
                    ) VALUES (?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ts_str,
                        inferred_type,
                        round(t.soc, 2),
                        round(t.est_range_km, 1),
                        round(abs(t.power_kw), 2),
                        round(abs(t.power_kw), 2),
                        price_per_kwh,
                        lat,
                        lng,
                        location_name,
                        t.outside_temp_c,
                    ),
                )
                session_id = cur.lastrowid
            else:
                session_id = active["id"]

            conn.execute(
                """
                INSERT INTO charge_points (session_id, timestamp, soc, power_kw, voltage_v, current_a, est_range_km)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    ts_str,
                    round(t.soc, 2),
                    round(abs(t.power_kw), 2),
                    t.voltage_v,
                    t.current_a,
                    round(t.est_range_km, 1),
                ),
            )

            sess = conn.execute("SELECT * FROM charge_sessions WHERE id = ?", (session_id,)).fetchone()
            start_dt = datetime.fromisoformat(sess["started_at"])
            duration_min = max(0.1, (t.timestamp - start_dt).total_seconds() / 60.0)
            soc_added = max(0.0, t.soc - sess["start_soc"])
            energy_added = soc_added / 100.0 * self._battery_kwh()
            stats = conn.execute(
                "SELECT MAX(power_kw) AS max_p, AVG(power_kw) AS avg_p FROM charge_points WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            max_p = stats["max_p"] or abs(t.power_kw)
            avg_p = stats["avg_p"] or abs(t.power_kw)
            c_type = "dc_fast" if max_p >= 15.0 else "ac_slow"
            cost_cny = energy_added * sess["price_per_kwh"]

            conn.execute(
                """
                UPDATE charge_sessions SET
                    charge_type = ?, end_soc = ?, end_range_km = ?,
                    energy_added_kwh = ?, max_power_kw = ?, avg_power_kw = ?,
                    duration_min = ?, cost_cny = ?
                WHERE id = ?
                """,
                (
                    c_type,
                    round(t.soc, 2),
                    round(t.est_range_km, 1),
                    round(energy_added, 2),
                    round(max_p, 2),
                    round(avg_p, 2),
                    round(duration_min, 1),
                    round(cost_cny, 2),
                    session_id,
                ),
            )

    async def _close_active_charge(self, t: VehicleTelemetry, emit_notifications: bool) -> None:
        finished: Optional[dict[str, Any]] = None
        with get_db() as conn:
            active = conn.execute(
                "SELECT * FROM charge_sessions WHERE status = 'active' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if not active:
                return
            session_id = active["id"]
            start_dt = datetime.fromisoformat(active["started_at"])
            duration_min = max(0.1, (t.timestamp - start_dt).total_seconds() / 60.0)
            soc_added = max(0.0, t.soc - active["start_soc"])
            energy_added = soc_added / 100.0 * self._battery_kwh()
            cost_cny = energy_added * active["price_per_kwh"]

            if soc_added < 0.3 and duration_min < 1.0:
                conn.execute("DELETE FROM charge_sessions WHERE id = ?", (session_id,))
                return

            conn.execute(
                """
                UPDATE charge_sessions SET
                    ended_at = ?, status = 'completed',
                    end_soc = ?, end_range_km = ?,
                    energy_added_kwh = ?, duration_min = ?, cost_cny = ?
                WHERE id = ?
                """,
                (
                    t.timestamp.isoformat(timespec="seconds"),
                    round(t.soc, 2),
                    round(t.est_range_km, 1),
                    round(energy_added, 2),
                    round(duration_min, 1),
                    round(cost_cny, 2),
                    session_id,
                ),
            )
            finished = dict(conn.execute("SELECT * FROM charge_sessions WHERE id = ?", (session_id,)).fetchone())

        if finished and emit_notifications:
            await send_notification(
                "charge_complete",
                "⚡ 萤火虫充电已完成",
                f"地点：{finished['location_name']}\n"
                f"电量：{finished['start_soc']}% → {finished['end_soc']}%（+{finished['energy_added_kwh']} kWh）\n"
                f"耗时：{finished['duration_min']} 分钟 · 预计费用：¥{finished['cost_cny']}",
            )

    async def _record_swap_session(
        self,
        prev: dict[str, Any],
        t: VehicleTelemetry,
        lat: float,
        lng: float,
        fence: Optional[dict[str, Any]],
        emit_notifications: bool,
    ) -> None:
        soc_added = max(0.0, t.soc - prev["soc"])
        energy_added = soc_added / 100.0 * self._battery_kwh()
        price = float(fence["price_per_kwh"]) if fence else 1.35
        cost = round(energy_added * price, 2)
        loc = fence["name"] if fence else (t.address or "蔚来换电站")
        start_dt = datetime.fromisoformat(prev["timestamp"])
        duration_min = max(3.0, round((t.timestamp - start_dt).total_seconds() / 60.0, 1))

        with get_db() as conn:
            conn.execute(
                """
                INSERT INTO charge_sessions (
                    started_at, ended_at, status, charge_type,
                    start_soc, end_soc, start_range_km, end_range_km,
                    energy_added_kwh, max_power_kw, avg_power_kw,
                    duration_min, cost_cny, price_per_kwh,
                    latitude, longitude, location_name, outside_temp_c, notes
                ) VALUES (?, ?, 'completed', 'swap', ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?, ?, ?, ?, '自动识别换电')
                """,
                (
                    prev["timestamp"],
                    t.timestamp.isoformat(timespec="seconds"),
                    round(prev["soc"], 2),
                    round(t.soc, 2),
                    round(prev["est_range_km"], 1),
                    round(t.est_range_km, 1),
                    round(energy_added, 2),
                    duration_min,
                    cost,
                    price,
                    lat,
                    lng,
                    loc,
                    t.outside_temp_c,
                ),
            )

        if emit_notifications:
            await send_notification(
                "swap_complete",
                "🔋 萤火虫换电已完成",
                f"换电站：{loc}\n电量：{prev['soc']}% → {t.soc}%（+{round(energy_added, 1)} kWh）\n预计费用：¥{cost}",
            )

    async def _handle_parked(
        self,
        t: VehicleTelemetry,
        lat: float,
        lng: float,
        address: Optional[str],
        emit_notifications: bool,
    ) -> None:
        ts_str = t.timestamp.isoformat(timespec="seconds")
        alert_info: Optional[tuple[int, float, float, str]] = None

        with get_db() as conn:
            active = conn.execute(
                "SELECT * FROM parked_sessions WHERE status = 'active' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if not active:
                conn.execute(
                    """
                    INSERT INTO parked_sessions (
                        started_at, status, start_soc, end_soc,
                        latitude, longitude, location_name, avg_outside_temp_c
                    ) VALUES (?, 'active', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ts_str,
                        round(t.soc, 2),
                        round(t.soc, 2),
                        lat,
                        lng,
                        address or "停放点",
                        t.outside_temp_c,
                    ),
                )
                return

            park_id = active["id"]
            start_dt = datetime.fromisoformat(active["started_at"])
            duration_h = max(0.0, (t.timestamp - start_dt).total_seconds() / 3600.0)
            soc_drop = max(0.0, active["start_soc"] - t.soc)
            energy_drop = soc_drop / 100.0 * self._battery_kwh()
            drain_per_day = (soc_drop / duration_h * 24.0) if duration_h >= 0.5 else 0.0

            conn.execute(
                """
                UPDATE parked_sessions SET
                    end_soc = ?, soc_drop = ?, energy_drop_kwh = ?,
                    duration_hours = ?, drain_pct_per_day = ?
                WHERE id = ?
                """,
                (
                    round(t.soc, 2),
                    round(soc_drop, 2),
                    round(energy_drop, 2),
                    round(duration_h, 2),
                    round(drain_per_day, 2),
                    park_id,
                ),
            )

            cfg = get_setting("notify_config", {}) or {}
            threshold = float(cfg.get("vampire_drain_threshold_pct", 3.0))
            if (
                emit_notifications
                and soc_drop >= threshold
                and park_id not in self._vampire_alerted_park_ids
            ):
                self._vampire_alerted_park_ids.add(park_id)
                alert_info = (park_id, round(soc_drop, 1), round(duration_h, 1), active["location_name"])

        if alert_info:
            _, drop, hours, loc = alert_info
            await send_notification(
                "vampire_drain",
                "⚠️ 萤火虫停放异常掉电告警",
                f"停放地点：{loc}\n停放 {hours} 小时已掉电 {drop}%（当前 {round(t.soc, 1)}%），请检查哨兵模式或空调状态。",
            )

    async def _close_active_parked(self, t: VehicleTelemetry, emit_notifications: bool) -> None:
        with get_db() as conn:
            active = conn.execute(
                "SELECT * FROM parked_sessions WHERE status = 'active' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if not active:
                return
            start_dt = datetime.fromisoformat(active["started_at"])
            duration_h = max(0.0, (t.timestamp - start_dt).total_seconds() / 3600.0)
            if duration_h < 0.08:  # 少于 5 分钟的短暂停顿不记入停放掉电记录
                conn.execute("DELETE FROM parked_sessions WHERE id = ?", (active["id"],))
                return
            soc_drop = max(0.0, active["start_soc"] - t.soc)
            energy_drop = soc_drop / 100.0 * self._battery_kwh()
            drain_per_day = (soc_drop / duration_h * 24.0) if duration_h > 0 else 0.0
            conn.execute(
                """
                UPDATE parked_sessions SET
                    ended_at = ?, status = 'completed',
                    end_soc = ?, soc_drop = ?, energy_drop_kwh = ?,
                    duration_hours = ?, drain_pct_per_day = ?
                WHERE id = ?
                """,
                (
                    t.timestamp.isoformat(timespec="seconds"),
                    round(t.soc, 2),
                    round(soc_drop, 2),
                    round(energy_drop, 2),
                    round(duration_h, 2),
                    round(drain_per_day, 2),
                    active["id"],
                ),
            )

    async def _check_low_soc_alert(self, t: VehicleTelemetry) -> None:
        if t.is_charging:
            return
        cfg = get_setting("notify_config", {}) or {}
        threshold = float(cfg.get("low_soc_threshold", 20))
        if t.soc <= threshold:
            now = datetime.now()
            if (
                self._last_low_soc_alert_at is None
                or (now - self._last_low_soc_alert_at).total_seconds() >= 4 * 3600
            ):
                self._last_low_soc_alert_at = now
                await send_notification(
                    "low_soc",
                    "🪫 萤火虫低电量提醒",
                    f"当前电量仅剩 {round(t.soc, 1)}%（表显续航 {round(t.est_range_km, 0)} km），请及时充电或前往换电站。",
                )
