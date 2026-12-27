"""
SQLite persistence layer for devices, schedules, countdown timers, and temperature telemetry.
"""
from __future__ import annotations

import json
import math
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from app.models import (
    ACMode,
    ACState,
    ConnectionType,
    DeviceCreate,
    DeviceRecord,
    DeviceUpdate,
    FanSpeed,
    ScheduleCreate,
    ScheduleRecord,
    ScheduleUpdate,
    SwingMode,
    TelemetryPoint,
    TimerCreate,
    TimerRecord,
)
from app.protocol.midea_uart import (
    CMD_QUERY,
    build_c0_response_frame,
    build_query_frame,
    format_hex,
)


class Storage:
    """Thread-safe SQLite database repository."""

    def __init__(self, db_path: str | Path = "data/comfee_ac.db", seed_demo: bool = True) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()
        if seed_demo:
            self._seed_demo_if_empty()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS devices (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    room TEXT NOT NULL,
                    connection_type TEXT NOT NULL,
                    ip TEXT,
                    port INTEGER NOT NULL DEFAULT 6444,
                    device_id TEXT,
                    protocol_version INTEGER NOT NULL DEFAULT 3,
                    token TEXT,
                    key TEXT,
                    serial_port TEXT,
                    baudrate INTEGER NOT NULL DEFAULT 9600,
                    state_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS schedules (
                    id TEXT PRIMARY KEY,
                    device_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    time_hm TEXT NOT NULL,
                    days_json TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    action_power INTEGER NOT NULL DEFAULT 1,
                    action_mode TEXT,
                    action_target_temp REAL,
                    action_fan_speed TEXT,
                    action_swing_mode TEXT,
                    action_eco INTEGER,
                    action_sleep INTEGER,
                    last_triggered_date TEXT,
                    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS timers (
                    id TEXT PRIMARY KEY,
                    device_id TEXT NOT NULL,
                    action_power INTEGER NOT NULL,
                    action_mode TEXT,
                    action_target_temp REAL,
                    trigger_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS telemetry (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    indoor_temp REAL,
                    outdoor_temp REAL,
                    target_temp REAL,
                    power INTEGER NOT NULL DEFAULT 0,
                    mode TEXT NOT NULL DEFAULT 'cool',
                    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_telemetry_dev_ts
                ON telemetry (device_id, timestamp);
                """
            )

    def _seed_demo_if_empty(self) -> None:
        if self.list_devices():
            return

        now = datetime.now(timezone.utc)
        query_hex = format_hex(build_query_frame())

        living_state = ACState(
            power=True,
            mode=ACMode.COOL,
            target_temperature=25.0,
            fan_speed=FanSpeed.AUTO,
            swing_mode=SwingMode.VERTICAL,
            eco=False,
            turbo=False,
            sleep=False,
            display_on=True,
            beep=True,
            indoor_temperature=26.2,
            outdoor_temperature=33.8,
            online=True,
            last_updated=now.isoformat(),
            last_tx_hex=query_hex,
        )
        living_state.last_rx_hex = format_hex(build_c0_response_frame(living_state, CMD_QUERY))

        bedroom_state = ACState(
            power=False,
            mode=ACMode.COOL,
            target_temperature=26.5,
            fan_speed=FanSpeed.SILENT,
            swing_mode=SwingMode.OFF,
            eco=True,
            turbo=False,
            sleep=True,
            display_on=True,
            beep=False,
            indoor_temperature=29.4,
            outdoor_temperature=33.8,
            online=True,
            last_updated=now.isoformat(),
            last_tx_hex=query_hex,
        )
        bedroom_state.last_rx_hex = format_hex(build_c0_response_frame(bedroom_state, CMD_QUERY))

        dev1 = self.create_device(
            DeviceCreate(
                name="Comfee Inverter 1.5HP (Demo)",
                room="Phòng khách",
                connection_type=ConnectionType.MOCK,
                initial_indoor_temp=26.2,
                initial_outdoor_temp=33.8,
            ),
            initial_state=living_state,
        )
        dev2 = self.create_device(
            DeviceCreate(
                name="Comfee Inverter 1HP (Demo)",
                room="Phòng ngủ chính",
                connection_type=ConnectionType.MOCK,
                initial_indoor_temp=29.4,
                initial_outdoor_temp=33.8,
            ),
            initial_state=bedroom_state,
        )

        # Seed 24h realistic temperature history (every 30 minutes = 48 points)
        with self._lock, self._connect() as conn:
            for idx in range(48, 0, -1):
                ts = now - timedelta(minutes=idx * 30)
                hour_float = (ts.hour + ts.minute / 60.0)
                # Typical tropical diurnal outdoor curve (27°C night -> 35.5°C afternoon)
                outdoor = round(31.2 + 4.0 * math.sin((hour_float - 8.5) / 24.0 * 2 * math.pi), 1)
                # Living room runs cool during afternoon/evening
                dev1_on = 11 <= ts.hour <= 22
                indoor1 = round(25.3 + 0.7 * math.cos(idx * 0.4) if dev1_on else outdoor - 2.6, 1)
                conn.execute(
                    """
                    INSERT INTO telemetry (device_id, timestamp, indoor_temp, outdoor_temp, target_temp, power, mode)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (dev1.id, ts.isoformat(), indoor1, outdoor, 25.0, int(dev1_on), "cool"),
                )
                # Bedroom runs at night (22:00 - 06:00)
                dev2_on = ts.hour >= 22 or ts.hour <= 6
                indoor2 = round(26.4 + 0.4 * math.sin(idx * 0.3) if dev2_on else outdoor - 2.8, 1)
                conn.execute(
                    """
                    INSERT INTO telemetry (device_id, timestamp, indoor_temp, outdoor_temp, target_temp, power, mode)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (dev2.id, ts.isoformat(), indoor2, outdoor, 26.5, int(dev2_on), "cool"),
                )

        # Seed 2 helpful sample schedules
        self.create_schedule(
            ScheduleCreate(
                device_id=dev2.id,
                name="Bật ngủ êm buổi tối",
                time_hm="22:00",
                days_of_week=[0, 1, 2, 3, 4, 5, 6],
                enabled=True,
                action_power=True,
                action_mode=ACMode.COOL,
                action_target_temp=26.5,
                action_fan_speed=FanSpeed.SILENT,
                action_sleep=True,
            )
        )
        self.create_schedule(
            ScheduleCreate(
                device_id=dev2.id,
                name="Tự tắt buổi sáng",
                time_hm="06:30",
                days_of_week=[0, 1, 2, 3, 4],
                enabled=True,
                action_power=False,
            )
        )

    # ---------------- Devices ----------------

    def _row_to_device(self, row: sqlite3.Row) -> DeviceRecord:
        state = ACState.model_validate_json(row["state_json"])
        return DeviceRecord(
            id=row["id"],
            name=row["name"],
            room=row["room"],
            connection_type=ConnectionType(row["connection_type"]),
            ip=row["ip"],
            port=row["port"],
            device_id=row["device_id"],
            protocol_version=row["protocol_version"],
            token=row["token"],
            key=row["key"],
            serial_port=row["serial_port"],
            baudrate=row["baudrate"],
            created_at=row["created_at"],
            state=state,
        )

    def list_devices(self) -> list[DeviceRecord]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM devices ORDER BY created_at ASC").fetchall()
            return [self._row_to_device(r) for r in rows]

    def get_device(self, device_id: str) -> Optional[DeviceRecord]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()
            return self._row_to_device(row) if row else None

    def create_device(
        self,
        payload: DeviceCreate,
        initial_state: Optional[ACState] = None,
    ) -> DeviceRecord:
        new_id = str(uuid.uuid4())[:8]
        now_iso = datetime.now(timezone.utc).isoformat()
        state = initial_state or ACState(
            indoor_temperature=payload.initial_indoor_temp if payload.connection_type == ConnectionType.MOCK else None,
            outdoor_temperature=payload.initial_outdoor_temp if payload.connection_type == ConnectionType.MOCK else None,
            online=payload.connection_type == ConnectionType.MOCK,
            last_updated=now_iso,
        )
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO devices (
                    id, name, room, connection_type, ip, port, device_id,
                    protocol_version, token, key, serial_port, baudrate,
                    state_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id,
                    payload.name,
                    payload.room,
                    payload.connection_type.value,
                    payload.ip,
                    payload.port,
                    payload.device_id,
                    payload.protocol_version,
                    payload.token,
                    payload.key,
                    payload.serial_port,
                    payload.baudrate,
                    state.model_dump_json(),
                    now_iso,
                ),
            )
        return self.get_device(new_id)  # type: ignore[return-value]

    def update_device(self, device_id: str, payload: DeviceUpdate) -> Optional[DeviceRecord]:
        existing = self.get_device(device_id)
        if not existing:
            return None
        updates = payload.model_dump(exclude_none=True)
        if "connection_type" in updates and isinstance(updates["connection_type"], ConnectionType):
            updates["connection_type"] = updates["connection_type"].value
        if not updates:
            return existing
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        values = list(updates.values()) + [device_id]
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE devices SET {set_clause} WHERE id = ?", values)
        return self.get_device(device_id)

    def save_device_state(self, device_id: str, state: ACState) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE devices SET state_json = ? WHERE id = ?",
                (state.model_dump_json(), device_id),
            )

    def delete_device(self, device_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM devices WHERE id = ?", (device_id,))
            return cur.rowcount > 0

    # ---------------- Schedules ----------------

    def _row_to_schedule(self, row: sqlite3.Row) -> ScheduleRecord:
        return ScheduleRecord(
            id=row["id"],
            device_id=row["device_id"],
            name=row["name"],
            time_hm=row["time_hm"],
            days_of_week=json.loads(row["days_json"]),
            enabled=bool(row["enabled"]),
            action_power=bool(row["action_power"]),
            action_mode=ACMode(row["action_mode"]) if row["action_mode"] else None,
            action_target_temp=row["action_target_temp"],
            action_fan_speed=FanSpeed(row["action_fan_speed"]) if row["action_fan_speed"] else None,
            action_swing_mode=SwingMode(row["action_swing_mode"]) if row["action_swing_mode"] else None,
            action_eco=bool(row["action_eco"]) if row["action_eco"] is not None else None,
            action_sleep=bool(row["action_sleep"]) if row["action_sleep"] is not None else None,
            last_triggered_date=row["last_triggered_date"],
        )

    def list_schedules(self, device_id: Optional[str] = None) -> list[ScheduleRecord]:
        with self._lock, self._connect() as conn:
            if device_id:
                rows = conn.execute(
                    "SELECT * FROM schedules WHERE device_id = ? ORDER BY time_hm ASC",
                    (device_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM schedules ORDER BY time_hm ASC").fetchall()
            return [self._row_to_schedule(r) for r in rows]

    def create_schedule(self, payload: ScheduleCreate) -> ScheduleRecord:
        new_id = str(uuid.uuid4())[:8]
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO schedules (
                    id, device_id, name, time_hm, days_json, enabled,
                    action_power, action_mode, action_target_temp,
                    action_fan_speed, action_swing_mode, action_eco, action_sleep
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id,
                    payload.device_id,
                    payload.name,
                    payload.time_hm,
                    json.dumps(sorted(set(payload.days_of_week))),
                    int(payload.enabled),
                    int(payload.action_power),
                    payload.action_mode.value if payload.action_mode else None,
                    payload.action_target_temp,
                    payload.action_fan_speed.value if payload.action_fan_speed else None,
                    payload.action_swing_mode.value if payload.action_swing_mode else None,
                    int(payload.action_eco) if payload.action_eco is not None else None,
                    int(payload.action_sleep) if payload.action_sleep is not None else None,
                ),
            )
            row = conn.execute("SELECT * FROM schedules WHERE id = ?", (new_id,)).fetchone()
            return self._row_to_schedule(row)

    def update_schedule(self, schedule_id: str, payload: ScheduleUpdate) -> Optional[ScheduleRecord]:
        updates: dict[str, object] = {}
        data = payload.model_dump(exclude_none=True)
        for k, v in data.items():
            if k == "days_of_week":
                updates["days_json"] = json.dumps(sorted(set(v)))
            elif k in ("enabled", "action_power", "action_eco", "action_sleep"):
                updates[k] = int(v)
            elif hasattr(v, "value"):
                updates[k] = v.value
            else:
                updates[k] = v
        with self._lock, self._connect() as conn:
            if updates:
                set_clause = ", ".join(f"{k} = ?" for k in updates)
                conn.execute(
                    f"UPDATE schedules SET {set_clause} WHERE id = ?",
                    list(updates.values()) + [schedule_id],
                )
            row = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
            return self._row_to_schedule(row) if row else None

    def mark_schedule_triggered(self, schedule_id: str, date_str: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE schedules SET last_triggered_date = ? WHERE id = ?",
                (date_str, schedule_id),
            )

    def delete_schedule(self, schedule_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
            return cur.rowcount > 0

    # ---------------- Countdown Timers ----------------

    def _row_to_timer(self, row: sqlite3.Row) -> TimerRecord:
        trigger_dt = datetime.fromisoformat(row["trigger_at"])
        remaining = max(0, int((trigger_dt - datetime.now(timezone.utc)).total_seconds()))
        return TimerRecord(
            id=row["id"],
            device_id=row["device_id"],
            action_power=bool(row["action_power"]),
            action_mode=ACMode(row["action_mode"]) if row["action_mode"] else None,
            action_target_temp=row["action_target_temp"],
            trigger_at=row["trigger_at"],
            remaining_seconds=remaining if row["status"] == "active" else 0,
            status=row["status"],
        )

    def list_timers(self, device_id: Optional[str] = None, active_only: bool = True) -> list[TimerRecord]:
        with self._lock, self._connect() as conn:
            clauses = []
            params: list[object] = []
            if device_id:
                clauses.append("device_id = ?")
                params.append(device_id)
            if active_only:
                clauses.append("status = 'active'")
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = conn.execute(
                f"SELECT * FROM timers {where} ORDER BY trigger_at ASC",
                params,
            ).fetchall()
            return [self._row_to_timer(r) for r in rows]

    def create_timer(self, payload: TimerCreate) -> TimerRecord:
        new_id = str(uuid.uuid4())[:8]
        trigger_at = (
            datetime.now(timezone.utc) + timedelta(minutes=payload.duration_minutes)
        ).isoformat()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO timers (id, device_id, action_power, action_mode, action_target_temp, trigger_at, status)
                VALUES (?, ?, ?, ?, ?, ?, 'active')
                """,
                (
                    new_id,
                    payload.device_id,
                    int(payload.action_power),
                    payload.action_mode.value if payload.action_mode else None,
                    payload.action_target_temp,
                    trigger_at,
                ),
            )
            row = conn.execute("SELECT * FROM timers WHERE id = ?", (new_id,)).fetchone()
            return self._row_to_timer(row)

    def set_timer_status(self, timer_id: str, status: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("UPDATE timers SET status = ? WHERE id = ?", (status, timer_id))
            return cur.rowcount > 0

    # ---------------- Telemetry ----------------

    def record_telemetry(self, device_id: str, state: ACState) -> None:
        ts = datetime.now(timezone.utc).isoformat()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO telemetry (device_id, timestamp, indoor_temp, outdoor_temp, target_temp, power, mode)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    device_id,
                    ts,
                    state.indoor_temperature,
                    state.outdoor_temperature,
                    state.target_temperature,
                    int(state.power),
                    state.mode.value,
                ),
            )
            # Prune telemetry older than 14 days to keep DB compact
            cutoff = (datetime.now(timezone.utc) - timedelta(days=14)).isoformat()
            conn.execute("DELETE FROM telemetry WHERE timestamp < ?", (cutoff,))

    def get_telemetry(self, device_id: str, hours: int = 24) -> list[TelemetryPoint]:
        since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT timestamp, indoor_temp, outdoor_temp, target_temp, power, mode
                FROM telemetry
                WHERE device_id = ? AND timestamp >= ?
                ORDER BY timestamp ASC
                """,
                (device_id, since),
            ).fetchall()
            return [
                TelemetryPoint(
                    timestamp=r["timestamp"],
                    indoor_temp=r["indoor_temp"],
                    outdoor_temp=r["outdoor_temp"],
                    target_temp=r["target_temp"],
                    power=bool(r["power"]),
                    mode=r["mode"],
                )
                for r in rows
            ]
