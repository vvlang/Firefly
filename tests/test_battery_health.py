"""电池健康与参考容量推算单元测试。"""

from backend.db import get_db
from backend.services.battery_health import compute_battery_health


def test_battery_health_combines_drive_and_charge_and_filters_noise():
    with get_db() as conn:
        # 1. 合法官方行驶样本（ΔSOC=20%, 耗电 7.8 kWh -> 39.0 kWh）
        conn.execute(
            """
            INSERT INTO trips (
                external_trip_id, started_at, ended_at, status,
                start_soc, end_soc, distance_km, duration_min, energy_used_kwh,
                start_lat, start_lng
            ) VALUES
                ('t1', '2026-12-20T08:00:00', '2026-12-20T09:00:00', 'completed', 90, 70, 50, 60, 7.8, 31.23, 121.47),
                ('t2', '2026-12-21T08:00:00', '2026-12-21T09:00:00', 'completed', 85, 55, 80, 75, 11.85, 31.23, 121.47),
                -- ΔSOC 只有 5%（< 10%），应被过滤
                ('t_small', '2026-12-22T08:00:00', '2026-12-22T08:15:00', 'completed', 80, 75, 10, 15, 2.5, 31.23, 121.47),
                -- 非官方行程（external_trip_id 为空），避免循环论证应被过滤
                (NULL, '2026-12-22T09:00:00', '2026-12-22T10:00:00', 'completed', 90, 60, 70, 60, 10.0, 31.23, 121.47)
            """
        )

        # 2. 合法车端充电样本（ΔSOC=50%, 车端实测 19.6 kWh -> 39.2 kWh）
        #    + 官方超充订单（ΔSOC=40%, 桩端 16.8 kWh * 0.94 = 15.792 -> 39.48 kWh）
        #    + 换电记录（应剔除）
        #    + estimated 推算记录（应剔除）
        conn.execute(
            """
            INSERT INTO charge_sessions (
                started_at, ended_at, status, charge_type,
                start_soc, end_soc, start_range_km, end_range_km,
                energy_added_kwh, duration_min, cost_cny, price_per_kwh,
                latitude, longitude, location_name, data_source
            ) VALUES
                ('2026-12-20T22:00:00', '2026-12-21T01:00:00', 'completed', 'ac_slow', 30, 80, 120, 336, 19.6, 180, 6.0, 0.31, 31.23, 121.47, '家充', 'vehicle'),
                ('2026-12-22T12:00:00', '2026-12-22T12:40:00', 'completed', 'dc_fast', 20, 60, 80, 252, 16.8, 40, 25.0, 1.49, 31.23, 121.47, '超充', 'official'),
                ('2026-12-22T18:00:00', '2026-12-22T18:05:00', 'completed', 'swap', 20, 92, 80, 386, 28.5, 5, 40.0, 1.40, 31.23, 121.47, '换电站', 'official'),
                ('2026-12-23T12:00:00', '2026-12-23T14:00:00', 'completed', 'ac_slow', 30, 80, 120, 336, 15.0, 120, 5.0, 0.33, 31.23, 121.47, '推算', 'estimated')
            """
        )

    report = compute_battery_health()
    assert report["drive_sample_count"] == 2
    assert report["charge_sample_count"] == 2
    assert report["total_sample_count"] == 4
    assert 38.8 <= report["drive_estimated_kwh"] <= 39.8
    assert 39.0 <= report["charge_estimated_kwh"] <= 39.8
    assert 38.9 <= report["reference_usable_kwh"] <= 39.8
    assert 95.0 <= report["soh_pct"] <= 100.0
    assert len(report["trend"]) == 4
