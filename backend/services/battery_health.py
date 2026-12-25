"""电池健康（SOH）与参考可用容量推算服务。

从「行驶放电」和「充电充入」两类独立实测样本反推电池当前可用容量（kWh）：
  1. 行驶放电样本（trips）：
     仅采纳官方同步行程（external_trip_id 非空，energy_used_kwh 为车端原生 trip_eng，
     避免用估算耗电反推容量的循环论证），且单次掉电 ΔSOC ≥ 10%。
     单次估算：C = energy_used_kwh / (ΔSOC / 100)
  2. 充电充入样本（charge_sessions）：
     仅采纳非换电、且数据来源为车端实测（vehicle）或官方账单（official）、
     单次充入 ΔSOC ≥ 15% 的充电记录（同样杜绝 estimated 循环论证）。
     车端 chrg_eny 直接按电池端计算；官方桩端账单按典型效率折算（快充 0.94 / 慢充 0.90）。

聚合方式：
  对物理合理区间内的样本按 ΔSOC 加权计算截尾均值（样本 ≥ 6 时剔除最高/最低 10% 离群值），
  并输出相对新车可用基准容量（nominal × usable_ratio）的健康度参考值 SOH（%）。
"""

from __future__ import annotations

from typing import Any, Optional

from backend.db import get_db
from backend.services.battery_profile import battery_status, pack_info

MIN_DRIVE_DELTA_SOC = 10.0
MIN_CHARGE_DELTA_SOC = 15.0
CHARGER_EFFICIENCY = {
    "dc_fast": 0.94,
    "ac_slow": 0.90,
}


def _weighted_trimmed_mean(samples: list[tuple[float, float]]) -> Optional[float]:
    """按权重计算截尾均值。samples: [(capacity_kwh, weight), ...]"""
    if not samples:
        return None
    ordered = sorted(samples, key=lambda item: item[0])
    n = len(ordered)
    if n >= 6:
        trim = max(1, int(n * 0.1))
        ordered = ordered[trim : n - trim]
    total_w = sum(w for _, w in ordered)
    if total_w <= 0:
        return None
    return round(sum(c * w for c, w in ordered) / total_w, 2)


def compute_battery_health(max_samples: int = 80) -> dict[str, Any]:
    """汇总当前车辆的电池健康与参考容量报告。"""
    profile = battery_status()
    pack = profile["battery_pack"]
    info = pack_info(pack)
    nominal_kwh = float(info["nominal_kwh"])
    baseline_usable_kwh = round(nominal_kwh * float(info["usable_ratio"]), 2)
    min_valid_kwh = nominal_kwh * 0.65
    max_valid_kwh = nominal_kwh * 1.15

    drive_samples: list[dict[str, Any]] = []
    charge_samples: list[dict[str, Any]] = []

    with get_db() as conn:
        # 1. 行驶放电样本（仅采纳带 external_trip_id 的官方实测耗电行程）
        trip_rows = conn.execute(
            """
            SELECT id, started_at, start_soc, end_soc, energy_used_kwh, distance_km, avg_outside_temp_c
            FROM trips
            WHERE status = 'completed'
              AND external_trip_id IS NOT NULL
              AND start_soc > 0
              AND end_soc IS NOT NULL
              AND energy_used_kwh > 0
            ORDER BY started_at DESC
            LIMIT 300
            """
        ).fetchall()

        for r in trip_rows:
            delta_soc = float(r["start_soc"]) - float(r["end_soc"])
            if delta_soc < MIN_DRIVE_DELTA_SOC:
                continue
            energy_kwh = float(r["energy_used_kwh"])
            cap = energy_kwh / (delta_soc / 100.0)
            if not (min_valid_kwh <= cap <= max_valid_kwh):
                continue
            drive_samples.append(
                {
                    "date": str(r["started_at"])[:10],
                    "timestamp": str(r["started_at"]),
                    "source": "drive",
                    "capacity_kwh": round(cap, 2),
                    "delta_soc": round(delta_soc, 1),
                    "energy_kwh": round(energy_kwh, 2),
                    "distance_km": round(float(r["distance_km"] or 0.0), 1),
                    "outside_temp_c": r["avg_outside_temp_c"],
                }
            )
            if len(drive_samples) >= max_samples:
                break

        # 2. 充电充入样本（剔除换电与 estimated 推算值；兼容尚未迁移 data_source 列的旧库）
        charge_cols = {c["name"] for c in conn.execute("PRAGMA table_info(charge_sessions)").fetchall()}
        if "data_source" in charge_cols:
            charge_rows = conn.execute(
                """
                SELECT id, started_at, charge_type, start_soc, end_soc,
                       energy_added_kwh, data_source, location_name, outside_temp_c
                FROM charge_sessions
                WHERE status = 'completed'
                  AND charge_type != 'swap'
                  AND start_soc > 0
                  AND end_soc IS NOT NULL
                  AND energy_added_kwh > 0
                  AND data_source IN ('official', 'vehicle')
                ORDER BY started_at DESC
                LIMIT 150
                """
            ).fetchall()
        else:
            charge_rows = conn.execute(
                """
                SELECT id, started_at, charge_type, start_soc, end_soc,
                       energy_added_kwh, 'official' AS data_source, location_name, outside_temp_c
                FROM charge_sessions
                WHERE status = 'completed'
                  AND charge_type != 'swap'
                  AND external_order_id IS NOT NULL
                  AND start_soc > 0
                  AND end_soc IS NOT NULL
                  AND energy_added_kwh > 0
                ORDER BY started_at DESC
                LIMIT 150
                """
            ).fetchall()

        for r in charge_rows:
            delta_soc = float(r["end_soc"]) - float(r["start_soc"])
            if delta_soc < MIN_CHARGE_DELTA_SOC:
                continue
            raw_energy = float(r["energy_added_kwh"])
            data_source = str(r["data_source"] or "")
            eff = 1.0 if data_source == "vehicle" else CHARGER_EFFICIENCY.get(str(r["charge_type"]), 0.92)
            net_energy = raw_energy * eff
            cap = net_energy / (delta_soc / 100.0)
            if not (min_valid_kwh <= cap <= max_valid_kwh):
                continue
            charge_samples.append(
                {
                    "date": str(r["started_at"])[:10],
                    "timestamp": str(r["started_at"]),
                    "source": "charge",
                    "charge_type": r["charge_type"],
                    "data_source": data_source,
                    "efficiency_factor": eff,
                    "capacity_kwh": round(cap, 2),
                    "delta_soc": round(delta_soc, 1),
                    "energy_kwh": round(net_energy, 2),
                    "raw_energy_kwh": round(raw_energy, 2),
                    "location_name": r["location_name"],
                    "outside_temp_c": r["outside_temp_c"],
                }
            )
            if len(charge_samples) >= max_samples:
                break

    drive_est = _weighted_trimmed_mean([(s["capacity_kwh"], s["delta_soc"]) for s in drive_samples[:30]])
    charge_est = _weighted_trimmed_mean([(s["capacity_kwh"], s["delta_soc"]) for s in charge_samples[:30]])

    # 综合所有近期充放电样本（行驶 + 充电）
    combined_pairs: list[tuple[float, float]] = []
    for s in drive_samples[:30]:
        combined_pairs.append((s["capacity_kwh"], s["delta_soc"]))
    for s in charge_samples[:30]:
        # 充电样本权重乘 1.2（大跨度补能通常更稳）
        combined_pairs.append((s["capacity_kwh"], s["delta_soc"] * 1.2))

    estimated_usable_kwh = _weighted_trimmed_mean(combined_pairs)
    measured_kwh = profile.get("battery_capacity_measured_kwh")

    # 兜底：若尚无大跨度样本，则回退到官方行程校准值或新车基准
    reference_kwh = estimated_usable_kwh or (float(measured_kwh) if measured_kwh else None)
    soh_pct: Optional[float] = None
    usable_of_nominal_pct: Optional[float] = None
    if reference_kwh is not None and baseline_usable_kwh > 0:
        soh_pct = round(min(100.0, (reference_kwh / baseline_usable_kwh) * 100.0), 1)
        usable_of_nominal_pct = round((reference_kwh / nominal_kwh) * 100.0, 1)

    total_samples = len(drive_samples) + len(charge_samples)
    if total_samples >= 15:
        confidence = "high"
        confidence_label = "高置信度"
    elif total_samples >= 5:
        confidence = "medium"
        confidence_label = "中置信度"
    else:
        confidence = "low"
        confidence_label = "样本积累中"

    # 合并趋势序列（按时间正序，最多取最近 40 条用于曲线渲染）
    trend = sorted(drive_samples + charge_samples, key=lambda x: x["timestamp"])[-40:]

    return {
        "battery_pack": pack,
        "battery_pack_label": info["label"],
        "battery_chemistry_label": info["chemistry_label"],
        "nominal_kwh": nominal_kwh,
        "baseline_usable_kwh": baseline_usable_kwh,
        "measured_kwh": measured_kwh,
        "reference_usable_kwh": reference_kwh,
        "soh_pct": soh_pct,
        "usable_of_nominal_pct": usable_of_nominal_pct,
        "drive_estimated_kwh": drive_est,
        "drive_sample_count": len(drive_samples),
        "charge_estimated_kwh": charge_est,
        "charge_sample_count": len(charge_samples),
        "total_sample_count": total_samples,
        "confidence": confidence,
        "confidence_label": confidence_label,
        "trend": trend,
        "method_note": (
            "综合单次掉电 ≥10% 的官方行驶耗电样本与单次充入 ≥15% 的实测充电样本"
            "（自动剔除换电与推算记录，充电桩账单按效率系数折算），采用 ΔSOC 加权截尾均值估算参考可用容量。"
        ),
    }
