"""测试离线城市解析与行程足迹（总里程、走过的城市、时间段轨迹叠加）接口。"""

from fastapi.testclient import TestClient

from backend.db import get_db
from backend.main import app
from backend.services.china_cities import resolve_city


def test_resolve_city_coordinates_and_direction_guard():
    # 上海人民广场
    sh = resolve_city(31.2304, 121.4737, "人民广场")
    assert sh is not None and sh["city"] == "上海市"

    # 苏州阳澄湖服务区，地址带“北京方向”不能误判为北京
    sz = resolve_city(31.3694, 120.7699, "阳澄湖服务区(京沪高速北京方向)")
    assert sz is not None and sz["city"] == "苏州市"

    # 无锡梅村服务区（带“上海方向”）应正确识别为无锡市
    wx = resolve_city(31.5225, 120.4338, "无锡梅村服务区上海方向")
    assert wx is not None and wx["city"] == "无锡市"

    # 无效坐标返回 None
    assert resolve_city(0.0, 0.0, "起点") is None
    assert resolve_city(None, None) is None


def test_trips_footprint_endpoint(access_token):
    with get_db() as conn:
        cur = conn.execute(
            """
            INSERT INTO trips (
                started_at, ended_at, status, start_soc, end_soc,
                distance_km, duration_min, energy_used_kwh, consumption_kwh_per_100km,
                start_lat, start_lng, end_lat, end_lng, start_address, end_address
            ) VALUES (?, ?, 'completed', 90, 70, 95.5, 75, 12.5, 13.09, 31.2304, 121.4737, 31.2990, 120.5853, '上海中心', '苏州工业园区')
            """,
            ("2026-11-10T09:00:00", "2026-11-10T10:15:00"),
        )
        t1 = cur.lastrowid
        conn.execute(
            "INSERT INTO trip_points (trip_id, timestamp, latitude, longitude, speed_kmh, soc, power_kw) VALUES (?, ?, ?, ?, 80, 90, -15)",
            (t1, "2026-11-10T09:00:00", 31.2304, 121.4737),
        )
        conn.execute(
            "INSERT INTO trip_points (trip_id, timestamp, latitude, longitude, speed_kmh, soc, power_kw) VALUES (?, ?, ?, ?, 90, 80, -18)",
            (t1, "2026-11-10T09:35:00", 31.3856, 120.9807),
        )
        conn.execute(
            "INSERT INTO trip_points (trip_id, timestamp, latitude, longitude, speed_kmh, soc, power_kw) VALUES (?, ?, ?, ?, 40, 70, -8)",
            (t1, "2026-11-10T10:15:00", 31.2990, 120.5853),
        )

        # 第二条行程（12月，杭州）
        conn.execute(
            """
            INSERT INTO trips (
                started_at, ended_at, status, start_soc, end_soc,
                distance_km, duration_min, energy_used_kwh, consumption_kwh_per_100km,
                start_lat, start_lng, end_lat, end_lng, start_address, end_address
            ) VALUES (?, ?, 'completed', 80, 65, 45.0, 50, 6.0, 13.33, 30.2741, 120.1551, 30.2500, 120.1700, '西湖景区', '钱江新城')
            """,
            ("2026-12-05T14:00:00", "2026-12-05T14:50:00"),
        )

    client = TestClient(app)
    headers = {"X-Access-Token": access_token}

    # 1. 全量汇总
    resp = client.get("/api/v1/trips/footprint", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_trips"] == 2
    assert data["total_distance_km"] == 140.5
    city_names = {c["city"] for c in data["cities"]}
    assert {"上海市", "苏州市", "杭州市"}.issubset(city_names)
    assert len(data["tracks"]) == 2

    # 2. 按时间段过滤（仅 12 月）
    resp_dec = client.get(
        "/api/v1/trips/footprint",
        params={"start_date": "2026-12-01", "end_date": "2026-12-31"},
        headers=headers,
    )
    assert resp_dec.status_code == 200
    dec = resp_dec.json()
    assert dec["total_trips"] == 1
    assert dec["total_distance_km"] == 45.0
    assert [c["city"] for c in dec["cities"]] == ["杭州市"]
    assert len(dec["tracks"]) == 1

    # 3. 按城市过滤（仅苏州市）
    resp_sz = client.get("/api/v1/trips/footprint", params={"city": "苏州市"}, headers=headers)
    assert resp_sz.status_code == 200
    sz_data = resp_sz.json()
    assert sz_data["total_trips"] == 1
    assert sz_data["total_distance_km"] == 95.5
    assert sz_data["tracks"][0]["trip_id"] == t1


def test_official_journey_skips_in_progress_heals_stub_and_dedups_local():
    """验证：
    1. 官方行程 end=False 时不入库；
    2. 历史上已入库的半成品（起点/终点、0.3km）收到完整数据后被正确修复；
    3. 与官方行程重叠的本地 state_machine 重复行程（external_trip_id IS NULL）被自动合并清理。
    """
    from backend.services.collector import collector

    with get_db() as conn:
        conn.execute("DELETE FROM trip_points")
        conn.execute("DELETE FROM trips")

    # 1. end=False 直接跳过
    skipped = collector._upsert_journey_record({
        "trip_id": "990001",
        "start_time": 1798535869,
        "end_time": 1798535990,
        "end": False,
        "trip_odometer": 0.3,
        "trip_eng": 0.1,
    })
    assert skipped is False
    with get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM trips WHERE external_trip_id = '990001'").fetchone()[0] == 0

    # 2. 预置一条旧半成品官方行程 + 一条重叠的本地 state_machine 行程
    with get_db() as conn:
        cur = conn.execute(
            """
            INSERT INTO trips (
                external_trip_id, started_at, ended_at, status,
                start_soc, end_soc, distance_km, duration_min, energy_used_kwh,
                start_lat, start_lng, end_lat, end_lng, start_address, end_address
            ) VALUES (
                '990001', '2026-12-29T17:17:49', '2026-12-29T17:19:00', 'completed',
                100, 99, 0.3, 1.2, 0.1,
                31.2304, 121.4737, 31.2304, 121.4737, '起点', '终点'
            )
            """
        )
        stub_id = cur.lastrowid
        # 哪怕半成品里已有 >5 个点，只要地址是起点/终点或里程不完整，仍必须更新
        for i in range(8):
            conn.execute(
                "INSERT INTO trip_points (trip_id, timestamp, latitude, longitude, speed_kmh, soc, power_kw) VALUES (?, ?, 31.23, 121.47, 10, 100, 0)",
                (stub_id, f"2026-12-29T17:17:{50 + i:02d}"),
            )
        # 重叠的本地状态机行程
        conn.execute(
            """
            INSERT INTO trips (
                external_trip_id, started_at, ended_at, status,
                start_soc, end_soc, distance_km, duration_min, energy_used_kwh,
                start_lat, start_lng, end_lat, end_lng, start_address, end_address
            ) VALUES (
                NULL, '2026-12-29T17:19:50', '2026-12-29T18:19:00', 'completed',
                100, 82.5, 51.0, 59.0, 7.0,
                31.2059, 121.6905, 30.8670, 121.8542, '31.2059, 121.6905', '家 · 家充桩'
            )
            """
        )

    # 3. 收到完整官方行程（end=True），应更新半成品并删掉重复本地行程
    updated = collector._upsert_journey_record({
        "trip_id": "990001",
        "start_time": 1798535869,
        "end_time": 1798539587,
        "end": True,
        "start_soc": 100,
        "end_soc": 82.5,
        "trip_odometer": 51.6,
        "trip_eng": 7.0,
        "journey_duration_by_minutes": 62,
        "start_location": {"poi": "测试起点园区", "poi_latitude": 31.2073, "poi_longitude": 121.6907},
        "end_location": {"poi": "测试终点小区", "poi_latitude": 30.8667, "poi_longitude": 121.8551},
        "track": [
            {"timestamp": 1798535869 + i * 300, "latitude": 31.20 - i * 0.03, "longitude": 121.69 + i * 0.015, "speed": 50}
            for i in range(12)
        ],
    })
    assert updated is True

    with get_db() as conn:
        rows = conn.execute("SELECT * FROM trips ORDER BY id ASC").fetchall()
        assert len(rows) == 1
        r = rows[0]
        assert r["external_trip_id"] == "990001"
        assert r["start_address"] == "测试起点园区"
        assert r["end_address"] == "测试终点小区"
        assert r["distance_km"] == 51.6
        assert abs(r["start_lat"] - 31.2073) < 0.001
        assert abs(r["end_lat"] - 30.8667) < 0.001
        pt_cnt = conn.execute("SELECT COUNT(*) FROM trip_points WHERE trip_id = ?", (r["id"],)).fetchone()[0]
        assert pt_cnt == 12


def test_local_place_name_prefers_known_poi_or_city():
    from backend.engine.state_machine import VehicleStateMachine

    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO trips (
                external_trip_id, started_at, ended_at, status,
                start_soc, end_soc, distance_km, duration_min, energy_used_kwh,
                start_lat, start_lng, end_lat, end_lng, start_address, end_address
            ) VALUES (
                'poi-ref-1', '2026-12-20T09:00:00', '2026-12-20T09:30:00', 'completed',
                80, 75, 10, 30, 1.5,
                31.2073, 121.6907, 30.8667, 121.8551, '测试起点园区', '测试终点小区'
            )
            """
        )
        # 250m 内命中已知官方 POI
        near = VehicleStateMachine._resolve_place_name(conn, 31.2074, 121.6908, None)
        assert near == "测试起点园区"
        # 附近无已知 POI 时，回落到离线城市名而不是裸经纬度
        city_fallback = VehicleStateMachine._resolve_place_name(conn, 30.2741, 120.1551, None)
        assert city_fallback == "杭州市附近"
