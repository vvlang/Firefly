import math
import random
from datetime import datetime, timedelta

from backend.adapters.base import BaseAdapter
from backend.db import get_db
from backend.models import TirePressure, TireTemp, VehicleTelemetry


class FireflySimulatorAdapter(BaseAdapter):
    """萤火虫高仿真演示适配器（供无真车接口时体验完整功能，也可随时切换回真车）"""

    name = "simulator"

    def __init__(self) -> None:
        self._mode = "parked"
        self._soc = 82.5
        self._odometer = 11274.0
        self._lat = 31.2304
        self._lng = 121.4737
        self._step = 0

    def trigger_mode(self, mode: str) -> str:
        if mode in ("driving", "charging", "swapping", "parked"):
            self._mode = mode
            self._step = 0
        return self._mode

    async def fetch(self) -> VehicleTelemetry:
        self._step += 1
        now = datetime.now()
        if self._mode == "driving":
            self._lat += 0.0018 * math.cos(self._step * 0.2)
            self._lng += 0.0022 * math.sin(self._step * 0.15)
            speed = round(random.uniform(38.0, 78.0), 1)
            dist_delta = speed * (15.0 / 3600.0)
            self._odometer += dist_delta
            self._soc = max(12.0, self._soc - dist_delta * 0.34)
            if self._step >= 18:
                self._mode = "parked"
            return VehicleTelemetry(
                timestamp=now,
                state="driving",
                soc=round(self._soc, 1),
                est_range_km=round(self._soc * 4.2, 1),
                actual_range_km=round(self._soc * 3.25, 1),
                odometer_km=round(self._odometer, 2),
                latitude=round(self._lat, 6),
                longitude=round(self._lng, 6),
                speed_kmh=speed,
                power_kw=round(-random.uniform(7.5, 18.0), 1),
                inside_temp_c=22.0,
                outside_temp_c=14.0,
                locked=True,
                ac_on=True,
                fota_version="FY25.G1.1.DE_xdryhg*2.1.5",
                tire_pressure=TirePressure(fl=2.6, fr=2.6, rl=2.6, rr=2.6),
                tire_temp=TireTemp(fl=19, fr=19, rl=18, rr=18),
                raw_source="simulator",
            )

        if self._mode == "charging":
            self._soc = min(100.0, self._soc + 1.4)
            power = 48.0 if self._soc < 80 else 22.0
            if self._soc >= 95.0:
                self._mode = "parked"
            return VehicleTelemetry(
                timestamp=now,
                state="charging",
                soc=round(self._soc, 1),
                est_range_km=round(self._soc * 4.2, 1),
                actual_range_km=round(self._soc * 3.25, 1),
                odometer_km=round(self._odometer, 2),
                latitude=round(self._lat, 6),
                longitude=round(self._lng, 6),
                speed_kmh=0.0,
                power_kw=power,
                voltage_v=386.5,
                current_a=round(power * 1000 / 386.5, 1),
                is_charging=True,
                is_plugged_in=True,
                charge_type="dc_fast",
                inside_temp_c=16.5,
                outside_temp_c=14.0,
                fota_version="FY25.G1.1.DE_xdryhg*2.1.5",
                tire_pressure=TirePressure(fl=2.6, fr=2.6, rl=2.6, rr=2.6),
                tire_temp=TireTemp(fl=15, fr=15, rl=15, rr=15),
                raw_source="simulator",
            )

        if self._mode == "swapping":
            self._soc = 93.0
            self._mode = "parked"
            return VehicleTelemetry(
                timestamp=now,
                state="swapping",
                soc=self._soc,
                est_range_km=round(self._soc * 4.2, 1),
                actual_range_km=round(self._soc * 3.25, 1),
                odometer_km=round(self._odometer, 2),
                latitude=30.8950,
                longitude=121.9100,
                speed_kmh=0.0,
                power_kw=0.0,
                inside_temp_c=18.0,
                outside_temp_c=14.0,
                fota_version="FY25.G1.1.DE_xdryhg*2.1.5",
                tire_pressure=TirePressure(fl=2.6, fr=2.6, rl=2.6, rr=2.6),
                tire_temp=TireTemp(fl=15, fr=15, rl=15, rr=15),
                raw_source="simulator",
            )

        return VehicleTelemetry(
            timestamp=now,
            state="parked",
            soc=round(self._soc, 1),
            est_range_km=round(self._soc * 4.2, 1),
            actual_range_km=round(self._soc * 3.25, 1),
            odometer_km=round(self._odometer, 2),
            latitude=round(self._lat, 6),
            longitude=round(self._lng, 6),
            speed_kmh=0.0,
            power_kw=0.0,
            inside_temp_c=15.5,
            outside_temp_c=14.0,
            fota_version="FY25.G1.1.DE_xdryhg*2.1.5",
            tire_pressure=TirePressure(fl=2.6, fr=2.6, rl=2.6, rr=2.6),
            tire_temp=TireTemp(fl=14, fr=13, rl=15, rr=15),
            raw_source="simulator",
        )


def seed_demo_data_if_empty() -> None:
    """仅当数据库完全为空时填充示例记录（不会污染真车库）。

    P2 修复：原先只检查 trips 表，真车如果只有充电记录（还没产生行程），
    点「生成演示数据」就会往真实充电账本里插演示数据。
    现在任何一张业务表非空即视为真实数据，不再注入演示数据。
    """
    with get_db() as conn:
        for table in ("trips", "charge_sessions", "vehicle_snapshots", "parked_sessions"):
            cnt = conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"]
            if cnt > 0:
                return
        now = datetime.now()
        odo = 10980.0
        routes = [
            ("家 · 地下车库", 31.2304, 121.4737, "公司 · 科技园", 31.2048, 121.5924, 18.5, 32.0, 13.8),
            ("公司 · 科技园", 31.2048, 121.5924, "家 · 地下车库", 31.2304, 121.4737, 18.2, 30.0, 13.5),
            ("家 · 地下车库", 31.2304, 121.4737, "世纪公园", 31.2191, 121.5515, 11.4, 21.0, 12.2),
        ]
        for day_offset in range(6, 0, -1):
            for idx, (s_addr, slat, slng, e_addr, elat, elng, dist, dur, cons) in enumerate(routes[:2]):
                start_t = now - timedelta(days=day_offset, hours=10 - idx * 9)
                end_t = start_t + timedelta(minutes=dur)
                energy = round(dist * cons / 100.0, 2)
                soc_used = round(energy / 42.1 * 100.0, 1)
                start_soc = round(88.0 - idx * 22.0, 1)
                end_soc = round(max(15.0, start_soc - soc_used), 1)
                cur = conn.execute(
                    """
                    INSERT INTO trips (
                        started_at, ended_at, status, start_soc, end_soc,
                        start_range_km, end_range_km, start_odometer_km, end_odometer_km,
                        distance_km, duration_min, energy_used_kwh, consumption_kwh_per_100km,
                        avg_speed_kmh, max_speed_kmh, avg_outside_temp_c,
                        start_lat, start_lng, end_lat, end_lng, start_address, end_address
                    ) VALUES (?, ?, 'completed', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        start_t.isoformat(timespec="seconds"),
                        end_t.isoformat(timespec="seconds"),
                        start_soc,
                        end_soc,
                        round(start_soc * 4.2, 1),
                        round(end_soc * 4.2, 1),
                        round(odo, 1),
                        round(odo + dist, 1),
                        dist,
                        dur,
                        energy,
                        cons,
                        round(dist / (dur / 60.0), 1),
                        round(random.uniform(86, 102), 1),
                        round(random.uniform(9, 17), 1),
                        slat,
                        slng,
                        elat,
                        elng,
                        s_addr,
                        e_addr,
                    ),
                )
                trip_id = cur.lastrowid
                odo += dist
                steps = 12
                for s in range(steps + 1):
                    ratio = s / steps
                    pt_time = start_t + timedelta(minutes=dur * ratio)
                    lat = slat + (elat - slat) * ratio + math.sin(ratio * math.pi) * 0.008
                    lng = slng + (elng - slng) * ratio - math.sin(ratio * math.pi) * 0.006
                    spd = 0.0 if s in (0, steps) else round(35 + 48 * math.sin(ratio * math.pi), 1)
                    conn.execute(
                        """
                        INSERT INTO trip_points (trip_id, timestamp, latitude, longitude, speed_kmh, soc, power_kw, outside_temp_c)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            trip_id,
                            pt_time.isoformat(timespec="seconds"),
                            round(lat, 6),
                            round(lng, 6),
                            spd,
                            round(start_soc - soc_used * ratio, 1),
                            round(-spd * 0.16, 1),
                            13.5,
                        ),
                    )
