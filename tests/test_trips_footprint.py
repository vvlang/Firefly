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
