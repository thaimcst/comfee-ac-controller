"""
Device lifecycle manager, background polling loop, telemetry recorder, and scheduler engine.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Optional

from app.models import (
    ACState,
    ConnectionType,
    ControlCommand,
    DeviceCreate,
    DeviceRecord,
    DeviceUpdate,
)
from app.protocol.base import ACDriver
from app.protocol.lan_driver import LanACDriver
from app.protocol.mock_driver import MockACDriver
from app.protocol.uart_driver import UARTACDriver
from app.storage import Storage

logger = logging.getLogger(__name__)


class ACManager:
    """Coordinates all AC drivers, periodic polling, telemetry logging, and automated schedules."""

    def __init__(self, storage: Storage, poll_interval_s: float = 30.0) -> None:
        self.storage = storage
        self.poll_interval_s = poll_interval_s
        self._drivers: dict[str, ACDriver] = {}
        self._tasks: list[asyncio.Task] = []
        self._running = False

    def _create_driver(self, device: DeviceRecord) -> ACDriver:
        if device.connection_type == ConnectionType.LAN:
            return LanACDriver(device)
        if device.connection_type == ConnectionType.UART:
            return UARTACDriver(device)
        return MockACDriver(device)

    def _get_driver(self, device: DeviceRecord) -> ACDriver:
        drv = self._drivers.get(device.id)
        if drv is None:
            drv = self._create_driver(device)
            self._drivers[device.id] = drv
        else:
            drv.device = device
        return drv

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._tasks = [
            asyncio.create_task(self._poll_loop(), name="ac-poll-loop"),
            asyncio.create_task(self._scheduler_loop(), name="ac-scheduler-loop"),
        ]

    async def stop(self) -> None:
        self._running = False
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        for drv in list(self._drivers.values()):
            await drv.close()
        self._drivers.clear()

    async def create_device(self, payload: DeviceCreate) -> DeviceRecord:
        device = self.storage.create_device(payload)
        drv = self._get_driver(device)
        # Immediately prime state for Mock devices so UART TX/RX frames are populated
        if device.connection_type == ConnectionType.MOCK:
            state = await drv.refresh()
            self.storage.save_device_state(device.id, state)
            self.storage.record_telemetry(device.id, state)
            device.state = state
        return device

    async def update_device(self, device_id: str, payload: DeviceUpdate) -> Optional[DeviceRecord]:
        existing = self.storage.get_device(device_id)
        if not existing:
            return None
        updated = self.storage.update_device(device_id, payload)
        if updated and device_id in self._drivers:
            await self._drivers[device_id].close()
            del self._drivers[device_id]
        return updated

    async def delete_device(self, device_id: str) -> bool:
        if device_id in self._drivers:
            await self._drivers[device_id].close()
            del self._drivers[device_id]
        return self.storage.delete_device(device_id)

    async def refresh_device(self, device_id: str, record_telemetry: bool = True) -> DeviceRecord:
        device = self.storage.get_device(device_id)
        if not device:
            raise KeyError("Không tìm thấy máy lạnh")
        drv = self._get_driver(device)
        state = await drv.refresh()
        self.storage.save_device_state(device_id, state)
        if record_telemetry:
            self.storage.record_telemetry(device_id, state)
        device.state = state
        return device

    async def control_device(self, device_id: str, cmd: ControlCommand) -> DeviceRecord:
        device = self.storage.get_device(device_id)
        if not device:
            raise KeyError("Không tìm thấy máy lạnh")
        drv = self._get_driver(device)
        state = await drv.apply(cmd)
        self.storage.save_device_state(device_id, state)
        self.storage.record_telemetry(device_id, state)
        device.state = state
        return device

    async def _poll_loop(self) -> None:
        while self._running:
            try:
                await asyncio.sleep(self.poll_interval_s)
                for device in self.storage.list_devices():
                    try:
                        await self.refresh_device(device.id, record_telemetry=True)
                    except Exception as exc:
                        logger.debug("Background poll failed for %s: %s", device.id, exc)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.exception("Poll loop error: %s", exc)

    async def process_due_automations(self) -> int:
        """Evaluate active countdown timers and recurring schedules. Returns number executed."""
        executed = 0
        now_utc = datetime.now(timezone.utc)
        now_local = datetime.now()

        # 1. Countdown timers
        for timer in self.storage.list_timers(active_only=True):
            trigger_dt = datetime.fromisoformat(timer.trigger_at)
            if trigger_dt <= now_utc:
                cmd = ControlCommand(
                    power=timer.action_power,
                    mode=timer.action_mode,
                    target_temperature=timer.action_target_temp,
                )
                try:
                    await self.control_device(timer.device_id, cmd)
                    self.storage.set_timer_status(timer.id, "completed")
                    executed += 1
                    logger.info("Executed countdown timer %s on device %s", timer.id, timer.device_id)
                except Exception as exc:
                    logger.warning("Failed timer %s on %s: %s", timer.id, timer.device_id, exc)

        # 2. Recurring schedules (evaluated in server local time)
        today_str = now_local.strftime("%Y-%m-%d")
        current_hm = now_local.strftime("%H:%M")
        weekday = now_local.weekday()  # 0=Mon .. 6=Sun

        for sched in self.storage.list_schedules():
            if not sched.enabled:
                continue
            if weekday not in sched.days_of_week:
                continue
            if sched.time_hm != current_hm:
                continue
            if sched.last_triggered_date == today_str:
                continue

            cmd = ControlCommand(
                power=sched.action_power,
                mode=sched.action_mode,
                target_temperature=sched.action_target_temp,
                fan_speed=sched.action_fan_speed,
                swing_mode=sched.action_swing_mode,
                eco=sched.action_eco,
                sleep=sched.action_sleep,
            )
            try:
                await self.control_device(sched.device_id, cmd)
                self.storage.mark_schedule_triggered(sched.id, today_str)
                executed += 1
                logger.info("Executed schedule '%s' on device %s", sched.name, sched.device_id)
            except Exception as exc:
                logger.warning("Failed schedule %s on %s: %s", sched.id, sched.device_id, exc)

        return executed

    async def _scheduler_loop(self) -> None:
        while self._running:
            try:
                await self.process_due_automations()
                await asyncio.sleep(5.0)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.exception("Scheduler loop error: %s", exc)
