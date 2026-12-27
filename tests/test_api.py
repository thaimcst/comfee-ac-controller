"""Integration tests for Comfee AC Controller FastAPI endpoints and automation engine."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_comfee.db"
    app = create_app(db_path=db_file, seed_demo=True, enable_background=False)
    with TestClient(app) as tc:
        yield tc


def test_health_and_seeded_demo_devices(client: TestClient):
    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["devices_count"] == 2
    assert body["query_frame_hex"].startswith("AA 21 AC 8D")

    devs = client.get("/api/devices").json()
    assert len(devs) == 2
    assert devs[0]["connection_type"] == "mock"
    assert devs[0]["state"]["last_rx_hex"].startswith("AA")


def test_device_control_updates_state_and_records_telemetry(client: TestClient):
    dev_id = client.get("/api/devices").json()[0]["id"]
    before_pts = len(client.get(f"/api/devices/{dev_id}/telemetry?hours=24").json())

    res = client.post(
        f"/api/devices/{dev_id}/control",
        json={
            "power": True,
            "mode": "cool",
            "target_temperature": 23.5,
            "fan_speed": "high",
            "swing_mode": "both",
            "turbo": True,
        },
    )
    assert res.status_code == 200
    st = res.json()["state"]
    assert st["power"] is True
    assert st["mode"] == "cool"
    assert st["target_temperature"] == 23.5
    assert st["fan_speed"] == "high"
    assert st["swing_mode"] == "both"
    assert st["turbo"] is True
    assert st["eco"] is False
    assert st["last_tx_hex"].startswith("AA")
    assert st["last_rx_hex"].startswith("AA")

    after_pts = len(client.get(f"/api/devices/{dev_id}/telemetry?hours=24").json())
    assert after_pts == before_pts + 1


def test_create_edit_delete_uart_and_lan_devices(client: TestClient):
    uart_res = client.post(
        "/api/devices",
        json={
            "name": "Comfee UART Test",
            "room": "Phòng làm việc",
            "connection_type": "uart",
            "serial_port": "/dev/ttyUSB0",
            "baudrate": 9600,
        },
    )
    assert uart_res.status_code == 201
    uart_dev = uart_res.json()
    assert uart_dev["connection_type"] == "uart"
    assert uart_dev["serial_port"] == "/dev/ttyUSB0"

    patch_res = client.patch(
        f"/api/devices/{uart_dev['id']}",
        json={"name": "Comfee LAN Upgraded", "connection_type": "lan", "ip": "192.168.1.99", "device_id": "123456"},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["connection_type"] == "lan"
    assert patch_res.json()["ip"] == "192.168.1.99"

    del_res = client.delete(f"/api/devices/{uart_dev['id']}")
    assert del_res.status_code == 200
    assert client.get(f"/api/devices/{uart_dev['id']}").status_code == 404


def test_schedules_and_countdown_timers_lifecycle(client: TestClient):
    dev_id = client.get("/api/devices").json()[0]["id"]

    # Create schedule
    sc = client.post(
        "/api/schedules",
        json={
            "device_id": dev_id,
            "name": "Mát buổi trưa",
            "time_hm": "12:30",
            "days_of_week": [0, 1, 2, 3, 4],
            "action_power": True,
            "action_mode": "cool",
            "action_target_temp": 25.0,
        },
    )
    assert sc.status_code == 201
    sched_id = sc.json()["id"]

    # Toggle schedule
    upd = client.patch(f"/api/schedules/{sched_id}", json={"enabled": False})
    assert upd.status_code == 200
    assert upd.json()["enabled"] is False

    # Create countdown timer
    tm = client.post(
        "/api/timers",
        json={"device_id": dev_id, "action_power": False, "duration_minutes": 30},
    )
    assert tm.status_code == 201
    timer_id = tm.json()["id"]
    assert tm.json()["remaining_seconds"] > 1700

    # Cancel timer & delete schedule
    assert client.delete(f"/api/timers/{timer_id}").status_code == 200
    assert client.delete(f"/api/schedules/{sched_id}").status_code == 200


def test_due_timer_executes_power_off(tmp_path: Path):
    db_file = tmp_path / "timer_exec.db"
    app = create_app(db_path=db_file, seed_demo=True, enable_background=False)
    storage = app.state.storage
    manager = app.state.manager

    dev = storage.list_devices()[0]
    assert dev.state.power is True

    # Insert an already-due timer directly to verify engine execution
    past_iso = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
    with storage._lock, storage._connect() as conn:
        conn.execute(
            "INSERT INTO timers (id, device_id, action_power, trigger_at, status) VALUES (?, ?, 0, ?, 'active')",
            ("due01", dev.id, past_iso),
        )

    executed = asyncio.run(manager.process_due_automations())
    assert executed == 1

    updated = storage.get_device(dev.id)
    assert updated is not None
    assert updated.state.power is False
    assert storage.list_timers(device_id=dev.id, active_only=True) == []


def test_protocol_inspect_endpoint(client: TestClient):
    sample = client.get("/api/protocol/sample-frames").json()["query_status_hex"]
    res = client.post("/api/protocol/inspect", json={"hex_string": sample})
    assert res.status_code == 200
    data = res.json()
    assert data["valid"] is True
    assert data["crc8_valid"] is True
    assert data["checksum_valid"] is True
