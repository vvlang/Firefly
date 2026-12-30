import asyncio
import logging
from datetime import datetime
from typing import Any, Optional

from backend.adapters.charge_capture import estimate_battery_capacity_from_trip
from backend.adapters.firefly_app import FireflyAppAdapter, FireflyTokenExpiredError
from backend.adapters.http_generic import GenericHTTPAdapter
from backend.adapters.simulator import FireflySimulatorAdapter
from backend.adapters.webhook import WebhookAdapter
from backend.db import get_db, get_setting, set_setting
from backend.engine.state_machine import VehicleStateMachine
from backend.models import VehicleTelemetry
from backend.services.battery_profile import apply_pack, detect_pack
from backend.services.notifier import send_notification

logger = logging.getLogger(__name__)


class CollectorService:
    """自适应后台采集调度器：负责按车态动态调整轮询频率、同步官方行程、Token 过期告警"""

    def __init__(self) -> None:
        self.state_machine = VehicleStateMachine()
        self.simulator = FireflySimulatorAdapter()
        self.webhook = WebhookAdapter()
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self.last_poll_at: Optional[str] = None
        self.last_error: Optional[str] = None
        self.last_state: str = "parked"
        self.basic_stats: dict[str, Any] = {}
        self._last_token_alert_at: Optional[datetime] = None
        self.history_sync_state: dict[str, Any] = {
            "running": False,
            "months_scanned": 0,
            "total_found": 0,
            "synced_count": 0,
            "skipped_count": 0,
            "current_month": "",
            "last_finished_at": None,
            "error": None,
        }
        self._history_task: Optional[asyncio.Task] = None

    def get_active_adapter_name(self) -> str:
        return str(get_setting("active_adapter", "firefly_app"))

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        # 启动后稍等 1 秒即执行首次采集
        await asyncio.sleep(1.0)
        while self._running:
            adapter_name = self.get_active_adapter_name()
            if adapter_name != "webhook":
                try:
                    await self.poll_once()
                except Exception as e:
                    logger.warning("Background poll error: %s", e)

            active_sec = int(get_setting("poll_interval_active_sec", 20) or 20)
            idle_sec = int(get_setting("poll_interval_idle_sec", 180) or 180)
            sleep_sec = active_sec if self.last_state in ("driving", "charging", "swapping") else idle_sec
            await asyncio.sleep(max(5, sleep_sec))

    async def poll_once(self) -> dict[str, Any]:
        adapter_name = self.get_active_adapter_name()
        if adapter_name == "firefly_app":
            adapter = FireflyAppAdapter()
        elif adapter_name == "http_generic":
            adapter = GenericHTTPAdapter()
        elif adapter_name == "simulator":
            adapter = self.simulator
        else:
            return {"ok": False, "error": "当前为 Webhook 被动上报模式，无需主动拉取"}

        try:
            telemetry = await adapter.fetch()
            # 电池版本识别：车端 SOC + 表显续航 → 满电 CLTC 续航 → 判定 42.1 / 60 kWh 版本
            # 充电时表显续航可能含充电预估，线性关系不成立，跳过
            if adapter_name == "firefly_app" and not telemetry.is_charging:
                self._detect_battery_pack(telemetry.soc, telemetry.est_range_km)
            res = await self.state_machine.process(telemetry, emit_notifications=True)
            self.last_poll_at = datetime.now().isoformat(timespec="seconds")
            self.last_error = None
            self.last_state = telemetry.state

            # 如果支持官方最新行程同步（如 firefly_app 的无 sign 行程网关），顺手同步去重入库
            if hasattr(adapter, "fetch_latest_journey"):
                journey_data = await adapter.fetch_latest_journey()
                if journey_data:
                    await self._sync_official_journey(journey_data, adapter)

            return {"ok": True, "adapter": adapter_name, "telemetry": telemetry.model_dump(), "result": res}
        except FireflyTokenExpiredError as e:
            self.last_error = str(e)
            now = datetime.now()
            if (
                self._last_token_alert_at is None
                or (now - self._last_token_alert_at).total_seconds() >= 6 * 3600
            ):
                self._last_token_alert_at = now
                cfg = get_setting("notify_config", {}) or {}
                if cfg.get("notify_token_expired", True):
                    await send_notification(
                        "token_expired",
                        "🔑 FireflyMate Token 已过期",
                        f"{e}\n请在手机用 Stream 重新抓取一次 firefly App 的 status 请求并在设置页更新。",
                    )
            return {"ok": False, "adapter": adapter_name, "error": str(e), "token_expired": True}
        except Exception as e:
            self.last_error = str(e)
            return {"ok": False, "adapter": adapter_name, "error": str(e)}

    async def ingest_telemetry(self, telemetry: VehicleTelemetry) -> dict[str, Any]:
        self.webhook.push(telemetry)
        res = await self.state_machine.process(telemetry, emit_notifications=True)
        self.last_poll_at = datetime.now().isoformat(timespec="seconds")
        self.last_error = None
        self.last_state = telemetry.state
        return {"ok": True, "result": res}

    async def _sync_official_journey(self, data: dict[str, Any], adapter: Optional[Any] = None) -> None:
        basic = data.get("basic_data")
        if isinstance(basic, dict):
            self.basic_stats = basic
            set_setting("firefly_basic_stats", basic)

        j = data.get("journey")
        if not isinstance(j, dict):
            return
        # 官方行程尚未结束（end == False）时地址/里程/轨迹都不完整，暂不入库；
        # 行驶中由本地 state_machine 实时跟踪，待官方行程 end == True 后再同步并合并去重。
        if j.get("end") is False:
            return
        ext_id = str(j.get("trip_id") or j.get("journey_id") or "").strip()
        if not ext_id:
            return
        detail = None
        if adapter and hasattr(adapter, "fetch_journey_detail"):
            detail = await adapter.fetch_journey_detail(ext_id)
        record = detail or j
        if record.get("end") is False:
            return
        self._upsert_journey_record(record)

    def _calibrate_battery_capacity(self, trip: dict[str, Any]) -> Optional[float]:
        """用官方行程数据校准电池可用容量，并持久化到设置。

        官方行程的 start_dump_energy / end_dump_energy 是电池剩余的可用能量（kWh），
        与同期 SOC 严格线性：可用容量 = dump_energy ÷ (soc/100)。
        实测同一次行程起点/终点分别算出 39.52 / 39.55 kWh，一致性很好。

        标称容量（如 42.1 kWh）会系统性高估约 6%，用它反推的能耗与功率都会偏高。
        这里只写实测值 battery_capacity_measured_kwh，不再覆盖标称容量
        （标称容量代表电池版本设计值，与实测可用容量是两个不同的量）。
        生效容量的优先级由 resolve_battery_capacity 统一裁决。
        """
        capacity = estimate_battery_capacity_from_trip(trip)
        if capacity is None:
            return None
        measured = get_setting("battery_capacity_measured_kwh", None)
        # 已有实测值且与新值接近（±2%）→ 不更新，避免抖动
        if measured is not None:
            try:
                if abs(float(measured) - capacity) / capacity <= 0.02:
                    return float(measured)
            except (TypeError, ValueError):
                pass
        set_setting("battery_capacity_measured_kwh", capacity)
        return capacity

    def _detect_battery_pack(self, soc: float, remaining_range_km: float) -> Optional[str]:
        """根据车端 SOC + 表显续航识别电池版本（42.1 kWh 磷酸铁锂 / 60 kWh 三元锂）。

        满电 CLTC 续航 = remaining_range ÷ (soc/100)，实测该值对本车恒为 ~420 km，
        对应 42.1 kWh 版本；60 kWh 版本应为 ~560 km。
        用户手动指定过版本时不覆盖。
        """
        if get_setting("battery_pack_user_set", False):
            return None
        pack = detect_pack(soc, remaining_range_km)
        if pack is None:
            return None
        if get_setting("battery_pack_detected", None) != pack:
            set_setting("battery_pack_detected", pack)
        apply_pack(pack)
        return pack

    def _upsert_journey_record(self, j: dict[str, Any]) -> bool:
        """将官方行程（摘要或含逐秒 track 的详情）幂等写入 trips & trip_points，返回是否新写入或补全"""
        ext_id = str(j.get("trip_id") or j.get("journey_id") or "").strip()
        if not ext_id:
            return False
        # 跳过尚未结束的官方行程，避免把半成品（起点/终点缺失、里程 0.3km）写死入库
        if j.get("end") is False:
            return False

        start_ts = int(j.get("start_time") or 0)
        end_ts = int(j.get("end_time") or 0)
        if not start_ts or not end_ts:
            return False

        started_at = datetime.fromtimestamp(start_ts).isoformat(timespec="seconds")
        ended_at = datetime.fromtimestamp(end_ts).isoformat(timespec="seconds")
        dist = float(j.get("trip_odometer") or j.get("distance") or 0.0)
        dur = float(j.get("journey_duration_by_minutes") or max(1.0, (end_ts - start_ts) / 60.0))
        avg_spd = float(j.get("avg_speed") or 0.0)
        max_spd = float(j.get("max_speed") or 0.0)
        r_acc = int(j.get("rapid_acceleration") or 0)
        r_dec = int(j.get("rapid_deceleration") or 0)
        r_swv = int(j.get("rapid_swerve") or 0)

        start_soc = float(j.get("start_soc") or 0.0)
        end_soc = float(j["end_soc"]) if j.get("end_soc") is not None else None
        start_range = float(j.get("start_remaining_range") or 0.0)
        end_range = float(j["end_remaining_range"]) if j.get("end_remaining_range") is not None else None
        energy_used = float(j.get("trip_eng") or 0.0)
        consumption = float(j.get("trip_average_drive_consum") or 0.0)
        if consumption <= 0 and dist >= 0.3 and energy_used > 0:
            consumption = round(energy_used / dist * 100.0, 1)

        # 电池可用容量校准：官方行程的 dump_energy 与 SOC 严格对应，
        # 可反推真实可用容量（实测比标称值低约 6%），后续所有功率/能耗估算都用它
        self._calibrate_battery_capacity(j)

        dri_pct = j.get("dri_eng_pct")
        reg_pct = j.get("reg_eng_pct")
        hv_pct = j.get("hv_ass_eng_pct")
        lv_pct = j.get("lv_ass_eng_pct")
        evaluation = str(j.get("evaluation") or "")

        s_loc = j.get("start_location") or {}
        e_loc = j.get("end_location") or {}
        s_addr = (s_loc.get("poi") or s_loc.get("address") or "").strip() or "起点"
        e_addr = (e_loc.get("poi") or e_loc.get("address") or "").strip() or "终点"
        s_lat = float(s_loc.get("poi_latitude") or 0.0)
        s_lng = float(s_loc.get("poi_longitude") or 0.0)
        e_lat = float(e_loc.get("poi_latitude") or 0.0)
        e_lng = float(e_loc.get("poi_longitude") or 0.0)

        raw_track = j.get("track") if isinstance(j.get("track"), list) else []
        # 如果官方 location 缺少经纬度，但 track 里有轨迹点，用首尾轨迹点补齐起终点坐标
        if raw_track:
            first_pt, last_pt = raw_track[0], raw_track[-1]
            if (not s_lat or not s_lng) and first_pt.get("latitude") and first_pt.get("longitude"):
                s_lat = float(first_pt["latitude"])
                s_lng = float(first_pt["longitude"])
            if (not e_lat or not e_lng) and last_pt.get("latitude") and last_pt.get("longitude"):
                e_lat = float(last_pt["latitude"])
                e_lng = float(last_pt["longitude"])
        if not s_lat or not s_lng:
            s_lat, s_lng = 31.2304, 121.4737
        if not e_lat or not e_lng:
            e_lat, e_lng = 31.2304, 121.4737

        with get_db() as conn:
            exists = conn.execute(
                """
                SELECT id, ended_at, distance_km, energy_used_kwh, start_address, end_address
                FROM trips WHERE external_trip_id = ?
                """,
                (ext_id,),
            ).fetchone()

            if exists:
                tid = exists["id"]
                pt_cnt = conn.execute("SELECT COUNT(*) AS c FROM trip_points WHERE trip_id = ?", (tid,)).fetchone()["c"]
                has_real_addr = (
                    (exists["start_address"] or "") not in ("", "起点")
                    and (exists["end_address"] or "") not in ("", "终点")
                )
                dist_matches = abs(float(exists["distance_km"] or 0.0) - dist) < 0.5
                # 仅当已有完整轨迹、能耗、真实地名且里程已完整时才跳过
                if pt_cnt > 5 and (exists["energy_used_kwh"] or 0) > 0 and has_real_addr and dist_matches:
                    self._dedup_local_trips(conn, started_at, ended_at, tid)
                    return False
                conn.execute(
                    """
                    UPDATE trips SET
                        started_at = ?, ended_at = ?,
                        start_soc = CASE WHEN ? > 0 THEN ? ELSE start_soc END,
                        end_soc = COALESCE(?, end_soc),
                        start_range_km = CASE WHEN ? > 0 THEN ? ELSE start_range_km END,
                        end_range_km = COALESCE(?, end_range_km),
                        distance_km = ?, duration_min = ?,
                        energy_used_kwh = CASE WHEN ? > 0 THEN ? ELSE energy_used_kwh END,
                        consumption_kwh_per_100km = CASE WHEN ? > 0 THEN ? ELSE consumption_kwh_per_100km END,
                        avg_speed_kmh = ?, max_speed_kmh = ?,
                        rapid_accel = ?, rapid_decel = ?, rapid_swerve = ?,
                        dri_eng_pct = COALESCE(?, dri_eng_pct),
                        reg_eng_pct = COALESCE(?, reg_eng_pct),
                        hv_ass_eng_pct = COALESCE(?, hv_ass_eng_pct),
                        lv_ass_eng_pct = COALESCE(?, lv_ass_eng_pct),
                        evaluation = CASE WHEN ? != '' THEN ? ELSE evaluation END,
                        start_lat = ?, start_lng = ?, end_lat = ?, end_lng = ?,
                        start_address = CASE WHEN ? NOT IN ('', '起点') THEN ? ELSE start_address END,
                        end_address = CASE WHEN ? NOT IN ('', '终点') THEN ? ELSE end_address END
                    WHERE id = ?
                    """,
                    (
                        started_at, ended_at,
                        start_soc, start_soc, end_soc,
                        start_range, start_range, end_range,
                        round(dist, 2), round(dur, 1),
                        round(energy_used, 2), round(energy_used, 2),
                        round(consumption, 2), round(consumption, 2),
                        round(avg_spd, 1), round(max_spd, 1),
                        r_acc, r_dec, r_swv,
                        dri_pct, reg_pct, hv_pct, lv_pct,
                        evaluation, evaluation,
                        s_lat, s_lng, e_lat, e_lng,
                        s_addr, s_addr, e_addr, e_addr, tid,
                    ),
                )
                if raw_track and (pt_cnt <= 5 or len(raw_track) > pt_cnt * 1.2):
                    conn.execute("DELETE FROM trip_points WHERE trip_id = ?", (tid,))
                    self._insert_sampled_track(conn, tid, raw_track, start_soc, end_soc)
                self._dedup_local_trips(conn, started_at, ended_at, tid)
                return True

            cur = conn.execute(
                """
                INSERT INTO trips (
                    external_trip_id, started_at, ended_at, status,
                    start_soc, end_soc, start_range_km, end_range_km,
                    distance_km, duration_min, energy_used_kwh, consumption_kwh_per_100km,
                    avg_speed_kmh, max_speed_kmh,
                    rapid_accel, rapid_decel, rapid_swerve,
                    dri_eng_pct, reg_eng_pct, hv_ass_eng_pct, lv_ass_eng_pct, evaluation,
                    start_lat, start_lng, end_lat, end_lng,
                    start_address, end_address, notes
                ) VALUES (?, ?, ?, 'completed', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '来自 firefly 官方行程同步')
                """,
                (
                    ext_id, started_at, ended_at,
                    start_soc, end_soc, start_range, end_range,
                    round(dist, 2), round(dur, 1), round(energy_used, 2), round(consumption, 2),
                    round(avg_spd, 1), round(max_spd, 1),
                    r_acc, r_dec, r_swv,
                    dri_pct, reg_pct, hv_pct, lv_pct, evaluation,
                    s_lat, s_lng, e_lat, e_lng, s_addr, e_addr,
                ),
            )
            tid = cur.lastrowid
            if raw_track:
                self._insert_sampled_track(conn, tid, raw_track, start_soc, end_soc)
            else:
                conn.executemany(
                    """
                    INSERT INTO trip_points (trip_id, timestamp, latitude, longitude, speed_kmh, soc, power_kw)
                    VALUES (?, ?, ?, ?, ?, ?, 0)
                    """,
                    [
                        (tid, started_at, s_lat, s_lng, 0.0, start_soc),
                        (tid, ended_at, e_lat, e_lng, 0.0, end_soc if end_soc is not None else start_soc),
                    ],
                )
            self._dedup_local_trips(conn, started_at, ended_at, tid)
            return True

    @staticmethod
    def _dedup_local_trips(conn: Any, official_start: str, official_end: str, official_tid: int) -> int:
        """清理与官方已完成行程高度重叠的本地 state_machine 重复行程（external_trip_id IS NULL）。"""
        try:
            o_s = datetime.fromisoformat(official_start)
            o_e = datetime.fromisoformat(official_end)
        except ValueError:
            return 0
        # 仅查找起止时间落在官方行程前后 15 分钟窗口内的本地已完成行程
        win_start = datetime.fromtimestamp(o_s.timestamp() - 900).isoformat(timespec="seconds")
        win_end = datetime.fromtimestamp(o_e.timestamp() + 900).isoformat(timespec="seconds")
        candidates = conn.execute(
            """
            SELECT id, started_at, ended_at, notes
            FROM trips
            WHERE external_trip_id IS NULL
              AND status = 'completed'
              AND id != ?
              AND started_at >= ?
              AND started_at <= ?
            """,
            (official_tid, win_start, win_end),
        ).fetchall()
        removed = 0
        for c in candidates:
            try:
                c_s = datetime.fromisoformat(c["started_at"])
                c_e = datetime.fromisoformat(c["ended_at"]) if c["ended_at"] else c_s
            except ValueError:
                continue
            # 判定重叠：起点相差 <= 10 分钟，或时间区间有明显交集（>= 30%）
            start_close = abs((c_s - o_s).total_seconds()) <= 600
            overlap_sec = min(o_e.timestamp(), c_e.timestamp()) - max(o_s.timestamp(), c_s.timestamp())
            local_dur = max(60.0, (c_e - c_s).total_seconds())
            if start_close or (overlap_sec > 0 and overlap_sec / local_dur >= 0.3):
                conn.execute("DELETE FROM trip_points WHERE trip_id = ?", (c["id"],))
                conn.execute("DELETE FROM trips WHERE id = ?", (c["id"],))
                removed += 1
        return removed

    @staticmethod
    def _insert_sampled_track(
        conn: Any,
        trip_id: int,
        raw_track: list[dict[str, Any]],
        start_soc: float,
        end_soc: Optional[float],
    ) -> None:
        max_pts = 320
        n = len(raw_track)
        if n <= max_pts:
            sampled = raw_track
        else:
            step = (n - 1) / (max_pts - 1)
            indices = sorted({int(round(i * step)) for i in range(max_pts)})
            sampled = [raw_track[i] for i in indices]

        s_soc = start_soc
        e_soc = end_soc if end_soc is not None else start_soc
        m = max(1, len(sampled) - 1)
        rows = []
        for idx, pt in enumerate(sampled):
            ts = int(pt.get("timestamp") or 0)
            lat = pt.get("latitude")
            lng = pt.get("longitude")
            if not ts or lat is None or lng is None:
                continue
            ratio = idx / m
            interp_soc = round(s_soc + (e_soc - s_soc) * ratio, 1)
            spd = round(float(pt.get("speed") or 0.0), 1)
            rows.append((
                trip_id,
                datetime.fromtimestamp(ts).isoformat(timespec="seconds"),
                float(lat),
                float(lng),
                spd,
                interp_soc,
            ))
        if rows:
            conn.executemany(
                """
                INSERT INTO trip_points (trip_id, timestamp, latitude, longitude, speed_kmh, soc, power_kw)
                VALUES (?, ?, ?, ?, ?, ?, 0)
                """,
                rows,
            )

    def start_history_sync(self, max_months: int = 24) -> dict[str, Any]:
        if self.history_sync_state["running"]:
            return {"ok": True, "message": "历史同步正在进行中", "state": self.history_sync_state}
        self._history_task = asyncio.create_task(self.run_history_sync(max_months=max_months))
        return {"ok": True, "message": "已启动全量历史行程同步任务", "state": self.history_sync_state}

    async def run_history_sync(self, max_months: int = 24) -> dict[str, Any]:
        self.history_sync_state.update({
            "running": True,
            "months_scanned": 0,
            "total_found": 0,
            "synced_count": 0,
            "skipped_count": 0,
            "current_month": datetime.now().strftime("%Y-%m"),
            "error": None,
        })
        adapter = FireflyAppAdapter()
        try:
            month = datetime.now().strftime("%Y-%m")
            visited: set[str] = set()
            while month and month not in visited and self.history_sync_state["months_scanned"] < max_months:
                visited.add(month)
                self.history_sync_state["current_month"] = month
                mdata = await adapter.fetch_month_journeys(month)
                self.history_sync_state["months_scanned"] += 1
                if not mdata:
                    break
                items = mdata.get("detail") or []
                self.history_sync_state["total_found"] += len(items)

                for item in items:
                    jid = str(item.get("journey_id") or item.get("trip_id") or "").strip()
                    if not jid:
                        continue
                    # 跳过已拥有完整轨迹、能耗与真实地名的行程，避免重复请求
                    with get_db() as conn:
                        ex = conn.execute(
                            "SELECT id, energy_used_kwh, start_address, end_address FROM trips WHERE external_trip_id = ?",
                            (jid,),
                        ).fetchone()
                        if ex:
                            pc = conn.execute("SELECT COUNT(*) AS c FROM trip_points WHERE trip_id = ?", (ex["id"],)).fetchone()["c"]
                            has_addr = (
                                (ex["start_address"] or "") not in ("", "起点")
                                and (ex["end_address"] or "") not in ("", "终点")
                            )
                            if pc > 5 and (ex["energy_used_kwh"] or 0) > 0 and has_addr:
                                self.history_sync_state["skipped_count"] += 1
                                continue

                    detail = await adapter.fetch_journey_detail(jid)
                    updated = self._upsert_journey_record(detail or item)
                    if updated:
                        self.history_sync_state["synced_count"] += 1
                    else:
                        self.history_sync_state["skipped_count"] += 1
                    await asyncio.sleep(0.12)

                month = (mdata.get("last_month") or "").strip()

            self.history_sync_state["last_finished_at"] = datetime.now().isoformat(timespec="seconds")
        except Exception as e:
            logger.exception("History journey sync failed")
            self.history_sync_state["error"] = str(e)
        finally:
            self.history_sync_state["running"] = False
        return self.history_sync_state


collector = CollectorService()
