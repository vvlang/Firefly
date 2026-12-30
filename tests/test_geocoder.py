"""测试高德 / 腾讯逆地理编码解析、缓存与设置接口脱敏保护。"""

from fastapi.testclient import TestClient

from backend.db import get_setting
from backend.main import app
from backend.services.geocoder import parse_amap_regeo, parse_tencent_regeo, sign_tencent_request


def test_sign_tencent_request_matches_md5_spec():
    import hashlib

    params = {"location": "31.230400,121.473700", "key": "DEMO-KEY", "get_poi": "1"}
    expected = hashlib.md5(
        b"/ws/geocoder/v1/?get_poi=1&key=DEMO-KEY&location=31.230400,121.473700DEMO_SK"
    ).hexdigest()
    assert sign_tencent_request("/ws/geocoder/v1/", params, "DEMO_SK") == expected


def test_parse_amap_regeo_poi_and_error():
    addr, err = parse_amap_regeo({
        "status": "1",
        "regeocode": {
            "formatted_address": "上海市黄浦区南京东路街道人民广场",
            "addressComponent": {"district": "黄浦区", "township": "南京东路街道"},
            "pois": [{"name": "人民广场"}],
        },
    })
    assert err is None
    assert addr == "黄浦区·人民广场"

    addr2, err2 = parse_amap_regeo({"status": "0", "info": "INVALID_USER_KEY", "infocode": "10001"})
    assert addr2 is None
    assert "INVALID_USER_KEY" in (err2 or "")


def test_parse_tencent_regeo_recommend_and_error():
    addr, err = parse_tencent_regeo({
        "status": 0,
        "result": {
            "address": "上海市黄浦区人民大道200号",
            "address_component": {"district": "黄浦区"},
            "formatted_addresses": {"recommend": "人民广场"},
        },
    })
    assert err is None
    assert addr == "黄浦区·人民广场"

    addr2, err2 = parse_tencent_regeo({"status": 121, "message": "此key每日调用量已达到上限"})
    assert addr2 is None
    assert "每日调用量" in (err2 or "")


def test_geocode_settings_masking_and_preserve_secret(access_token):
    client = TestClient(app)
    headers = {"X-Access-Token": access_token}

    # 1. 保存明文高德与腾讯 Key
    r1 = client.put(
        "/api/v1/settings/geocode",
        headers=headers,
        json={
            "provider": "auto",
            "amap_key": "amap_demo_key_1234567890abcdef",
            "tencent_key": "TENCENT-DEMO-KEY-9999",
            "tencent_sk": "tencent_demo_sk_8888",
        },
    )
    assert r1.status_code == 200
    masked = r1.json()["geocode_config"]
    assert "*" in masked["amap_key"] and masked["amap_key"].endswith("cdef")
    assert "*" in masked["tencent_key"] and masked["tencent_key"].endswith("9999")
    assert "*" in masked["tencent_sk"] and masked["tencent_sk"].endswith("8888")

    # 2. 读取设置接口同样返回脱敏值
    r_get = client.get("/api/v1/settings", headers=headers)
    assert r_get.status_code == 200
    gc = r_get.json()["settings"]["geocode_config"]
    assert "*" in gc["amap_key"]
    assert "*" in gc["tencent_key"]
    assert "*" in gc["tencent_sk"]

    # 3. 回传掩码并只切换 provider 时，真实 Key 不应被掩码覆盖
    r2 = client.put(
        "/api/v1/settings/geocode",
        headers=headers,
        json={
            "provider": "tencent",
            "amap_key": gc["amap_key"],
            "tencent_key": gc["tencent_key"],
            "tencent_sk": gc["tencent_sk"],
        },
    )
    assert r2.status_code == 200
    saved = get_setting("geocode_config", {})
    assert saved["provider"] == "tencent"
    assert saved["amap_key"] == "amap_demo_key_1234567890abcdef"
    assert saved["tencent_key"] == "TENCENT-DEMO-KEY-9999"
    assert saved["tencent_sk"] == "tencent_demo_sk_8888"


def test_geofence_update_endpoint(access_token):
    client = TestClient(app)
    headers = {"X-Access-Token": access_token}

    created = client.post(
        "/api/v1/settings/geofences",
        headers=headers,
        json={
            "name": "旧家充",
            "latitude": 31.2304,
            "longitude": 121.4737,
            "radius_m": 200,
            "price_per_kwh": 0.65,
            "category": "home",
        },
    )
    assert created.status_code == 200
    fid = created.json()["id"]

    updated = client.put(
        f"/api/v1/settings/geofences/{fid}",
        headers=headers,
        json={
            "name": "新家充 · 谷电",
            "latitude": 31.2310,
            "longitude": 121.4740,
            "radius_m": 350,
            "price_per_kwh": 0.31,
            "category": "home",
        },
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["name"] == "新家充 · 谷电"
    assert body["radius_m"] == 350
    assert body["price_per_kwh"] == 0.31

    missing = client.put(
        "/api/v1/settings/geofences/999999",
        headers=headers,
        json={
            "name": "不存在",
            "latitude": 31.23,
            "longitude": 121.47,
            "radius_m": 200,
            "price_per_kwh": 0.5,
            "category": "other",
        },
    )
    assert missing.status_code == 404
