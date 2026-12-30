"""逆地理编码服务：支持高德地图 Web 服务 API 与腾讯位置服务 API（均原生支持 GCJ-02）。

特点：
- 仅在未命中地理围栏且用户配置了高德/腾讯 Key 时触发；
- 内置约 100m 网格 SQLite + 内存缓存（geocode_cache），相同地点不重复消耗配额；
- 超时严格控制在 3.5 秒内，任何网络或配额异常均静默降级为 None，绝不阻塞主采集流程。
"""

from __future__ import annotations

import hashlib
import logging
from typing import Any, Optional

import httpx

from backend.db import get_db, get_setting

logger = logging.getLogger(__name__)

_MEM_CACHE: dict[str, str] = {}
_MEM_CACHE_MAX = 512


def _grid_key(lat: float, lng: float) -> str:
    """约 100 米网格缓存键（小数点后 3 位 ≈ 111m）。"""
    return f"{lat:.3f},{lng:.3f}"


def _read_cache(grid_key: str) -> Optional[str]:
    if grid_key in _MEM_CACHE:
        return _MEM_CACHE[grid_key]
    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT address FROM geocode_cache WHERE grid_key = ?",
                (grid_key,),
            ).fetchone()
            if row and row["address"]:
                addr = str(row["address"])
                if len(_MEM_CACHE) >= _MEM_CACHE_MAX:
                    _MEM_CACHE.clear()
                _MEM_CACHE[grid_key] = addr
                return addr
    except Exception:
        return None
    return None


def _write_cache(grid_key: str, lat: float, lng: float, address: str, provider: str) -> None:
    if not address:
        return
    if len(_MEM_CACHE) >= _MEM_CACHE_MAX:
        _MEM_CACHE.clear()
    _MEM_CACHE[grid_key] = address
    try:
        with get_db() as conn:
            conn.execute(
                """
                INSERT INTO geocode_cache (grid_key, lat, lng, address, provider)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(grid_key) DO UPDATE SET
                    address = excluded.address,
                    provider = excluded.provider,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (grid_key, round(lat, 5), round(lng, 5), address, provider),
            )
    except Exception:
        pass


def parse_amap_regeo(payload: dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    """解析高德 v3/geocode/regeo 响应，返回 (address, error_msg)。"""
    if str(payload.get("status")) != "1":
        info = payload.get("info") or "未知错误"
        infocode = payload.get("infocode") or ""
        return None, f"高德接口返回错误: {info} ({infocode})" if infocode else f"高德接口返回错误: {info}"

    regeo = payload.get("regeocode") or {}
    pois = regeo.get("pois") or []
    comp = regeo.get("addressComponent") or {}
    district = comp.get("district") if isinstance(comp.get("district"), str) else ""
    township = comp.get("township") if isinstance(comp.get("township"), str) else ""

    if isinstance(pois, list) and pois:
        top = pois[0]
        if isinstance(top, dict) and top.get("name"):
            poi_name = str(top["name"]).strip()
            if poi_name:
                return (f"{district}·{poi_name}" if district and district not in poi_name else poi_name), None

    formatted = regeo.get("formatted_address")
    if isinstance(formatted, str) and formatted.strip():
        return formatted.strip(), None

    fallback = f"{district}{township}".strip()
    return (fallback or None), None


def parse_tencent_regeo(payload: dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    """解析腾讯 ws/geocoder/v1 响应，返回 (address, error_msg)。"""
    if payload.get("status") != 0:
        msg = payload.get("message") or f"status={payload.get('status')}"
        return None, f"腾讯地图接口返回错误: {msg}"

    result = payload.get("result") or {}
    comp = result.get("address_component") or {}
    district = str(comp.get("district") or "").strip()

    fmt_addrs = result.get("formatted_addresses") or {}
    recommend = str(fmt_addrs.get("recommend") or "").strip()
    if recommend:
        return (f"{district}·{recommend}" if district and district not in recommend else recommend), None

    pois = result.get("pois") or []
    if isinstance(pois, list) and pois:
        top = pois[0]
        if isinstance(top, dict) and top.get("title"):
            title = str(top["title"]).strip()
            if title:
                return (f"{district}·{title}" if district and district not in title else title), None

    addr = str(result.get("address") or "").strip()
    return (addr or None), None


async def _call_amap(lat: float, lng: float, key: str, timeout: float = 3.5) -> tuple[Optional[str], Optional[str]]:
    url = "https://restapi.amap.com/v3/geocode/regeo"
    params = {
        "key": key,
        "location": f"{lng:.6f},{lat:.6f}",
        "extensions": "all",
        "radius": "200",
        "poitype": "",
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        return parse_amap_regeo(resp.json())


def sign_tencent_request(path: str, params: dict[str, str], sk: str) -> str:
    """按腾讯位置服务 WebServiceAPI 规范计算 SK 签名：md5(path + '?' + sorted_qs + sk)。"""
    sorted_qs = "&".join(f"{k}={params[k]}" for k in sorted(params.keys()))
    raw = f"{path}?{sorted_qs}{sk}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


async def _call_tencent(
    lat: float,
    lng: float,
    key: str,
    sk: str = "",
    timeout: float = 3.5,
) -> tuple[Optional[str], Optional[str]]:
    path = "/ws/geocoder/v1/"
    url = f"https://apis.map.qq.com{path}"
    params = {
        "get_poi": "1",
        "key": key,
        "location": f"{lat:.6f},{lng:.6f}",
    }
    if sk:
        params["sig"] = sign_tencent_request(path, params, sk)
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        return parse_tencent_regeo(resp.json())


def _resolve_providers(cfg: dict[str, Any]) -> list[tuple[str, str, str]]:
    """按配置优先级返回可用的 [(provider, api_key, secret_key), ...]。"""
    provider = str(cfg.get("provider") or "auto").strip().lower()
    if provider == "off":
        return []
    amap_key = str(cfg.get("amap_key") or "").strip()
    tencent_key = str(cfg.get("tencent_key") or "").strip()
    tencent_sk = str(cfg.get("tencent_sk") or "").strip()
    if provider == "amap":
        return [("amap", amap_key, "")] if amap_key else []
    if provider == "tencent":
        return [("tencent", tencent_key, tencent_sk)] if tencent_key else []
    # auto: 高德优先，其次腾讯
    out: list[tuple[str, str, str]] = []
    if amap_key:
        out.append(("amap", amap_key, ""))
    if tencent_key:
        out.append(("tencent", tencent_key, tencent_sk))
    return out


async def reverse_geocode(lat: float, lng: float, use_cache: bool = True) -> Optional[str]:
    """根据 GCJ-02 坐标解析精确地名（带 100m 网格缓存，未配置 Key 或异常时返回 None）。"""
    if not (15.0 <= lat <= 55.0 and 70.0 <= lng <= 140.0):
        return None
    cfg = get_setting("geocode_config", {}) or {}
    providers = _resolve_providers(cfg)
    if not providers:
        return None

    gkey = _grid_key(lat, lng)
    if use_cache:
        cached = _read_cache(gkey)
        if cached:
            return cached

    for name, key, sk in providers:
        try:
            if name == "amap":
                addr, err = await _call_amap(lat, lng, key)
            else:
                addr, err = await _call_tencent(lat, lng, key, sk=sk)
            if addr:
                _write_cache(gkey, lat, lng, addr, name)
                return addr
            if err:
                logger.warning("Reverse geocode (%s) failed: %s", name, err)
        except Exception as e:
            logger.warning("Reverse geocode (%s) error: %s", name, e)
    return None


async def test_geocode_config(
    cfg: dict[str, Any],
    lat: float = 31.2304,
    lng: float = 121.4737,
) -> dict[str, Any]:
    """测试高德/腾讯逆地理编码配置连通性。"""
    providers = _resolve_providers(cfg)
    if not providers:
        return {"ok": False, "error": "请先填写高德或腾讯地图 API Key（且模式不能为关闭）"}

    errors: list[str] = []
    for name, key, sk in providers:
        try:
            if name == "amap":
                addr, err = await _call_amap(lat, lng, key, timeout=5.0)
            else:
                addr, err = await _call_tencent(lat, lng, key, sk=sk, timeout=5.0)
            if addr:
                return {
                    "ok": True,
                    "provider": name,
                    "provider_label": "高德地图" if name == "amap" else "腾讯位置服务",
                    "address": addr,
                }
            errors.append(err or f"{name} 未返回地址")
        except Exception as e:
            errors.append(f"{name}: {e}")
    return {"ok": False, "error": "；".join(errors)}
