"""
Real UART Serial driver for Comfee (Midea) air conditioners (9600 8N1).

Requires a USB-UART adapter or ESP UART bridge with 5V <-> 3.3V logic level shifting.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Optional

from app.models import ACState, ControlCommand, DeviceRecord, SerialPortInfo
from app.protocol.base import ACDriver
from app.protocol.midea_uart import (
    FRAME_START,
    build_control_frame,
    build_query_frame,
    decode_c0_frame_to_state,
    format_hex,
)

logger = logging.getLogger(__name__)

try:
    import serial
    from serial.tools import list_ports
except ImportError:  # pragma: no cover
    serial = None  # type: ignore
    list_ports = None  # type: ignore


def list_serial_ports() -> list[SerialPortInfo]:
    """List available local UART / USB-Serial ports."""
    if list_ports is None:
        return []
    result: list[SerialPortInfo] = []
    for port in list_ports.comports():
        result.append(
            SerialPortInfo(
                device=port.device,
                description=port.description or port.device,
                hwid=port.hwid or "",
            )
        )
    return result


class UARTACDriver(ACDriver):
    """Thread-safe UART 9600 8N1 driver speaking raw Midea/Comfee frames."""

    def __init__(self, device: DeviceRecord) -> None:
        super().__init__(device)
        self._lock = threading.Lock()
        self._serial: Optional[object] = None

    def _ensure_open(self):
        if serial is None:
            raise RuntimeError("Thư viện pyserial chưa được cài đặt (pip install pyserial)")
        if not self.device.serial_port:
            raise RuntimeError("Chưa cấu hình cổng Serial/UART (ví dụ /dev/ttyUSB0 hoặc COM3)")
        if self._serial is None or not getattr(self._serial, "is_open", False):
            self._serial = serial.Serial(
                port=self.device.serial_port,
                baudrate=self.device.baudrate or 9600,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=1.5,
                write_timeout=1.5,
            )
        return self._serial

    def _read_single_frame(self, ser, timeout_s: float = 2.0) -> bytes:
        """Synchronize on 0xAA and read one full Midea UART frame."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            b = ser.read(1)
            if not b:
                continue
            if b[0] != FRAME_START:
                continue
            length_b = ser.read(1)
            if not length_b:
                continue
            length_field = length_b[0]
            if length_field < 12 or length_field > 80:
                continue
            # Total bytes = length_field + 1; we already read 2 bytes (0xAA + length)
            remaining = length_field - 1
            rest = ser.read(remaining)
            if len(rest) == remaining:
                return bytes([FRAME_START, length_field]) + rest
        raise TimeoutError(f"Không nhận được phản hồi UART từ {self.device.serial_port}")

    def _exchange_sync(self, tx_frame: bytes) -> bytes:
        with self._lock:
            ser = self._ensure_open()
            ser.reset_input_buffer()
            ser.write(tx_frame)
            ser.flush()
            return self._read_single_frame(ser, timeout_s=2.0)

    async def refresh(self) -> ACState:
        tx_frame = build_query_frame()
        tx_hex = format_hex(tx_frame)
        try:
            rx_frame = await asyncio.to_thread(self._exchange_sync, tx_frame)
            self.state = decode_c0_frame_to_state(
                rx_frame,
                previous=self.state,
                last_tx_hex=tx_hex,
            )
            return self.state.model_copy(deep=True)
        except Exception as exc:
            logger.warning("UART refresh failed for %s: %s", self.device.id, exc)
            self.state.online = False
            self.state.last_tx_hex = tx_hex
            self.state.last_updated = datetime.now(timezone.utc).isoformat()
            raise RuntimeError(f"Lỗi đọc UART ({self.device.serial_port}): {exc}") from exc

    async def apply(self, cmd: ControlCommand) -> ACState:
        target = self.state.model_copy(deep=True)
        for field, value in cmd.model_dump(exclude_none=True).items():
            setattr(target, field, value)

        tx_frame = build_control_frame(target)
        tx_hex = format_hex(tx_frame)
        try:
            rx_frame = await asyncio.to_thread(self._exchange_sync, tx_frame)
            self.state = decode_c0_frame_to_state(
                rx_frame,
                previous=target,
                last_tx_hex=tx_hex,
            )
            return self.state.model_copy(deep=True)
        except Exception as exc:
            logger.warning("UART apply failed for %s: %s", self.device.id, exc)
            self.state.online = False
            self.state.last_tx_hex = tx_hex
            self.state.last_updated = datetime.now(timezone.utc).isoformat()
            raise RuntimeError(f"Lỗi gửi lệnh UART ({self.device.serial_port}): {exc}") from exc

    async def close(self) -> None:
        def _close_sync() -> None:
            with self._lock:
                if self._serial is not None and getattr(self._serial, "is_open", False):
                    self._serial.close()
                self._serial = None

        await asyncio.to_thread(_close_sync)
