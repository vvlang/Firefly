"""自动充电记录能力测试（不依赖官方订单）。

覆盖「装好 FireflyMate 之后，什么样的充电能被记录、记录得准不准」：
  - 第三方快充桩（非官方）→ 自动记录，无需官方订单
  - 家充（地理围栏内）→ 自动记录，且用围栏单价
  - 车端上报 chrg_eny 时以车端值为准（更准）
  - 车端值缺失时兜底用 SOC 差推算，并标记为 estimated
  - 官方订单后到时融合修正自动记录（不产生重复条目）
  - 充电态不会被「休眠帧跳过」逻辑丢弃
"""

import asyncio
from datetime import datetime, timedelta

import pytest

from backend.db import get_db, set_setting
from backend.models import VehicleTelemetry
from backend.routers.charges import ChargeCaptureImportRequest, import_charge_capture
from backend.services.collector import collector


def _frame(ts, soc, power, lat=31.2400, lng=121.4900, chrg_eny=None, address=None):
    return VehicleTelemetry(
        timestamp=ts,
        sample_time_ms=int(ts.timestamp() * 1000),
        state="charging",
        soc=soc,
        est_range_km=round(soc * 4.2, 1),
        odometer_km=11325.0,
        latitude=lat,
        longitude=lng,
        coord_type="gcj02",
        speed_kmh=0.0,
        power_kw=power,
        is_charging=True,
        is_plugged_in=True,
        voltage_v=380.0,
        current_a=100.0,
        session_charge_kwh=chrg_eny,
        locked=True,
        address=address,
        raw_source="firefly_app",
    )


@pytest.fixture(autouse=True)
def _clean_charges():
    with get_db() as conn:
        conn.execute("DELETE FROM charge_sessions")
        conn.execute("DELETE FROM charge_points")
        conn.execute("DELETE FROM geofences")
        conn.execute("DELETE FROM settings WHERE key = 'firefly_config'")
        for key in ("battery_capacity_kwh", "battery_capacity_measured_kwh", "battery_capacity_override_kwh"):
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
    # 标称容量 42.1 kWh；未实测时生效容量 = 标称 × 可用系数 0.939 ≈ 39.53
    set_setting("battery_capacity_kwh", 42.1)
    set_setting("battery_pack", "42.1")
    yield


def _sessions():
    with get_db() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM charge_sessions ORDER BY id").fetchall()]


def test_third_party_fast_charge_recorded_without_official_order():
    """第三方快充桩：没有官方订单，也必须被自动记录。"""
    base = datetime(2026, 12, 25, 9, 0, 0)
    asyncio.run(collector.ingest_telemetry(
        _frame(base - timedelta(minutes=1), 30.0, 0.0, address="某第三方充电站")))
    for i in range(15):
        mins = (i + 1)
        chrg = round(min(120.0 * mins / 60.0, 30.0), 3)
        soc = 30 + min(50.0, chrg / 42.1 * 100)
        asyncio.run(collector.ingest_telemetry(
            _frame(base + timedelta(minutes=mins), soc, 120.0, chrg_eny=chrg, address="某第三方充电站")))
    asyncio.run(collector.ingest_telemetry(
        _frame(base + timedelta(minutes=16), 80.0, 0.0, chrg_eny=30.0, address="某第三方充电站")))

    rows = _sessions()
    assert len(rows) == 1, "第三方充电应被自动记录"
    row = rows[0]
    assert row["charge_type"] == "dc_fast", "120kW 应识别为直流快充"
    assert row["energy_added_kwh"] == pytest.approx(30.0, abs=0.1), "应采用车端上报的电量"
    assert row["data_source"] == "vehicle", "来源应标记为车端实测"
    assert row["external_order_id"] is None, "第三方充电本就没有官方订单"
    assert row["location_name"] == "某第三方充电站", "站名取自车端地址"
    assert row["max_power_kw"] == pytest.approx(120.0, abs=0.1)
    # 功率曲线应有采样点
    with get_db() as conn:
        pts = conn.execute("SELECT COUNT(*) c FROM charge_points").fetchone()["c"]
    assert pts > 10, "应记录功率曲线"


def test_home_charge_uses_geofence_price():
    """家充：命中地理围栏 → 站名与单价都来自围栏。"""
    with get_db() as conn:
        conn.execute(
            "INSERT INTO geofences (name,latitude,longitude,radius_m,price_per_kwh,category) "
            "VALUES ('家 · 家充桩', 31.2304, 121.4737, 300, 0.31, 'home')"
        )
    base = datetime(2026, 12, 25, 20, 0, 0)
    asyncio.run(collector.ingest_telemetry(
        _frame(base - timedelta(minutes=1), 40.0, 0.0, lat=31.2304, lng=121.4737)))
    for i in range(18):
        mins = (i + 1) * 10
        chrg = round(min(7.0 * mins / 60.0, 7.5), 3)
        soc = 40 + min(15.0, chrg / 42.1 * 100)
        asyncio.run(collector.ingest_telemetry(
            _frame(base + timedelta(minutes=mins), soc, 7.0, lat=31.2304, lng=121.4737, chrg_eny=chrg)))
    asyncio.run(collector.ingest_telemetry(
        _frame(base + timedelta(minutes=181), 55.0, 0.0, lat=31.2304, lng=121.4737, chrg_eny=7.5)))

    rows = _sessions()
    assert len(rows) == 1
    row = rows[0]
    assert row["charge_type"] == "ac_slow", "7kW 应识别为交流慢充"
    assert row["location_name"] == "家 · 家充桩", "站名应来自围栏"
    assert row["price_per_kwh"] == pytest.approx(0.31), "单价应来自围栏"
    assert row["cost_cny"] == pytest.approx(row["energy_added_kwh"] * 0.31, abs=0.05)


def test_fallback_to_soc_estimate_when_vehicle_value_missing():
    """车端未上报 chrg_eny 时，兜底用 SOC 差推算并标记为 estimated。"""
    base = datetime(2026, 12, 26, 9, 0, 0)
    asyncio.run(collector.ingest_telemetry(
        _frame(base - timedelta(minutes=1), 30.0, 0.0, address="某第三方充电站")))
    for i in range(10):
        asyncio.run(collector.ingest_telemetry(
            _frame(base + timedelta(minutes=(i + 1) * 6), 30 + i * 5, 50.0,
                   chrg_eny=None, address="某第三方充电站")))
    asyncio.run(collector.ingest_telemetry(
        _frame(base + timedelta(minutes=61), 80.0, 0.0, chrg_eny=None, address="某第三方充电站")))

    rows = _sessions()
    assert len(rows) == 1
    row = rows[0]
    assert row["data_source"] == "estimated", "缺车端值时应标记为估算"
    # 生效容量 = 标称 42.1 × 可用系数 0.939 ≈ 39.53 kWh（标称值会高估约 6%）
    assert row["energy_added_kwh"] == pytest.approx(50 / 100 * 42.1 * 0.939, abs=0.05)


def test_official_order_merges_into_auto_recorded_session():
    """官方订单后到 → 融合修正自动记录，不产生重复条目。"""
    base = datetime(2026, 12, 25, 9, 0, 0)
    asyncio.run(collector.ingest_telemetry(
        _frame(base - timedelta(minutes=1), 30.0, 0.0, address="某第三方充电站")))
    for i in range(12):
        mins = (i + 1) * 2
        chrg = round(min(120.0 * mins / 60.0, 28.0), 3)
        soc = 30 + min(50.0, chrg / 42.1 * 100)
        asyncio.run(collector.ingest_telemetry(
            _frame(base + timedelta(minutes=mins), soc, 120.0, chrg_eny=chrg, address="某第三方充电站")))
    asyncio.run(collector.ingest_telemetry(
        _frame(base + timedelta(minutes=25), 80.0, 0.0, chrg_eny=28.0, address="某第三方充电站")))

    before = _sessions()
    assert len(before) == 1
    assert before[0]["data_source"] == "vehicle"
    assert before[0]["external_order_id"] is None

    order = {
        "order_id": "900000000000000001",
        "type": "charge",
        "consume_power": 28.399,
        "start_time": int(base.timestamp()),
        "end_time": int((base + timedelta(minutes=25)).timestamp()),
        "charge_duration": 1500,
        "status": "finished",
        "pay_status_desc": "已支付",
        "actual_price": 44.55,
        "electricity_price": 33.65,
        "service_price": 10.9,
        "group_name": "示例中心 蔚来超充站",
        "spot_name": "蔚来超充站 2号柜",
        "operator_name": "NIO Power",
        "charge_model": "扫码充电",
    }
    import json

    res = asyncio.run(import_charge_capture(
        ChargeCaptureImportRequest(raw_text=json.dumps(order))))
    assert res["summary"]["merged"] == 1, "应融合进已有自动记录"

    after = _sessions()
    assert len(after) == 1, "融合后不应新增条目"
    row = after[0]
    assert row["energy_added_kwh"] == pytest.approx(28.399, abs=0.01), "度数应被官方值修正"
    assert row["cost_cny"] == pytest.approx(44.55, abs=0.01), "费用应被官方值修正"
    assert row["electricity_price"] == pytest.approx(33.65)
    assert row["service_price"] == pytest.approx(10.9)
    assert row["data_source"] == "official"
    assert row["external_order_id"] == "900000000000000001"
    assert row["location_name"] == "示例中心 蔚来超充站"


def test_charging_frames_are_not_dropped_as_dormant():
    """充电中的帧不能被「休眠帧跳过」逻辑丢掉（sample_time 不变也必须记录）。"""
    base = datetime(2026, 12, 27, 9, 0, 0)
    ts = base
    # 两帧 sample_time_ms 完全相同，但处于充电态
    f1 = _frame(ts, 30.0, 50.0, chrg_eny=1.0)
    f2 = _frame(ts, 32.0, 50.0, chrg_eny=2.0)
    asyncio.run(collector.ingest_telemetry(f1))
    asyncio.run(collector.ingest_telemetry(f2))
    with get_db() as conn:
        pts = conn.execute("SELECT COUNT(*) c FROM charge_points").fetchone()["c"]
    assert pts == 2, "充电态帧必须全部落库（不得被当作休眠重复帧跳过）"


def test_pick_charge_energy_rejects_impossible_vehicle_value():
    """车端值明显不可能（超过电池容量 1.5 倍）时必须回退，不写离谱数据。"""
    from backend.engine.state_machine import VehicleStateMachine

    pick = VehicleStateMachine._pick_charge_energy
    # 车端报 500 kWh（电池才 42.1）→ 回退 SOC 差
    assert pick(500.0, 21.0, 0.0, 42.1) == pytest.approx(21.0)
    # 车端值缺失 → 用 SOC 差
    assert pick(None, 21.0, 0.0, 42.1) == pytest.approx(21.0)
    # 车端值正常 → 采用车端值
    assert pick(28.0, 21.0, 30.0, 42.1) == pytest.approx(28.0)
