import json
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Optional

from backend.config import (
    DB_PATH,
    DEFAULT_ADAPTER,
    DEFAULT_BATTERY_CAPACITY_KWH,
    DEFAULT_BATTERY_PACK,
    DEFAULT_CLTC_RANGE_KM,
    DEFAULT_VEHICLE_NAME,
)

_db_lock = threading.RLock()


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


@contextmanager
def get_db():
    with _db_lock:
        conn = _connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


DEFAULT_FIREFLY_CONFIG = {
    "status_url": "",
    "journey_url": "",
    "authorization": "",
    "user_agent": "app_uni/2.11.1 (com.nio.fy; build:254; iOS 27.3.0) Alamofire/5.9.1",
    "timeout_sec": 12,
}

DEFAULT_HTTP_CONFIG = {
    "url": "",
    "method": "GET",
    "headers": {"Authorization": "Bearer YOUR_TOKEN"},
    "timeout_sec": 10,
    "coord_type": "gcj02",
    "field_map": {
        "soc": "data.soc_status.soc",
        "est_range_km": "data.soc_status.remaining_range",
        "actual_range_km": "data.soc_status.remaining_actual_range",
        "odometer_km": "data.exterior_status.mileage",
        "latitude": "data.position_status.latitude",
        "longitude": "data.position_status.longitude",
        "power_kw": "data.soc_status.charging_power",
        "inside_temp_c": "data.hvac_status.temperature",
        "outside_temp_c": "data.hvac_status.outside_temperature",
    },
}

DEFAULT_NOTIFY_CONFIG = {
    "enabled": False,
    "bark_url": "",
    "wecom_webhook": "",
    "serverchan_key": "",
    "custom_webhook_url": "",
    "notify_charge_complete": True,
    "notify_swap_complete": True,
    "notify_low_soc": True,
    "low_soc_threshold": 20,
    "notify_vampire_drain": True,
    "vampire_drain_threshold_pct": 3.0,
    "notify_trip_summary": False,
    "notify_token_expired": True,
}


def init_db() -> None:
    with get_db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS geofences (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                radius_m REAL NOT NULL DEFAULT 250,
                price_per_kwh REAL NOT NULL DEFAULT 0.65,
                category TEXT NOT NULL DEFAULT 'other'
            );

            CREATE TABLE IF NOT EXISTS vehicle_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                sample_time_ms INTEGER,
                state TEXT NOT NULL,
                connected INTEGER NOT NULL DEFAULT 1,
                soc REAL NOT NULL,
                est_range_km REAL NOT NULL,
                actual_range_km REAL,
                odometer_km REAL NOT NULL,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                speed_kmh REAL NOT NULL DEFAULT 0,
                power_kw REAL NOT NULL DEFAULT 0,
                inside_temp_c REAL,
                outside_temp_c REAL,
                battery_temp_c REAL,
                is_charging INTEGER NOT NULL DEFAULT 0,
                is_plugged_in INTEGER NOT NULL DEFAULT 0,
                locked INTEGER NOT NULL DEFAULT 1,
                doors_open INTEGER NOT NULL DEFAULT 0,
                windows_open INTEGER NOT NULL DEFAULT 0,
                trunk_open INTEGER NOT NULL DEFAULT 0,
                ac_on INTEGER NOT NULL DEFAULT 0,
                defender_mode INTEGER NOT NULL DEFAULT 0,
                pet_mode INTEGER NOT NULL DEFAULT 0,
                camping_mode INTEGER NOT NULL DEFAULT 0,
                fota_version TEXT,
                tire_fl REAL,
                tire_fr REAL,
                tire_rl REAL,
                tire_rr REAL,
                tire_temp_fl REAL,
                tire_temp_fr REAL,
                tire_temp_rl REAL,
                tire_temp_rr REAL,
                address TEXT,
                raw_source TEXT DEFAULT 'firefly_app'
            );
            CREATE INDEX IF NOT EXISTS idx_snapshots_ts ON vehicle_snapshots(timestamp DESC);

            CREATE TABLE IF NOT EXISTS trips (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                external_trip_id TEXT UNIQUE,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                start_soc REAL NOT NULL DEFAULT 0,
                end_soc REAL,
                start_range_km REAL NOT NULL DEFAULT 0,
                end_range_km REAL,
                start_odometer_km REAL NOT NULL DEFAULT 0,
                end_odometer_km REAL,
                distance_km REAL NOT NULL DEFAULT 0,
                duration_min REAL NOT NULL DEFAULT 0,
                energy_used_kwh REAL NOT NULL DEFAULT 0,
                consumption_kwh_per_100km REAL NOT NULL DEFAULT 0,
                avg_speed_kmh REAL NOT NULL DEFAULT 0,
                max_speed_kmh REAL NOT NULL DEFAULT 0,
                rapid_accel INTEGER NOT NULL DEFAULT 0,
                rapid_decel INTEGER NOT NULL DEFAULT 0,
                rapid_swerve INTEGER NOT NULL DEFAULT 0,
                dri_eng_pct REAL,
                reg_eng_pct REAL,
                hv_ass_eng_pct REAL,
                lv_ass_eng_pct REAL,
                evaluation TEXT DEFAULT '',
                avg_outside_temp_c REAL,
                start_lat REAL NOT NULL,
                start_lng REAL NOT NULL,
                end_lat REAL,
                end_lng REAL,
                start_address TEXT,
                end_address TEXT,
                notes TEXT DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_trips_started ON trips(started_at DESC);

            CREATE TABLE IF NOT EXISTS trip_points (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trip_id INTEGER NOT NULL,
                timestamp TEXT NOT NULL,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                speed_kmh REAL NOT NULL DEFAULT 0,
                soc REAL NOT NULL,
                power_kw REAL NOT NULL DEFAULT 0,
                outside_temp_c REAL,
                FOREIGN KEY (trip_id) REFERENCES trips(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_trip_points_trip ON trip_points(trip_id, timestamp);

            CREATE TABLE IF NOT EXISTS charge_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                external_order_id TEXT UNIQUE,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                charge_type TEXT NOT NULL DEFAULT 'ac_slow',
                start_soc REAL NOT NULL DEFAULT 0,
                end_soc REAL,
                start_range_km REAL NOT NULL DEFAULT 0,
                end_range_km REAL,
                energy_added_kwh REAL NOT NULL DEFAULT 0,
                max_power_kw REAL NOT NULL DEFAULT 0,
                avg_power_kw REAL NOT NULL DEFAULT 0,
                duration_min REAL NOT NULL DEFAULT 0,
                cost_cny REAL NOT NULL DEFAULT 0,
                electricity_price REAL,
                service_price REAL,
                price_per_kwh REAL NOT NULL DEFAULT 0.65,
                operator_name TEXT DEFAULT '',
                spot_name TEXT DEFAULT '',
                charge_model TEXT DEFAULT '',
                latitude REAL NOT NULL DEFAULT 0,
                longitude REAL NOT NULL DEFAULT 0,
                location_name TEXT DEFAULT '未知充电点',
                outside_temp_c REAL,
                notes TEXT DEFAULT '',
                data_source TEXT DEFAULT 'estimated'
            );
            CREATE INDEX IF NOT EXISTS idx_charges_started ON charge_sessions(started_at DESC);

            CREATE TABLE IF NOT EXISTS charge_points (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL,
                timestamp TEXT NOT NULL,
                soc REAL NOT NULL,
                power_kw REAL NOT NULL DEFAULT 0,
                voltage_v REAL,
                current_a REAL,
                est_range_km REAL NOT NULL,
                FOREIGN KEY (session_id) REFERENCES charge_sessions(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_charge_points_session ON charge_points(session_id, timestamp);

            CREATE TABLE IF NOT EXISTS parked_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                start_soc REAL NOT NULL,
                end_soc REAL,
                soc_drop REAL NOT NULL DEFAULT 0,
                energy_drop_kwh REAL NOT NULL DEFAULT 0,
                duration_hours REAL NOT NULL DEFAULT 0,
                drain_pct_per_day REAL NOT NULL DEFAULT 0,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                location_name TEXT DEFAULT '停放点',
                avg_outside_temp_c REAL
            );
            CREATE INDEX IF NOT EXISTS idx_parked_started ON parked_sessions(started_at DESC);

            CREATE TABLE IF NOT EXISTS notification_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                event_type TEXT NOT NULL,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                channels TEXT NOT NULL,
                success INTEGER NOT NULL DEFAULT 1,
                error TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS geocode_cache (
                grid_key TEXT PRIMARY KEY,
                lat REAL NOT NULL,
                lng REAL NOT NULL,
                address TEXT NOT NULL,
                provider TEXT NOT NULL DEFAULT '',
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            """
        )

        # 兼容已有数据库：按需补加 trips 能耗拆解字段
        existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(trips)").fetchall()}
        for col, col_def in [
            ("dri_eng_pct", "REAL"),
            ("reg_eng_pct", "REAL"),
            ("hv_ass_eng_pct", "REAL"),
            ("lv_ass_eng_pct", "REAL"),
            ("evaluation", "TEXT DEFAULT ''"),
        ]:
            if col not in existing_cols:
                conn.execute(f"ALTER TABLE trips ADD COLUMN {col} {col_def}")

        # 兼容已有数据库：按需补加 charge_sessions 官方订单字段
        existing_charge_cols = {r["name"] for r in conn.execute("PRAGMA table_info(charge_sessions)").fetchall()}
        for col, col_def in [
            ("external_order_id", "TEXT"),
            ("electricity_price", "REAL"),
            ("service_price", "REAL"),
            ("operator_name", "TEXT DEFAULT ''"),
            ("spot_name", "TEXT DEFAULT ''"),
            ("charge_model", "TEXT DEFAULT ''"),
            # 数据来源标记：official=官方订单实测，vehicle=车端遥测实测，estimated=由SOC推算估算
            ("data_source", "TEXT DEFAULT 'estimated'"),
        ]:
            if col not in existing_charge_cols:
                conn.execute(f"ALTER TABLE charge_sessions ADD COLUMN {col} {col_def}")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_charges_external_order ON charge_sessions(external_order_id) WHERE external_order_id IS NOT NULL"
        )

        # 修复历史因 charging_power 单位为瓦特 (W) 未除以 1000 导致的异常功率值（如 59500 kW -> 59.5 kW）
        conn.execute(
            "UPDATE vehicle_snapshots SET power_kw = ROUND(power_kw / 1000.0, 2) WHERE ABS(power_kw) > 500"
        )
        conn.execute(
            "UPDATE charge_points SET power_kw = ROUND(power_kw / 1000.0, 2) WHERE ABS(power_kw) > 500"
        )
        conn.execute(
            "UPDATE charge_sessions SET max_power_kw = ROUND(max_power_kw / 1000.0, 2) WHERE max_power_kw > 500"
        )
        conn.execute(
            "UPDATE charge_sessions SET avg_power_kw = ROUND(avg_power_kw / 1000.0, 2) WHERE avg_power_kw > 500"
        )

        defaults = {
            "active_adapter": DEFAULT_ADAPTER,
            "poll_interval_active_sec": 12,
            "poll_interval_idle_sec": 180,
            "vehicle_name": DEFAULT_VEHICLE_NAME,
            "battery_pack": DEFAULT_BATTERY_PACK,
            "battery_capacity_kwh": DEFAULT_BATTERY_CAPACITY_KWH,
            "battery_chemistry": "LFP",
            "cltc_range_km": DEFAULT_CLTC_RANGE_KM,
            "firefly_config": DEFAULT_FIREFLY_CONFIG,
            "http_config": DEFAULT_HTTP_CONFIG,
            "webhook_token": "firefly-secret-token-change-me",
            "notify_config": DEFAULT_NOTIFY_CONFIG,
        }
        for key, val in defaults.items():
            row = conn.execute("SELECT 1 FROM settings WHERE key = ?", (key,)).fetchone()
            if not row:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?)",
                    (key, json.dumps(val, ensure_ascii=False)),
                )

        fence_count = conn.execute("SELECT COUNT(*) AS c FROM geofences").fetchone()["c"]
        if fence_count == 0:
            conn.executemany(
                """
                INSERT INTO geofences (name, latitude, longitude, radius_m, price_per_kwh, category)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    ("家 · 家充桩（示例）", 31.2304, 121.4737, 300, 0.31, "home"),
                    ("蔚来换电站（示例）", 31.2397, 121.4998, 250, 1.35, "swap_station"),
                ],
            )


def get_setting(key: str, default: Any = None) -> Any:
    with get_db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return row["value"]


def set_setting(key: str, value: Any) -> None:
    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO settings (key, value, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP
            """,
            (key, json.dumps(value, ensure_ascii=False)),
        )


def get_all_settings() -> dict[str, Any]:
    with get_db() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        result: dict[str, Any] = {}
        for row in rows:
            try:
                result[row["key"]] = json.loads(row["value"])
            except Exception:
                result[row["key"]] = row["value"]
        return result


def get_latest_snapshot() -> Optional[dict[str, Any]]:
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM vehicle_snapshots ORDER BY timestamp DESC, id DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None
