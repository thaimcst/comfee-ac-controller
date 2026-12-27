"""
Abstract base driver interface for Comfee (Midea) AC connections.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from app.models import ACState, ControlCommand, DeviceRecord


class ACDriver(ABC):
    """Common asynchronous interface implemented by LAN, UART, and Mock drivers."""

    def __init__(self, device: DeviceRecord) -> None:
        self.device = device
        self.state: ACState = device.state.model_copy(deep=True)

    @abstractmethod
    async def refresh(self) -> ACState:
        """Query current state from the air conditioner."""

    @abstractmethod
    async def apply(self, cmd: ControlCommand) -> ACState:
        """Apply partial control updates to the air conditioner and return updated state."""

    async def close(self) -> None:
        """Release underlying connections or serial ports."""
        return None
