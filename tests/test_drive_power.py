"""行驶功率估算测试。

背景：官方 status 接口**不提供行驶放电功率**
  - soc_status.charging_power 是充电功率（不充电时恒为 0）
  - soc_status.v2l_dischrg_pwr 是外放电（V2L）功率
  因此行驶功率只能由 SOC 变化估算。

车端 SOC 粒度约 0.5%（≈0.21 kWh），直接用相邻两帧差值会剧烈跳变，
必须用滑动窗口最小二乘拟合 + 物理合理性约束。
"""

import asyncio
from datetime import datetime, timedelta

import pytest

from backend.db import get_db, set_setting
from backend.models import VehicleTelemetry
from backend.services.collector import collector


def _frame(ts, soc, speed):
    return VehicleTelemetry(
        timestamp=ts,
        sample_time_ms=int(ts.timestamp() * 1000),
        state="driving",
        soc=soc,
        est_range_km=round(soc * 4.2, 1),
        odometer_km=11325.0,
        latitude=31.23,
        longitude=121.47,
        coord_type="gcj02",
        speed_kmh=speed,
        power_kw=0.0,
        is_charging=False,
        locked=True,
        raw_source="firefly_app",
    )


@pytest.fixture(autouse=True)
def _clean():
    with get_db() as conn:
        conn.execute("DELETE FROM vehicle_snapshots")
        conn.execute("DELETE FROM trips")
        conn.execute("DELETE FROM trip_points")
    set_setting("battery_capacity_kwh", 42.1)
    yield


def _powers():
    with get_db() as conn:
        return [r["power_kw"] for r in conn.execute("SELECT power_kw FROM vehicle_snapshots ORDER BY id").fetchall()]


def test_constant_soc_yields_no_estimate():
    """SOC 长时间不变（匀速巡航/堵车）时无法估算，应返回 None 而不是乱猜。"""
    from backend.engine.state_machine import VehicleStateMachine

    with get_db() as conn:
        assert VehicleStateMachine._estimate_drive_power(
            conn, _frame(datetime(2026, 12, 28, 10, 0, 0), 80.0, 60.0)
        ) is None


def test_estimate_is_physically_plausible():
    """正常巡航（60 km/h，约 6-7 kW）应得到合理区间的负值。"""
    base = datetime(2026, 12, 28, 9, 0, 0)
    # 每 12 秒掉 0.5%：0.5% × 42.1kWh = 0.21 kWh / 12s → 约 63 kW（过快）
    # 用更真实的节奏：每 30 秒掉 0.5%
    for i in range(40):
        asyncio.run(collector.ingest_telemetry(
            _frame(base + timedelta(seconds=i * 30), 80.0 - i * 0.5, 60.0)))
    powers = _powers()
    nonzero = [p for p in powers if p != 0]
    assert nonzero, "应能估算出功率"
    # 0.21 kWh / 30 s = 25.2 kW，偏大但仍在物理上限内
    for p in nonzero:
        assert -45.0 <= p <= -2.0, f"功率超出合理区间: {p}"


def test_implausible_single_frame_jump_is_not_reported():
    """单帧 0.5% 跳变曾算出 -57kW 这种荒谬值，滑动窗口拟合后不应再出现。

    这里刻意让 SOC 整体趋势平稳、仅中间一帧突降 0.5%：
    拟合斜率无法支撑可信估计时，正确行为是**不给值**（宁可显示 0 也不显示离谱数字）。
    """
    base = datetime(2026, 12, 28, 11, 0, 0)
    soc = 80.0
    for i in range(40):
        if i == 30:
            soc -= 0.5  # 制造一次 0.5% 突降
        asyncio.run(collector.ingest_telemetry(
            _frame(base + timedelta(seconds=i * 13), soc, 60.0)))
    powers = [p for p in _powers() if p != 0]
    # 要么不给值，要么给物理上合理的值 —— 绝不能出现 -57kW 这类荒谬值
    assert not [p for p in powers if p < -45.0], f"仍出现荒谬功率值: {powers}"


def test_estimate_coverage_is_much_better_than_two_frame_diff():
    """滑动窗口拟合的覆盖率应远高于「相邻两帧差值」方案。"""
    base = datetime(2026, 12, 28, 13, 0, 0)
    # 模拟真实：12 秒一帧，SOC 每 30 秒掉 0.5%，其余帧不变
    for i in range(60):
        soc = 80.0 - (i // 3) * 0.5
        asyncio.run(collector.ingest_telemetry(
            _frame(base + timedelta(seconds=i * 12), soc, 55.0)))
    powers = _powers()
    coverage = sum(1 for p in powers if p != 0) / max(1, len(powers))
    # 相邻两帧差值方案在同样数据下覆盖率约 15%
    assert coverage > 0.6, f"覆盖率过低: {coverage:.0%}"


def test_parked_vehicle_gets_no_drive_power():
    """停车时不估算行驶功率。"""
    base = datetime(2026, 12, 28, 15, 0, 0)
    for i in range(20):
        f = _frame(base + timedelta(seconds=i * 13), 80.0 - i * 0.5, 0.0)
        f.state = "parked"
        asyncio.run(collector.ingest_telemetry(f))
    assert all(p == 0 for p in _powers())


def test_charging_power_is_measured_not_estimated():
    """充电时功率来自车端 charging_power（实测），不参与估算。"""
    from backend.models import VehicleTelemetry as VT

    base = datetime(2026, 12, 28, 17, 0, 0)
    t = VT(
        timestamp=base, sample_time_ms=int(base.timestamp() * 1000), state="charging",
        soc=50.0, est_range_km=210.0, odometer_km=11325.0, latitude=31.23, longitude=121.47,
        coord_type="gcj02", speed_kmh=0.0, power_kw=60.5, is_charging=True, is_plugged_in=True,
        locked=True, raw_source="firefly_app",
    )
    asyncio.run(collector.ingest_telemetry(t))
    assert _powers() == [60.5]


def test_firefly_adapter_converts_charging_power_watts_to_kw():
    """蔚来/萤火虫 RVS 接口 soc_status.charging_power 单位为 W，必须换算为 kW。"""
    from backend.adapters.firefly_app import FireflyAppAdapter

    # 快充：59500 W -> 59.5 kW (dc_fast)
    dc = FireflyAppAdapter.parse_status_payload({
        "data": {
            "soc_status": {
                "soc": 33.0,
                "charge_state": 1,
                "charging_power": 59500.0,
                "charging_voltage": 384.5,
                "charging_current": 155.9,
                "remaining_range": 139.0,
            }
        }
    })
    assert dc.is_charging is True
    assert dc.power_kw == 59.5
    assert dc.charge_type == "dc_fast"

    # 慢充：7000 W -> 7.0 kW (ac_slow)
    ac = FireflyAppAdapter.parse_status_payload({
        "data": {
            "soc_status": {
                "soc": 50.0,
                "charge_state": 1,
                "charging_power": 7000.0,
                "remaining_range": 210.0,
            }
        }
    })
    assert ac.is_charging is True
    assert ac.power_kw == 7.0
    assert ac.charge_type == "ac_slow"


def test_sawtooth_soc_sequence_does_not_produce_absurd_power():
    """回归：真实数据里 SOC 是阶梯状且会短暂回升（如 62.0→61.5→62.0），
    旧的两帧差值算法会算出 -58kW 这种荒谬值（NAS 实测）。
    新算法必须给出合理值或干脆不给值。
    """
    from backend.engine.state_machine import VehicleStateMachine
    from backend.models import VehicleTelemetry as VT

    base = datetime(2026, 12, 24, 17, 28, 26)
    rows = []
    with get_db() as conn:
        for i in range(63):
            t = base + timedelta(seconds=i * 13)
            soc = 63.0 - (i // 4) * 0.5
            if i in (29, 30, 31):
                soc += 0.5  # 制造锯齿：SOC 短暂回升
            rows.append((t, soc))
            conn.execute(
                "INSERT INTO vehicle_snapshots (timestamp, state, soc, speed_kmh, power_kw,"
                " odometer_km, latitude, longitude, est_range_km)"
                " VALUES (?, 'driving', ?, ?, 0, 0, 0, 0, 0)",
                (t.isoformat(timespec="seconds"), soc, 60.0),
            )

    now, now_soc = rows[31]
    tel = VT(
        timestamp=now, sample_time_ms=int(now.timestamp() * 1000), state="driving",
        soc=now_soc, est_range_km=0, odometer_km=0, latitude=31.23, longitude=121.47,
        coord_type="gcj02", speed_kmh=60.0, power_kw=0.0, is_charging=False, raw_source="firefly_app",
    )
    with get_db() as conn:
        est = VehicleStateMachine._estimate_drive_power(conn, tel)
    assert est is None or -45.0 <= est <= -2.0, f"锯齿数据导致荒谬功率: {est}"


def test_short_window_does_not_estimate():
    """窗口时间跨度太短时不做估算（单次 0.5% 跳变会被外推成巨大斜率）。"""
    from backend.engine.state_machine import VehicleStateMachine
    from backend.models import VehicleTelemetry as VT

    base = datetime(2026, 12, 24, 19, 0, 0)
    with get_db() as conn:
        for i in range(6):
            t = base + timedelta(seconds=i * 13)
            conn.execute(
                "INSERT INTO vehicle_snapshots (timestamp, state, soc, speed_kmh, power_kw,"
                " odometer_km, latitude, longitude, est_range_km)"
                " VALUES (?, 'driving', ?, ?, 0, 0, 0, 0, 0)",
                (t.isoformat(timespec="seconds"), 60.0 - i * 0.5, 60.0),
            )
    tel = VT(
        timestamp=base + timedelta(seconds=5 * 13), sample_time_ms=int(base.timestamp() * 1000),
        state="driving", soc=57.5, est_range_km=0, odometer_km=0, latitude=31.23, longitude=121.47,
        coord_type="gcj02", speed_kmh=60.0, power_kw=0.0, is_charging=False, raw_source="firefly_app",
    )
    with get_db() as conn:
        assert VehicleStateMachine._estimate_drive_power(conn, tel) is None
