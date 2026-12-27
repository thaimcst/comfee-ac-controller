"""
Wi-Fi / LAN driver for Comfee (Midea) air conditioners powered by `msmart-ng`.

Supports:
- UDP LAN discovery (ports 6445 / 20086) with optional cloud credential lookup for V3 token/key
- Direct TCP port 6444 control (V2 and V3 encrypted 8370 protocol)
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from app.models import (
    ACMode,
    ACState,
    CODE_TO_MODE,
    CODE_TO_SWING,
    ControlCommand,
    DeviceRecord,
    DiscoveredLanDevice,
    FAN_TO_CODE,
    MODE_TO_CODE,
    SWING_TO_CODE,
    SwingMode,
    code_to_fan_speed,
)
from app.protocol.base import ACDriver

logger = logging.getLogger(__name__)

try:
    from msmart.device import AirConditioner as MSmartAC
    from msmart.discover import Discover as MSmartDiscover
except ImportError:  # pragma: no cover
    MSmartAC = None  # type: ignore
    MSmartDiscover = None  # type: ignore


async def discover_lan_devices(
    target: str = "255.255.255.255",
    timeout: int = 4,
    account: Optional[str] = None,
    password: Optional[str] = None,
    region: str = "US",
) -> list[DiscoveredLanDevice]:
    """Scan local network for Comfee/Midea AC units via msmart-ng."""
    if MSmartDiscover is None:
        raise RuntimeError("Thư viện msmart-ng chưa được cài đặt (pip install msmart-ng)")

    devices = await MSmartDiscover.discover(
        target=target,
        timeout=timeout,
        account=account or None,
        password=password or None,
        region=region or "US",
        auto_connect=bool(account and password),
    )

    found: list[DiscoveredLanDevice] = []
    for dev in devices:
        # Filter to AirConditioner (0xAC) or unknown devices that have IP + ID
        dev_type = getattr(dev, "type", None)
        if dev_type is not None and int(dev_type) != 0xAC:
            continue
        found.append(
            DiscoveredLanDevice(
                ip=str(getattr(dev, "ip", "")),
                port=int(getattr(dev, "port", 6444)),
                device_id=str(getattr(dev, "id", "")),
                name=str(getattr(dev, "name", "") or f"Comfee AC {getattr(dev, 'ip', '')}"),
                protocol_version=int(getattr(dev, "version", 3)),
                token=getattr(dev, "token", None),
                key=getattr(dev, "key", None),
                supported=bool(getattr(dev, "supported", True)),
            )
        )
    return found


class LanACDriver(ACDriver):
    """Wi-Fi/LAN driver using `msmart-ng` for V2 and V3 Comfee/Midea AC units."""

    def __init__(self, device: DeviceRecord) -> None:
        super().__init__(device)
        self._client: Optional[object] = None
        self._authenticated: bool = False

    def _build_client(self):
        if MSmartAC is None:
            raise RuntimeError("Thư viện msmart-ng chưa được cài đặt (pip install msmart-ng)")
        if not self.device.ip or not self.device.device_id:
            raise RuntimeError("Thiếu địa chỉ IP hoặc Device ID cho kết nối Wi-Fi/LAN")
        try:
            dev_id_int = int(self.device.device_id)
        except ValueError as exc:
            raise RuntimeError("Device ID phải là số nguyên (lấy từ lệnh dò tìm LAN)") from exc

        return MSmartAC(
            ip=self.device.ip,
            device_id=dev_id_int,
            port=self.device.port or 6444,
        )

    async def _ensure_client(self):
        if self._client is None:
            self._client = self._build_client()
            self._authenticated = False

        if self.device.protocol_version >= 3 and not self._authenticated:
            if not self.device.token or not self.device.key:
                raise RuntimeError(
                    "Máy lạnh giao thức V3 cần Token và Key (hãy dùng mục Dò tìm LAN hoặc msmart-ng discover để lấy)"
                )
            await self._client.authenticate(self.device.token, self.device.key)
            self._authenticated = True
        return self._client

    def _sync_from_client(self, client) -> ACState:
        op_mode_val = int(getattr(client, "operational_mode", 2) or 2)
        fan_val = int(getattr(client, "fan_speed", 102) or 102)
        swing_val = int(getattr(client, "swing_mode", 0) or 0)

        target_temp = getattr(client, "target_temperature", None)
        if target_temp is None:
            target_temp = self.state.target_temperature

        self.state = ACState(
            power=bool(getattr(client, "power_state", False)),
            mode=CODE_TO_MODE.get(op_mode_val, ACMode.COOL),
            target_temperature=max(16.0, min(30.0, float(target_temp))),
            fan_speed=code_to_fan_speed(fan_val),
            swing_mode=CODE_TO_SWING.get(swing_val, SwingMode.OFF),
            eco=bool(getattr(client, "eco", False)),
            turbo=bool(getattr(client, "turbo", False)),
            sleep=bool(getattr(client, "sleep", False)),
            display_on=bool(getattr(client, "display_on", True)),
            beep=bool(getattr(client, "beep", self.state.beep)),
            indoor_temperature=getattr(client, "indoor_temperature", None),
            outdoor_temperature=getattr(client, "outdoor_temperature", None),
            online=bool(getattr(client, "online", True)),
            error_code=int(getattr(client, "error_code", 0) or 0),
            last_updated=datetime.now(timezone.utc).isoformat(),
            last_tx_hex=self.state.last_tx_hex,
            last_rx_hex=self.state.last_rx_hex,
        )
        return self.state.model_copy(deep=True)

    async def refresh(self) -> ACState:
        try:
            client = await self._ensure_client()
            await client.refresh()
            return self._sync_from_client(client)
        except Exception as exc:
            logger.warning("LAN refresh failed for %s (%s): %s", self.device.id, self.device.ip, exc)
            self.state.online = False
            self.state.last_updated = datetime.now(timezone.utc).isoformat()
            raise RuntimeError(f"Không kết nối được máy LAN ({self.device.ip}): {exc}") from exc

    async def apply(self, cmd: ControlCommand) -> ACState:
        try:
            client = await self._ensure_client()
            updates = cmd.model_dump(exclude_none=True)

            if "power" in updates:
                client.power_state = bool(updates["power"])
            if "mode" in updates:
                mode_code = MODE_TO_CODE[ACMode(updates["mode"])]
                client.operational_mode = MSmartAC.OperationalMode(mode_code)
            if "target_temperature" in updates:
                client.target_temperature = float(updates["target_temperature"])
            if "fan_speed" in updates:
                fan_code = FAN_TO_CODE[updates["fan_speed"]]
                client.fan_speed = MSmartAC.FanSpeed(fan_code)
            if "swing_mode" in updates:
                swing_code = SWING_TO_CODE[SwingMode(updates["swing_mode"])]
                client.swing_mode = MSmartAC.SwingMode(swing_code)
            if "eco" in updates:
                client.eco = bool(updates["eco"])
            if "turbo" in updates:
                client.turbo = bool(updates["turbo"])
            if "sleep" in updates:
                client.sleep = bool(updates["sleep"])
            if "beep" in updates:
                client.beep = bool(updates["beep"])

            await client.apply()

            if "display_on" in updates:
                desired_display = bool(updates["display_on"])
                if bool(getattr(client, "display_on", True)) != desired_display:
                    await client.toggle_display()

            return self._sync_from_client(client)
        except Exception as exc:
            logger.warning("LAN apply failed for %s (%s): %s", self.device.id, self.device.ip, exc)
            self.state.online = False
            self.state.last_updated = datetime.now(timezone.utc).isoformat()
            raise RuntimeError(f"Lỗi điều khiển máy LAN ({self.device.ip}): {exc}") from exc
