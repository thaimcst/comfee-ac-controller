"""
FastAPI backend for the Comfee (Midea) Local AC Controller Web App.
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.manager import ACManager
from app.models import (
    ControlCommand,
    DeviceCreate,
    DeviceRecord,
    DeviceUpdate,
    DiscoverLanRequest,
    DiscoveredLanDevice,
    FrameInspectRequest,
    FrameInspectResponse,
    ScheduleCreate,
    ScheduleRecord,
    ScheduleUpdate,
    SerialPortInfo,
    TelemetryPoint,
    TimerCreate,
    TimerRecord,
)
from app.protocol.lan_driver import discover_lan_devices
from app.protocol.midea_uart import (
    build_control_frame,
    build_query_frame,
    format_hex,
    inspect_frame,
    parse_hex_string,
)
from app.protocol.uart_driver import list_serial_ports
from app.storage import Storage

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"


def create_app(
    db_path: Optional[str | Path] = None,
    seed_demo: bool = True,
    enable_background: bool = True,
) -> FastAPI:
    resolved_db = db_path or os.environ.get("COMFEE_DB_PATH", str(BASE_DIR / "data" / "comfee_ac.db"))
    storage = Storage(db_path=resolved_db, seed_demo=seed_demo)
    manager = ACManager(storage=storage, poll_interval_s=30.0)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if enable_background:
            await manager.start()
        try:
            yield
        finally:
            await manager.stop()

    app = FastAPI(
        title="Comfee AC Controller",
        description="Phần mềm điều khiển máy lạnh Comfee (Midea) qua Wi-Fi/LAN và UART",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.storage = storage
    app.state.manager = manager

    # ---------------- System & Discovery ----------------

    @app.get("/api/health")
    async def health():
        return {
            "status": "ok",
            "devices_count": len(storage.list_devices()),
            "query_frame_hex": format_hex(build_query_frame()),
        }

    @app.post("/api/discover/lan", response_model=list[DiscoveredLanDevice])
    async def api_discover_lan(req: DiscoverLanRequest):
        try:
            return await discover_lan_devices(
                target=req.target,
                timeout=req.timeout,
                account=req.account,
                password=req.password,
                region=req.region,
            )
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Lỗi dò tìm Wi-Fi/LAN: {exc}") from exc

    @app.get("/api/serial-ports", response_model=list[SerialPortInfo])
    async def api_serial_ports():
        return list_serial_ports()

    # ---------------- Devices ----------------

    @app.get("/api/devices", response_model=list[DeviceRecord])
    async def api_list_devices():
        return storage.list_devices()

    @app.post("/api/devices", response_model=DeviceRecord, status_code=201)
    async def api_create_device(payload: DeviceCreate):
        return await manager.create_device(payload)

    @app.get("/api/devices/{device_id}", response_model=DeviceRecord)
    async def api_get_device(device_id: str):
        dev = storage.get_device(device_id)
        if not dev:
            raise HTTPException(status_code=404, detail="Không tìm thấy máy lạnh")
        return dev

    @app.patch("/api/devices/{device_id}", response_model=DeviceRecord)
    async def api_update_device(device_id: str, payload: DeviceUpdate):
        updated = await manager.update_device(device_id, payload)
        if not updated:
            raise HTTPException(status_code=404, detail="Không tìm thấy máy lạnh")
        return updated

    @app.delete("/api/devices/{device_id}")
    async def api_delete_device(device_id: str):
        ok = await manager.delete_device(device_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Không tìm thấy máy lạnh")
        return {"deleted": True, "id": device_id}

    @app.post("/api/devices/{device_id}/refresh", response_model=DeviceRecord)
    async def api_refresh_device(device_id: str):
        try:
            return await manager.refresh_device(device_id, record_telemetry=True)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/devices/{device_id}/control", response_model=DeviceRecord)
    async def api_control_device(device_id: str, cmd: ControlCommand):
        try:
            return await manager.control_device(device_id, cmd)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    # ---------------- Telemetry ----------------

    @app.get("/api/devices/{device_id}/telemetry", response_model=list[TelemetryPoint])
    async def api_device_telemetry(
        device_id: str,
        hours: int = Query(default=24, ge=1, le=168),
    ):
        if not storage.get_device(device_id):
            raise HTTPException(status_code=404, detail="Không tìm thấy máy lạnh")
        return storage.get_telemetry(device_id, hours=hours)

    # ---------------- Schedules ----------------

    @app.get("/api/schedules", response_model=list[ScheduleRecord])
    async def api_list_schedules(device_id: Optional[str] = None):
        return storage.list_schedules(device_id=device_id)

    @app.post("/api/schedules", response_model=ScheduleRecord, status_code=201)
    async def api_create_schedule(payload: ScheduleCreate):
        if not storage.get_device(payload.device_id):
            raise HTTPException(status_code=404, detail="Không tìm thấy máy lạnh")
        return storage.create_schedule(payload)

    @app.patch("/api/schedules/{schedule_id}", response_model=ScheduleRecord)
    async def api_update_schedule(schedule_id: str, payload: ScheduleUpdate):
        updated = storage.update_schedule(schedule_id, payload)
        if not updated:
            raise HTTPException(status_code=404, detail="Không tìm thấy lịch chạy")
        return updated

    @app.delete("/api/schedules/{schedule_id}")
    async def api_delete_schedule(schedule_id: str):
        if not storage.delete_schedule(schedule_id):
            raise HTTPException(status_code=404, detail="Không tìm thấy lịch chạy")
        return {"deleted": True, "id": schedule_id}

    # ---------------- Countdown Timers ----------------

    @app.get("/api/timers", response_model=list[TimerRecord])
    async def api_list_timers(device_id: Optional[str] = None):
        return storage.list_timers(device_id=device_id, active_only=True)

    @app.post("/api/timers", response_model=TimerRecord, status_code=201)
    async def api_create_timer(payload: TimerCreate):
        if not storage.get_device(payload.device_id):
            raise HTTPException(status_code=404, detail="Không tìm thấy máy lạnh")
        return storage.create_timer(payload)

    @app.delete("/api/timers/{timer_id}")
    async def api_cancel_timer(timer_id: str):
        if not storage.set_timer_status(timer_id, "cancelled"):
            raise HTTPException(status_code=404, detail="Không tìm thấy hẹn giờ")
        return {"cancelled": True, "id": timer_id}

    # ---------------- UART Protocol Lab ----------------

    @app.post("/api/protocol/inspect", response_model=FrameInspectResponse)
    async def api_inspect_frame(req: FrameInspectRequest):
        try:
            raw = parse_hex_string(req.hex_string)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return inspect_frame(raw)

    @app.get("/api/protocol/sample-frames")
    async def api_sample_frames(device_id: Optional[str] = None):
        dev = storage.get_device(device_id) if device_id else None
        query_hex = format_hex(build_query_frame())
        control_hex = format_hex(build_control_frame(dev.state)) if dev else None
        return {
            "query_status_hex": query_hex,
            "current_control_hex": control_hex,
            "last_tx_hex": dev.state.last_tx_hex if dev else None,
            "last_rx_hex": dev.state.last_rx_hex if dev else None,
        }

    # ---------------- Static Frontend ----------------

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/")
    async def serve_index():
        index_file = STATIC_DIR / "index.html"
        if not index_file.exists():
            return {"message": "Comfee AC Controller API is running"}
        return FileResponse(index_file)

    return app


app = create_app()
