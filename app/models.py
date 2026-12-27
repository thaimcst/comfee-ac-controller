"""
Pydantic data models for the Comfee (Midea) AC Controller.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


class ConnectionType(str, Enum):
    LAN = "lan"
    UART = "uart"
    MOCK = "mock"


class ACMode(str, Enum):
    AUTO = "auto"
    COOL = "cool"
    DRY = "dry"
    HEAT = "heat"
    FAN_ONLY = "fan_only"


MODE_TO_CODE: dict[ACMode, int] = {
    ACMode.AUTO: 1,
    ACMode.COOL: 2,
    ACMode.DRY: 3,
    ACMode.HEAT: 4,
    ACMode.FAN_ONLY: 5,
}
CODE_TO_MODE: dict[int, ACMode] = {v: k for k, v in MODE_TO_CODE.items()}


class FanSpeed(str, Enum):
    SILENT = "silent"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    TURBO = "turbo"
    AUTO = "auto"


FAN_TO_CODE: dict[FanSpeed, int] = {
    FanSpeed.SILENT: 20,
    FanSpeed.LOW: 40,
    FanSpeed.MEDIUM: 60,
    FanSpeed.HIGH: 80,
    FanSpeed.TURBO: 100,
    FanSpeed.AUTO: 102,
}


def code_to_fan_speed(code: int) -> FanSpeed:
    if code >= 101:
        return FanSpeed.AUTO
    if code >= 90:
        return FanSpeed.TURBO
    if code >= 70:
        return FanSpeed.HIGH
    if code >= 50:
        return FanSpeed.MEDIUM
    if code >= 30:
        return FanSpeed.LOW
    return FanSpeed.SILENT


class SwingMode(str, Enum):
    OFF = "off"
    VERTICAL = "vertical"
    HORIZONTAL = "horizontal"
    BOTH = "both"


SWING_TO_CODE: dict[SwingMode, int] = {
    SwingMode.OFF: 0x0,
    SwingMode.HORIZONTAL: 0x3,
    SwingMode.VERTICAL: 0xC,
    SwingMode.BOTH: 0xF,
}
CODE_TO_SWING: dict[int, SwingMode] = {v: k for k, v in SWING_TO_CODE.items()}


class ACState(BaseModel):
    power: bool = False
    mode: ACMode = ACMode.COOL
    target_temperature: float = Field(default=25.0, ge=16.0, le=30.0)
    fan_speed: FanSpeed = FanSpeed.AUTO
    swing_mode: SwingMode = SwingMode.OFF
    eco: bool = False
    turbo: bool = False
    sleep: bool = False
    display_on: bool = True
    beep: bool = True
    indoor_temperature: Optional[float] = None
    outdoor_temperature: Optional[float] = None
    online: bool = True
    error_code: int = 0
    last_updated: Optional[str] = None
    last_tx_hex: Optional[str] = None
    last_rx_hex: Optional[str] = None


class ControlCommand(BaseModel):
    power: Optional[bool] = None
    mode: Optional[ACMode] = None
    target_temperature: Optional[float] = Field(default=None, ge=16.0, le=30.0)
    fan_speed: Optional[FanSpeed] = None
    swing_mode: Optional[SwingMode] = None
    eco: Optional[bool] = None
    turbo: Optional[bool] = None
    sleep: Optional[bool] = None
    display_on: Optional[bool] = None
    beep: Optional[bool] = None


class DeviceCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    room: str = Field(default="Phòng khách", max_length=80)
    connection_type: ConnectionType = ConnectionType.MOCK
    # LAN fields
    ip: Optional[str] = None
    port: int = 6444
    device_id: Optional[str] = None
    protocol_version: int = 3
    token: Optional[str] = None
    key: Optional[str] = None
    # UART fields
    serial_port: Optional[str] = None
    baudrate: int = 9600
    # Mock initial environment
    initial_indoor_temp: Optional[float] = 29.5
    initial_outdoor_temp: Optional[float] = 34.0


class DeviceUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    room: Optional[str] = Field(default=None, max_length=80)
    connection_type: Optional[ConnectionType] = None
    ip: Optional[str] = None
    port: Optional[int] = None
    device_id: Optional[str] = None
    protocol_version: Optional[int] = None
    token: Optional[str] = None
    key: Optional[str] = None
    serial_port: Optional[str] = None
    baudrate: Optional[int] = None


class DeviceRecord(BaseModel):
    id: str
    name: str
    room: str
    connection_type: ConnectionType
    ip: Optional[str] = None
    port: int = 6444
    device_id: Optional[str] = None
    protocol_version: int = 3
    token: Optional[str] = None
    key: Optional[str] = None
    serial_port: Optional[str] = None
    baudrate: int = 9600
    created_at: str
    state: ACState = Field(default_factory=ACState)


class ScheduleCreate(BaseModel):
    device_id: str
    name: str = Field(..., min_length=1, max_length=80)
    time_hm: str = Field(..., pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    days_of_week: list[int] = Field(
        default_factory=lambda: [0, 1, 2, 3, 4, 5, 6],
        description="0=Monday .. 6=Sunday",
    )
    enabled: bool = True
    action_power: bool = True
    action_mode: Optional[ACMode] = None
    action_target_temp: Optional[float] = Field(default=None, ge=16.0, le=30.0)
    action_fan_speed: Optional[FanSpeed] = None
    action_swing_mode: Optional[SwingMode] = None
    action_eco: Optional[bool] = None
    action_sleep: Optional[bool] = None


class ScheduleUpdate(BaseModel):
    name: Optional[str] = None
    time_hm: Optional[str] = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    days_of_week: Optional[list[int]] = None
    enabled: Optional[bool] = None
    action_power: Optional[bool] = None
    action_mode: Optional[ACMode] = None
    action_target_temp: Optional[float] = Field(default=None, ge=16.0, le=30.0)
    action_fan_speed: Optional[FanSpeed] = None
    action_swing_mode: Optional[SwingMode] = None
    action_eco: Optional[bool] = None
    action_sleep: Optional[bool] = None


class ScheduleRecord(ScheduleCreate):
    id: str
    last_triggered_date: Optional[str] = None


class TimerCreate(BaseModel):
    device_id: str
    action_power: bool
    duration_minutes: int = Field(..., ge=1, le=1440)
    action_mode: Optional[ACMode] = None
    action_target_temp: Optional[float] = Field(default=None, ge=16.0, le=30.0)


class TimerRecord(BaseModel):
    id: str
    device_id: str
    action_power: bool
    action_mode: Optional[ACMode] = None
    action_target_temp: Optional[float] = None
    trigger_at: str
    remaining_seconds: int = 0
    status: Literal["active", "completed", "cancelled"] = "active"


class TelemetryPoint(BaseModel):
    timestamp: str
    indoor_temp: Optional[float] = None
    outdoor_temp: Optional[float] = None
    target_temp: Optional[float] = None
    power: bool = False
    mode: str = "cool"


class DiscoverLanRequest(BaseModel):
    target: str = "255.255.255.255"
    timeout: int = Field(default=4, ge=1, le=15)
    account: Optional[str] = None
    password: Optional[str] = None
    region: str = "US"


class DiscoveredLanDevice(BaseModel):
    ip: str
    port: int
    device_id: str
    name: str
    protocol_version: int
    token: Optional[str] = None
    key: Optional[str] = None
    supported: bool = True


class SerialPortInfo(BaseModel):
    device: str
    description: str
    hwid: str


class FrameInspectRequest(BaseModel):
    hex_string: str


class FrameInspectResponse(BaseModel):
    valid: bool
    errors: list[str]
    hex_formatted: str
    length_total: int
    length_field: Optional[int] = None
    device_type: Optional[str] = None
    xor_valid: Optional[bool] = None
    protocol_version: Optional[int] = None
    command_type: Optional[str] = None
    crc8_expected: Optional[str] = None
    crc8_actual: Optional[str] = None
    crc8_valid: Optional[bool] = None
    checksum_expected: Optional[str] = None
    checksum_actual: Optional[str] = None
    checksum_valid: Optional[bool] = None
    payload_type: Optional[str] = None
    decoded_state: Optional[dict[str, Any]] = None
