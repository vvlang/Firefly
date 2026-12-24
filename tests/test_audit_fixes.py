"""针对代码审核发现问题的回归测试：胎压/胎温清洗与继承、行车功率跨充换电截断、充换电占位互斥、status URL 优选。"""

import asyncio
from datetime import datetime, timedelta

from backend.adapters.charge_capture import parse_capture
from backend.adapters.firefly_app import FireflyAppAdapter
from backend.db import get_db, get_latest_snapshot
from backend.engine.state_machine import VehicleStateMachine
from backend.models import TirePressure, TireTemp, VehicleTelemetry
from backend.services.charge_ledger import upsert_charge_window, upsert_official_charge_order


def test_tire_pressure_and_temp_sanitize_sentinels_and_kpa():
    payload = {
        "data": {
            "soc_status": {"soc": 80.0, "remaining_range": 336.0},
            "exterior_status": {"mileage": 1000, "vehicle_state": 2},
            "position_status": {"latitude": 31.23, "longitude": 121.47},
            "tyre_status": {
                "front_left_wheel_press_bar": 0.0,      # 无效 0
                "front_right_wheel_press_bar": 260,     # kPa -> 2.6 bar
                "rear_left_wheel_press_bar": "2.55",    # 字符串数字
                "rear_right_wheel_press_bar": "",       # 空串不能抛错
                "front_left_wheel_temp": -40,           # CAN 未就绪哨兵
                "front_right_wheel_temp": 215,          # CAN 0xFF-40 哨兵
                "rear_left_wheel_temp": 18,             # 正常值
                "rear_right_wheel_temp": "",            # 空串
            },
        }
    }
    t = FireflyAppAdapter.parse_status_payload(payload)
    assert t.tire_pressure.fl is None
    assert t.tire_pressure.fr == 2.6
    assert t.tire_pressure.rl == 2.55
    assert t.tire_pressure.rr is None
    assert t.tire_temp.fl is None
    assert t.tire_temp.fr is None
    assert t.tire_temp.rl == 18.0
    assert t.tire_temp.rr is None


def test_status_url_prefers_tyre_and_full_fields():
    short_url = "https://icar.firefly.com.cn/api/2/rvs/vehicle/abc/status?field=soc&field=position&sign=111"
    full_url = "https://icar.firefly.com.cn/api/2/rvs/vehicle/abc/status?field=soc&field=position&field=tyre&field=hvac&sign=222"
    parsed = parse_capture(f"GET {short_url}\nGET {full_url}\nAuthorization: Bearer tok123")
    assert parsed.status_urls[0] == full_url


def test_state_machine_carries_forward_valid_tpms_when_sleeping():
    sm = VehicleStateMachine()
    t1 = VehicleTelemetry(
        timestamp=datetime(2026, 12, 24, 10, 0, 0),
        sample_time_ms=1000,
        state="parked",
        soc=80.0,
        est_range_km=336.0,
        odometer_km=1000.0,
        tire_pressure=TirePressure(fl=2.5, fr=2.6, rl=2.5, rr=2.6),
        tire_temp=TireTemp(fl=16, fr=17, rl=16, rr=17),
        raw_source="firefly_app",
    )
    asyncio.run(sm.process(t1, emit_notifications=False))

    # 下一帧 TPMS 休眠未上报，应自动沿用上次有效值
    t2 = VehicleTelemetry(
        timestamp=datetime(2026, 12, 24, 10, 5, 0),
        sample_time_ms=2000,
        state="parked",
        soc=79.5,
        est_range_km=334.0,
        odometer_km=1000.0,
        tire_pressure=TirePressure(),
        tire_temp=TireTemp(),
        raw_source="firefly_app",
    )
    asyncio.run(sm.process(t2, emit_notifications=False))
    snap = get_latest_snapshot()
    assert snap["tire_fl"] == 2.5
    assert snap["tire_fr"] == 2.6
    assert snap["tire_temp_fl"] == 16.0
    assert snap["tire_temp_rr"] == 17.0


def test_drive_power_truncates_across_charge_or_swap_jump():
    base = datetime(2026, 12, 24, 12, 0, 0)
    with get_db() as conn:
        # 换电前的低电量行驶帧
        for i, soc in enumerate([22.0, 21.5]):
            ts = (base + timedelta(minutes=i)).isoformat(timespec="seconds")
            conn.execute(
                """
                INSERT INTO vehicle_snapshots (timestamp, state, soc, est_range_km, odometer_km, latitude, longitude, speed_kmh)
                VALUES (?, 'driving', ?, 90, 1000, 31.23, 121.47, 50)
                """,
                (ts, soc),
            )
        # 换电后（SOC 跳升至 93%），连续放电 4 分钟
        for i, soc in enumerate([93.0, 92.5, 92.0, 91.5]):
            ts = (base + timedelta(minutes=4 + i)).isoformat(timespec="seconds")
            conn.execute(
                """
                INSERT INTO vehicle_snapshots (timestamp, state, soc, est_range_km, odometer_km, latitude, longitude, speed_kmh)
                VALUES (?, 'driving', ?, 380, 1005, 31.24, 121.48, 60)
                """,
                (ts, soc),
            )

        cur = VehicleTelemetry(
            timestamp=base + timedelta(minutes=8),
            state="driving",
            soc=91.0,
            est_range_km=378.0,
            odometer_km=1009.0,
            speed_kmh=60.0,
        )
        est = VehicleStateMachine._estimate_drive_power(conn, cur)
    # 截断换电前帧后，应能算出合理的负功率（而非被 22%->93% 正斜率污染成 None）
    assert est is not None
    assert -35.0 <= est <= -5.0


def test_swap_stub_not_merged_with_charge_order():
    start_ts = int(datetime(2026, 12, 24, 14, 0, 0).timestamp())
    upsert_charge_window({
        "start_ts": start_ts,
        "stop_ts": start_ts + 300,
        "duration_min": 5.0,
        "energy_kwh": 0.0,
        "charge_type": "swap",
    })
    res = upsert_official_charge_order({
        "order_id": "ORD-CHARGE-001",
        "type": "charge",
        "start_time": start_ts + 60,
        "end_time": start_ts + 1860,
        "charge_duration": 1800,
        "consume_power": 18.0,
        "actual_price": 25.0,
        "group_name": "蔚来超充站",
        "status": "finished",
    })
    # 不应把充电单错误融合进换电占位记录
    assert res["action"] == "created"
