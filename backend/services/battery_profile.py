"""萤火虫电池版本识别与可用容量校准。

萤火虫有两款电池（均为设计/标称容量）：
  - 42.1 kWh 磷酸铁锂（欣旺达），CLTC 420 km —— 2025-04 上市版本
  - 60 kWh 三元锂（宁德时代），CLTC 560 km —— 2026-10-23 发布，老车主可永久升级

「设计容量」不等于「可用容量」：车端 SOC 显示窗口只覆盖电池的一部分，
所以用标称容量反推能耗会系统性偏高。实测（42.1 kWh 车，官方行程 dump_energy ÷ SOC）：
起点 39.52 / 终点 39.55 kWh，可用容量约为标称值的 93.9%。

怎么认出装的是哪款电池：
车端 remaining_range 是 CLTC 表显续航，与 SOC 严格线性：

    满电 CLTC 续航 = remaining_range / (soc / 100)

实测本车多组数据：277/0.66=419.7、144/0.345=417.4、420/1.0=420.0 → 恒为 ~420 km。
于是：满电续航 ≈420 → 42.1 kWh 磷酸铁锂；≈560 → 60 kWh 三元锂。
这个信号来自车辆自身状态接口，不需要用户手填，也不需要等官方行程同步。

可用容量的取值优先级（见 resolve_battery_capacity）：
  1. 用户手动覆盖（明确意图，最高优先）
  2. 官方行程实测（dump_energy ÷ SOC，与电池版本无关，最准）
  3. 标称容量 × 可用系数估算（未实测时；42.1 版的系数是实测值，
     60 kWh 三元锂版沿用同一系数，属未经验证的估算）
"""

from typing import Any, Optional

from backend.adapters.charge_capture import estimate_battery_capacity_from_trip as _estimate_capacity
from backend.db import get_setting, set_setting

__all__ = [
    "PACKS",
    "DEFAULT_PACK",
    "pack_info",
    "full_cltc_range_km",
    "detect_pack",
    "estimate_battery_capacity_from_trip",
    "resolve_battery_capacity",
    "apply_pack",
    "battery_status",
]

# 电池版本表：设计容量 / CLTC 续航 / 化学体系 / 可用系数
PACKS: dict[str, dict[str, Any]] = {
    "42.1": {
        "nominal_kwh": 42.1,
        "cltc_range_km": 420.0,
        "chemistry": "LFP",
        "chemistry_label": "磷酸铁锂",
        "label": "42.1 kWh 磷酸铁锂",
        # 实测：39.53 / 42.1 = 0.939
        "usable_ratio": 0.939,
        "usable_ratio_verified": True,
    },
    "60": {
        "nominal_kwh": 60.0,
        "cltc_range_km": 560.0,
        "chemistry": "NMC",
        "chemistry_label": "三元锂",
        "label": "60 kWh 三元锂",
        # 未实测（没有 60 kWh 版本的车端数据），沿用 42.1 版的比例作估算
        "usable_ratio": 0.939,
        "usable_ratio_verified": False,
    },
}

# 满电 CLTC 续航容差（±6%）。420×1.06=445，560×0.94=526，中间 445~526 判为未知
_RANGE_TOLERANCE = 0.06
_MIN_SOC_FOR_DETECT = 30.0

DEFAULT_PACK = "42.1"


def pack_info(pack: str) -> dict[str, Any]:
    return PACKS.get(pack, PACKS[DEFAULT_PACK])


def full_cltc_range_km(soc: float, remaining_range_km: float) -> Optional[float]:
    """由 SOC 与表显续航反推满电 CLTC 续航（km）。

    SOC 太低时表显续航非线性误差被放大，不参与判定。
    """
    try:
        soc_f = float(soc)
        rng_f = float(remaining_range_km)
    except (TypeError, ValueError):
        return None
    if soc_f < _MIN_SOC_FOR_DETECT or soc_f > 100 or rng_f <= 0:
        return None
    return rng_f / (soc_f / 100.0)


def detect_pack(soc: float, remaining_range_km: float) -> Optional[str]:
    """根据 SOC + 表显续航识别电池版本（'42.1' / '60' / None=无法判定）。

    充电状态下表显续航可能已含充电预估（不再与 SOC 线性），调用方需自行跳过。
    """
    full = full_cltc_range_km(soc, remaining_range_km)
    if full is None:
        return None
    best: Optional[str] = None
    best_diff = float("inf")
    for key, info in PACKS.items():
        diff = abs(full - info["cltc_range_km"]) / info["cltc_range_km"]
        if diff <= _RANGE_TOLERANCE and diff < best_diff:
            best = key
            best_diff = diff
    return best


def estimate_battery_capacity_from_trip(trip: dict[str, Any]) -> Optional[float]:
    """从官方行程数据反推电池真实可用容量（kWh）。

    实现见 backend/adapters/charge_capture.py，此处直接转出，
    避免同一算法在两处各写一份导致口径漂移。
    """
    return _estimate_capacity(trip)


def resolve_battery_capacity() -> tuple[float, str]:
    """返回 (生效可用容量 kWh, 来源标记)。

    来源标记：override=用户手动覆盖 / measured=官方行程实测 / estimated=标称估算
    """
    override = get_setting("battery_capacity_override_kwh", None)
    if override is not None:
        try:
            value = float(override)
            if 10.0 <= value <= 150.0:
                return value, "override"
        except (TypeError, ValueError):
            pass

    measured = get_setting("battery_capacity_measured_kwh", None)
    if measured is not None:
        try:
            value = float(measured)
            if 10.0 <= value <= 150.0:
                return value, "measured"
        except (TypeError, ValueError):
            pass
    pack = str(get_setting("battery_pack", DEFAULT_PACK) or DEFAULT_PACK)
    info = pack_info(pack)
    return round(info["nominal_kwh"] * info["usable_ratio"], 2), "estimated"


def apply_pack(pack: str, user_set: bool = False) -> bool:
    """把识别到的电池版本写入设置（标称容量 / 化学体系 / CLTC 续航）。

    user_set=True 表示这是用户主动选择的版本，自动识别不再覆盖。
    返回是否发生了写入。

    注意：实测可用容量是针对具体电池包测出来的，换版本后必须作废，
    否则会把旧电池包的容量用到新包上（60 kWh 版会一直按 39.5 kWh 算）。
    """
    if pack not in PACKS:
        return False
    info = PACKS[pack]
    changed = False
    previous = get_setting("battery_pack", None)
    if previous != pack:
        set_setting("battery_pack", pack)
        changed = True
        # 换了电池版本 → 旧包的实测容量作废，等新版本的官方行程重新校准
        if get_setting("battery_capacity_measured_kwh", None) is not None:
            set_setting("battery_capacity_measured_kwh", None)
    if get_setting("battery_capacity_kwh", None) != info["nominal_kwh"]:
        set_setting("battery_capacity_kwh", info["nominal_kwh"])
        changed = True
    if get_setting("battery_chemistry", None) != info["chemistry"]:
        set_setting("battery_chemistry", info["chemistry"])
        changed = True
    if get_setting("cltc_range_km", None) != info["cltc_range_km"]:
        set_setting("cltc_range_km", info["cltc_range_km"])
        changed = True
    if user_set and not get_setting("battery_pack_user_set", False):
        set_setting("battery_pack_user_set", True)
        changed = True
    return changed


def battery_status() -> dict[str, Any]:
    """给前端用的电池状态汇总。"""
    pack = str(get_setting("battery_pack", DEFAULT_PACK) or DEFAULT_PACK)
    info = pack_info(pack)
    measured = get_setting("battery_capacity_measured_kwh", None)
    override = get_setting("battery_capacity_override_kwh", None)
    effective, source = resolve_battery_capacity()
    detected = get_setting("battery_pack_detected", None)
    return {
        "battery_pack": pack,
        "battery_pack_label": info["label"],
        "battery_chemistry": info["chemistry"],
        "battery_chemistry_label": info["chemistry_label"],
        "battery_pack_user_set": bool(get_setting("battery_pack_user_set", False)),
        "battery_pack_detected": detected,
        "battery_capacity_nominal_kwh": info["nominal_kwh"],
        "battery_capacity_measured_kwh": measured,
        "battery_capacity_override_kwh": override,
        "battery_capacity_effective_kwh": effective,
        "battery_capacity_source": source,
        "cltc_range_km": float(get_setting("cltc_range_km", info["cltc_range_km"]) or info["cltc_range_km"]),
    }
