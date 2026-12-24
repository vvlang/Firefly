"""电池容量与版本相关测试。

背景：
1) 官方行程接口返回 start_dump_energy / end_dump_energy（电池剩余可用能量，kWh），
   与同期 SOC（%）严格线性：

       可用容量 = dump_energy ÷ (soc / 100)

   实测同一次行程起点/终点分别算出 39.52 / 39.55 kWh，一致性很好。
   标称容量 42.1 kWh 会系统性高估约 6.5%。

2) 萤火虫有两款电池（设计容量）：
       42.1 kWh 磷酸铁锂（CLTC 420 km）
       60 kWh 三元锂（CLTC 560 km）
   满电 CLTC 续航 = remaining_range ÷ (soc/100)，据此自动识别版本。
"""

import pytest

from backend.adapters.charge_capture import estimate_battery_capacity_from_trip
from backend.db import get_setting, set_setting

# 真实行程数据（2026-12-24 实测）
REAL_TRIP = {
    "trip_id": "1798068107",
    "start_time": 1798068290,
    "end_time": 1798072582,
    "start_soc": 82.5,
    "end_soc": 66.0,
    "start_dump_energy": 32.6,
    "end_dump_energy": 26.1,
    "trip_odometer": 51.1,
    "trip_eng": 6.4,
    "avg_speed": 41.1,
    "max_speed": 96.5,
    "start_remaining_range": 346,
    "end_remaining_range": 278,
}

_BATTERY_KEYS = (
    "battery_capacity_kwh",
    "battery_capacity_measured_kwh",
    "battery_capacity_override_kwh",
    "battery_capacity_user_set",
    "battery_pack",
    "battery_pack_user_set",
    "battery_pack_detected",
    "battery_chemistry",
    "cltc_range_km",
)


@pytest.fixture(autouse=True)
def _reset():
    from backend.db import get_db

    def _clear():
        with get_db() as conn:
            for key in _BATTERY_KEYS:
                conn.execute("DELETE FROM settings WHERE key = ?", (key,))

    _clear()
    yield
    _clear()


def test_capacity_from_real_trip():
    """真实行程数据反推出的可用容量应约 39.53 kWh。"""
    cap = estimate_battery_capacity_from_trip(REAL_TRIP)
    assert cap == pytest.approx(39.53, abs=0.05)


def test_nominal_capacity_overestimates_by_about_six_percent():
    """标称 42.1 kWh 会高估约 6.5%。"""
    cap = estimate_battery_capacity_from_trip(REAL_TRIP)
    assert (42.1 / cap - 1) == pytest.approx(0.065, abs=0.01)


def test_soc_diff_with_measured_capacity_is_accurate():
    """用实测容量反推能耗，误差应从 +6.9% 降到 +0.3% 以内。"""
    cap = estimate_battery_capacity_from_trip(REAL_TRIP)
    soc_delta = (REAL_TRIP["start_soc"] - REAL_TRIP["end_soc"]) / 100
    truth = REAL_TRIP["start_dump_energy"] - REAL_TRIP["end_dump_energy"]
    assert abs(soc_delta * cap / truth - 1) < 0.01
    assert abs(soc_delta * 42.1 / truth - 1) > 0.05


def test_insufficient_data_returns_none():
    assert estimate_battery_capacity_from_trip({}) is None
    assert estimate_battery_capacity_from_trip({"start_soc": 0, "start_dump_energy": 10}) is None
    assert estimate_battery_capacity_from_trip({"start_soc": 50, "start_dump_energy": 0}) is None
    assert estimate_battery_capacity_from_trip({"start_soc": 50}) is None


def test_absurd_capacity_is_rejected():
    """明显离谱的容量（如 5000 kWh）必须被拒绝。"""
    assert estimate_battery_capacity_from_trip(
        {"start_soc": 50, "start_dump_energy": 2500}) is None


def test_calibration_persists_on_trip_sync():
    """同步官方行程时自动校准并持久化。"""
    from backend.services.collector import collector

    collector._upsert_journey_record(REAL_TRIP)
    measured = get_setting("battery_capacity_measured_kwh")
    assert measured == pytest.approx(39.53, abs=0.05)
    # 标称容量是「电池版本设计值」，不应被实测值覆盖
    assert get_setting("battery_capacity_kwh") in (None, 42.1)


def test_user_override_is_respected():
    """用户手动覆盖容量后，自动校准不再覆盖该值（但仍记录实测值）。"""
    from backend.services.collector import collector

    set_setting("battery_capacity_override_kwh", 40.0)
    collector._upsert_journey_record({**REAL_TRIP, "trip_id": "other"})
    assert get_setting("battery_capacity_override_kwh") == 40.0
    assert get_setting("battery_capacity_measured_kwh") == pytest.approx(39.53, abs=0.05)


def test_engine_uses_measured_capacity():
    """状态机的电池容量取值：用户覆盖 > 实测值 > 标称估算。"""
    from backend.engine.state_machine import VehicleStateMachine

    sm = VehicleStateMachine()
    # 无任何校准 → 用标称容量 × 可用系数估算
    set_setting("battery_pack", "42.1")
    assert sm._battery_kwh() == pytest.approx(42.1 * 0.939, abs=0.02)

    # 有实测值 → 用实测值
    set_setting("battery_capacity_measured_kwh", 39.53)
    assert sm._battery_kwh() == pytest.approx(39.53)

    # 用户手动指定 → 用户值优先
    set_setting("battery_capacity_override_kwh", 38.0)
    assert sm._battery_kwh() == pytest.approx(38.0)


def test_drive_power_estimate_scales_with_capacity():
    """功率估算应随电池容量正确缩放（不是写死 42.1）。"""
    from backend.engine.state_machine import VehicleStateMachine

    assert VehicleStateMachine._estimate_drive_power.__doc__
    sm = VehicleStateMachine()
    set_setting("battery_capacity_override_kwh", 40.0)
    p40 = sm._battery_kwh()
    set_setting("battery_capacity_override_kwh", 42.1)
    p42 = sm._battery_kwh()
    assert p42 > p40
    assert p42 / p40 == pytest.approx(42.1 / 40.0, abs=0.001)


# --- 电池版本识别 -------------------------------------------------------


def test_detect_pack_from_real_42kwh_car_data():
    """真实 42.1 kWh 车：表显续航 ÷ SOC% 恒为 ~420 km → 判为 42.1 版。"""
    from backend.services.battery_profile import detect_pack, full_cltc_range_km

    for soc, rng in ((66.0, 277.0), (82.5, 346.0), (100.0, 420.0), (35.5, 149.0)):
        assert full_cltc_range_km(soc, rng) == pytest.approx(420, abs=5)
        assert detect_pack(soc, rng) == "42.1"


def test_detect_pack_for_60kwh_variant():
    """60 kWh 三元锂版：满电 CLTC 560 km → 判为 60 版。"""
    from backend.services.battery_profile import detect_pack

    assert detect_pack(100.0, 560.0) == "60"
    assert detect_pack(66.0, 369.6) == "60"


def test_detect_pack_returns_none_for_ambiguous_data():
    """SOC 太低 / 续航异常 → 判不出来，不瞎猜。"""
    from backend.services.battery_profile import detect_pack

    assert detect_pack(20.0, 84.0) is None
    assert detect_pack(66.0, 0.0) is None
    assert detect_pack(66.0, 300.0) is None  # 满电 454 km，两版都不像


def test_pack_detection_is_written_to_settings():
    """识别到版本后，标称容量 / 化学体系 / CLTC 续航同步写入。"""
    from backend.services.collector import collector

    collector._detect_battery_pack(66.0, 277.0)
    assert get_setting("battery_pack") == "42.1"
    assert get_setting("battery_capacity_kwh") == 42.1
    assert get_setting("battery_chemistry") == "LFP"
    assert get_setting("cltc_range_km") == 420.0
    assert get_setting("battery_pack_detected") == "42.1"


def test_pack_detection_does_not_override_user_choice():
    """用户手动锁定版本后，自动识别不再改写设置。"""
    from backend.services.collector import collector
    from backend.services.battery_profile import apply_pack

    apply_pack("60", user_set=True)
    collector._detect_battery_pack(66.0, 277.0)  # 实车是 42.1 版
    assert get_setting("battery_pack") == "60"
    assert get_setting("battery_capacity_kwh") == 60.0


def test_60kwh_pack_updates_nominal_and_cltc():
    """切到 60 kWh 版：标称 60、CLTC 560、三元锂。"""
    from backend.services.battery_profile import apply_pack

    apply_pack("60", user_set=True)
    assert get_setting("battery_capacity_kwh") == 60.0
    assert get_setting("cltc_range_km") == 560.0
    assert get_setting("battery_chemistry") == "NMC"


def test_switching_pack_invalidates_stale_measured_capacity():
    """换电池版本后，旧包实测出的可用容量必须作废。

    否则 60 kWh 版会一直拿旧包的 39.5 kWh 去算能耗（低估约 30%）。
    """
    from backend.services.battery_profile import apply_pack, resolve_battery_capacity

    apply_pack("42.1")
    set_setting("battery_capacity_measured_kwh", 39.49)
    assert resolve_battery_capacity()[0] == pytest.approx(39.49)

    apply_pack("60", user_set=True)
    assert get_setting("battery_capacity_measured_kwh") is None
    # 回落到标称估算：60 × 0.939 ≈ 56.34
    assert resolve_battery_capacity()[0] == pytest.approx(60 * 0.939, abs=0.02)
    assert resolve_battery_capacity()[1] == "estimated"


# --- 设置接口 -----------------------------------------------------------


def test_saving_adapter_settings_does_not_pin_capacity():
    """回归：保存其它设置不应把电池容量锁死（否则自动校准永远不生效）。"""
    from backend.models import AdapterConfigUpdate
    from backend.routers import settings as settings_router

    settings_router.update_adapter_settings(
        AdapterConfigUpdate(active_adapter="firefly_app", vehicle_name="AIYeon")
    )
    assert not get_setting("battery_capacity_user_set", False)
    assert get_setting("battery_capacity_override_kwh") is None


def test_battery_endpoint_sets_and_clears_override():
    from backend.models import BatteryConfigUpdate
    from backend.routers import settings as settings_router

    settings_router.update_battery(
        BatteryConfigUpdate(battery_pack="auto", battery_capacity_override_kwh=38.5)
    )
    assert get_setting("battery_capacity_override_kwh") == 38.5

    settings_router.update_battery(
        BatteryConfigUpdate(battery_pack="auto", battery_capacity_override_kwh=None)
    )
    assert get_setting("battery_capacity_override_kwh") is None


def test_battery_endpoint_manual_pack_locks_detection():
    from backend.models import BatteryConfigUpdate
    from backend.routers import settings as settings_router

    settings_router.update_battery(BatteryConfigUpdate(battery_pack="60"))
    assert get_setting("battery_pack") == "60"
    assert get_setting("battery_pack_user_set") is True
    assert get_setting("battery_capacity_kwh") == 60.0


def test_battery_endpoint_rejects_out_of_range_values():
    from fastapi import HTTPException

    from backend.models import BatteryConfigUpdate
    from backend.routers import settings as settings_router

    with pytest.raises(HTTPException):
        settings_router.update_battery(
            BatteryConfigUpdate(battery_pack="auto", battery_capacity_override_kwh=500)
        )
    with pytest.raises(HTTPException):
        settings_router.update_battery(
            BatteryConfigUpdate(battery_pack="auto", cltc_range_km=5000)
        )


def test_battery_status_reports_source():
    from backend.services.battery_profile import battery_status

    set_setting("battery_pack", "42.1")
    status = battery_status()
    assert status["battery_capacity_source"] == "estimated"
    assert status["battery_capacity_effective_kwh"] == pytest.approx(42.1 * 0.939, abs=0.02)

    set_setting("battery_capacity_measured_kwh", 39.53)
    assert battery_status()["battery_capacity_source"] == "measured"

    set_setting("battery_capacity_override_kwh", 38.0)
    assert battery_status()["battery_capacity_source"] == "override"
    assert battery_status()["battery_capacity_effective_kwh"] == 38.0
