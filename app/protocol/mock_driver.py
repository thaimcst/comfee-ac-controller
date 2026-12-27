"""
Realistic Demo / Mock simulator driver for Comfee (Midea) AC units.

Simulates thermal physics (room temperature approaching target setpoint,
outdoor diurnal variation) and produces genuine Comfee UART TX/RX hex frames
so the Protocol Inspector can be explored without physical hardware.
"""
from __future__ import annotations

import math
import random
import time
from datetime import datetime, timezone

from app.models import ACMode, ACState, ControlCommand, DeviceRecord, FanSpeed
from app.protocol.base import ACDriver
from app.protocol.midea_uart import (
    CMD_CONTROL,
    CMD_QUERY,
    build_c0_response_frame,
    build_control_frame,
    build_query_frame,
    decode_c0_frame_to_state,
    format_hex,
)


class MockACDriver(ACDriver):
    """Virtual Comfee AC unit with realistic thermal physics and real UART frame generation."""

    def __init__(
        self,
        device: DeviceRecord,
        initial_indoor: float = 29.5,
        initial_outdoor: float = 34.0,
    ) -> None:
        super().__init__(device)
        if self.state.indoor_temperature is None:
            self.state.indoor_temperature = initial_indoor
        if self.state.outdoor_temperature is None:
            self.state.outdoor_temperature = initial_outdoor
        self._base_outdoor = float(self.state.outdoor_temperature)
        self._last_tick = time.monotonic()

    def _simulate_physics(self) -> None:
        now = time.monotonic()
        dt = max(0.0, min(now - self._last_tick, 120.0))
        self._last_tick = now

        # Gentle sinusoidal outdoor drift (+/- 0.8°C)
        phase = (time.time() % 3600) / 3600.0 * 2 * math.pi
        outdoor = round(self._base_outdoor + 0.6 * math.sin(phase), 1)
        self.state.outdoor_temperature = outdoor

        indoor = float(self.state.indoor_temperature or 28.0)
        target = float(self.state.target_temperature)

        # Cooling/heating rate depends on fan speed and turbo/eco
        speed_factor = {
            FanSpeed.SILENT: 0.7,
            FanSpeed.LOW: 0.9,
            FanSpeed.MEDIUM: 1.15,
            FanSpeed.HIGH: 1.4,
            FanSpeed.TURBO: 1.8,
            FanSpeed.AUTO: 1.2,
        }.get(self.state.fan_speed, 1.0)
        if self.state.turbo:
            speed_factor *= 1.35
        if self.state.eco:
            speed_factor *= 0.8

        step = (dt / 60.0) * 0.45 * speed_factor

        if self.state.power:
            if self.state.mode == ACMode.COOL:
                if indoor > target:
                    indoor = max(target, indoor - step)
                else:
                    indoor += min(0.04, (outdoor - indoor) * 0.002 * (dt / 10.0))
            elif self.state.mode == ACMode.HEAT:
                if indoor < target:
                    indoor = min(target, indoor + step)
            elif self.state.mode == ACMode.AUTO:
                if indoor > target + 0.3:
                    indoor = max(target, indoor - step * 0.9)
                elif indoor < target - 0.3:
                    indoor = min(target, indoor + step * 0.9)
            elif self.state.mode == ACMode.DRY:
                if indoor > target:
                    indoor = max(target, indoor - step * 0.55)
            elif self.state.mode == ACMode.FAN_ONLY:
                # Slowly drift toward outdoor ambient
                indoor += (outdoor - 2.0 - indoor) * 0.005 * (dt / 10.0)
        else:
            # Off: room gradually warms/cools toward outdoor - 2°C
            ambient = outdoor - 2.0
            indoor += (ambient - indoor) * 0.015 * (dt / 10.0)

        # Subtle sensor micro-jitter (+/- 0.05°C)
        indoor += random.uniform(-0.02, 0.02)
        self.state.indoor_temperature = round(max(15.0, min(42.0, indoor)), 1)
        self.state.online = True

    async def refresh(self) -> ACState:
        self._simulate_physics()
        tx_frame = build_query_frame()
        rx_frame = build_c0_response_frame(self.state, command_type=CMD_QUERY)
        # Round-trip decode through real C0 parser so UI and UART frames stay 100% consistent
        self.state = decode_c0_frame_to_state(
            rx_frame,
            previous=self.state,
            last_tx_hex=format_hex(tx_frame),
        )
        self.state.last_updated = datetime.now(timezone.utc).isoformat()
        return self.state.model_copy(deep=True)

    async def apply(self, cmd: ControlCommand) -> ACState:
        self._simulate_physics()
        for field, value in cmd.model_dump(exclude_none=True).items():
            setattr(self.state, field, value)

        # Turbo and ECO are mutually exclusive on Comfee/Midea AC units
        if cmd.turbo is True:
            self.state.eco = False
        elif cmd.eco is True:
            self.state.turbo = False

        tx_frame = build_control_frame(self.state)
        rx_frame = build_c0_response_frame(self.state, command_type=CMD_CONTROL)
        self.state = decode_c0_frame_to_state(
            rx_frame,
            previous=self.state,
            last_tx_hex=format_hex(tx_frame),
        )
        self.state.last_updated = datetime.now(timezone.utc).isoformat()
        return self.state.model_copy(deep=True)
