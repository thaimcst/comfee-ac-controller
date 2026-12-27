"""
Comfee (Midea) UART Protocol Codec.

Implements the raw Midea/Comfee serial frame specification (9600 8N1):
- Byte 0:     0xAA (Start byte)
- Byte 1:     Frame length excluding final checksum byte
- Byte 2:     Device type (0xAC = Air Conditioner)
- Byte 3:     Byte 1 XOR Byte 2
- Byte 4-7:   0x00 0x00 0x00 0x00
- Byte 8:     Protocol version (default 0x00)
- Byte 9:     Command type (0x02 = Control, 0x03 = Query/Read)
- Byte 10..:  Payload + CRC-8 (Dallas/Maxim, reflected poly 0x8C)
- Last byte:  Two's complement checksum of bytes [1 .. -2]
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Optional

from app.models import (
    ACMode,
    ACState,
    CODE_TO_MODE,
    CODE_TO_SWING,
    FAN_TO_CODE,
    FrameInspectResponse,
    MODE_TO_CODE,
    SWING_TO_CODE,
    SwingMode,
    code_to_fan_speed,
)

FRAME_START = 0xAA
DEVICE_TYPE_AC = 0xAC
CMD_CONTROL = 0x02
CMD_QUERY = 0x03
CONTROL_SOURCE = 0x02

# Exact status query payload from specification (bytes 10..31, 22 bytes before CRC-8)
QUERY_STATUS_PAYLOAD = bytes([
    0x41, 0x81, 0x00, 0xFF, 0x03, 0xFF, 0x00, 0x02,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x03, 0x00,
])


def crc8_maxim(data: bytes) -> int:
    """Compute Dallas/Maxim CRC-8 (reflected polynomial 0x8C, init 0x00)."""
    crc = 0x00
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x01:
                crc = (crc >> 1) ^ 0x8C
            else:
                crc >>= 1
    return crc & 0xFF


def midea_checksum(frame_without_checksum: bytes) -> int:
    """Compute two's complement checksum starting from byte 1."""
    if len(frame_without_checksum) < 2:
        raise ValueError("Frame too short for checksum")
    return (-sum(frame_without_checksum[1:])) & 0xFF


def format_hex(data: bytes) -> str:
    """Format raw bytes as uppercase space-separated hex string."""
    return " ".join(f"{b:02X}" for b in data)


def parse_hex_string(hex_string: str) -> bytes:
    """Parse flexible hex string (with spaces, colons, 0x prefixes, newlines) to bytes."""
    cleaned = (
        hex_string.replace("0x", "")
        .replace("0X", "")
        .replace(":", " ")
        .replace(",", " ")
        .replace("-", " ")
        .strip()
    )
    compact = "".join(cleaned.split())
    if not compact:
        raise ValueError("Chuỗi hex trống")
    if len(compact) % 2 != 0:
        raise ValueError("Số ký tự hex phải là số chẵn")
    try:
        return bytes.fromhex(compact)
    except ValueError as exc:
        raise ValueError(f"Chuỗi hex không hợp lệ: {exc}") from exc


def wrap_uart_frame(
    payload: bytes,
    command_type: int,
    protocol_version: int = 0x00,
    device_type: int = DEVICE_TYPE_AC,
) -> bytes:
    """Wrap a Midea payload with UART header, CRC-8, and trailing checksum."""
    payload_with_crc = payload + bytes([crc8_maxim(payload)])
    # Byte 1 is length excluding the final checksum byte:
    # 10 header bytes + len(payload_with_crc)
    length_field = 10 + len(payload_with_crc)
    header = bytes([
        FRAME_START,
        length_field & 0xFF,
        device_type & 0xFF,
        (length_field ^ device_type) & 0xFF,
        0x00, 0x00, 0x00, 0x00,
        protocol_version & 0xFF,
        command_type & 0xFF,
    ])
    body = header + payload_with_crc
    return body + bytes([midea_checksum(body)])


def build_query_frame() -> bytes:
    """
    Build the standard Comfee/Midea UART status query frame.
    Produces:
    AA 21 AC 8D 00 00 00 00 00 03 41 81 00 FF 03 FF 00 02 00 00 00 00 00 00 00 00 00 00 00 00 03 00 37 A4
    """
    return wrap_uart_frame(QUERY_STATUS_PAYLOAD, command_type=CMD_QUERY)


def build_control_payload(state: ACState) -> bytes:
    """Encode an ACState into a Midea 0x40 SetState payload (24 bytes before CRC-8)."""
    beep_bit = 0x40 if state.beep else 0x00
    power_bit = 0x01 if state.power else 0x00

    clamped_temp = max(16.0, min(30.0, round(state.target_temperature * 2) / 2))
    frac_temp, int_temp_f = math.modf(clamped_temp)
    int_temp = int(int_temp_f)

    if 17 <= int_temp <= 30:
        temp_nibble = (int_temp - 16) & 0x0F
        temp_alt = 0x00
    else:
        # 16°C uses alternate temperature field (byte 18 = temp - 12)
        temp_nibble = 0x00
        temp_alt = (int_temp - 12) & 0x1F

    half_bit = 0x10 if frac_temp >= 0.5 else 0x00
    mode_bits = (MODE_TO_CODE.get(state.mode, 2) & 0x07) << 5

    fan_code = FAN_TO_CODE.get(state.fan_speed, 102)
    swing_byte = 0x30 | (SWING_TO_CODE.get(state.swing_mode, 0) & 0x0F)

    turbo_alt = 0x20 if state.turbo else 0x00
    eco_bit = 0x80 if state.eco else 0x00
    sleep_bit = 0x01 if state.sleep else 0x00
    turbo_bit = 0x02 if state.turbo else 0x00

    return bytes([
        0x40,                                   # 0: Set state command
        CONTROL_SOURCE | beep_bit | power_bit,  # 1: Source + Beep + Power
        mode_bits | half_bit | temp_nibble,     # 2: Mode + 0.5°C + Target temp
        fan_code & 0xFF,                        # 3: Fan speed
        0x7F, 0x7F, 0x00,                       # 4-6: Hardware timers (inactive)
        swing_byte,                             # 7: Swing mode
        turbo_alt,                              # 8: Alt turbo / follow me
        eco_bit,                                # 9: ECO / purifier / aux
        sleep_bit | turbo_bit,                  # 10: Sleep / turbo / Celsius (bit2=0)
        0x00, 0x00, 0x00, 0x00,                 # 11-14: Reserved
        0x00, 0x00, 0x00,                       # 15-17: Reserved
        temp_alt,                               # 18: Alternate temperature
        40,                                     # 19: Default target humidity
        0x00,                                   # 20: Reserved
        0x00,                                   # 21: Freeze protection
        0x00,                                   # 22: Independent aux heat
        0x00,                                   # 23: Reserved
    ])


def build_control_frame(state: ACState) -> bytes:
    """Build a complete UART control frame (command type 0x02, payload 0x40)."""
    payload = build_control_payload(state)
    return wrap_uart_frame(payload, command_type=CMD_CONTROL)


def _encode_sensor_temp(temp: Optional[float]) -> tuple[int, int]:
    """Encode a Celsius sensor temperature into (main_byte, decimal_nibble)."""
    if temp is None:
        return 0xFF, 0
    clamped = max(-25.0, min(90.0, temp))
    main_byte = int(round(clamped * 2 + 50)) & 0xFF
    decimal = int(round((abs(clamped) - int(abs(clamped))) * 10)) & 0x0F
    return main_byte, decimal


def build_c0_response_frame(state: ACState, command_type: int = CMD_QUERY) -> bytes:
    """
    Encode an ACState into an authentic Midea 0xC0 UART response frame.
    Used by the Mock simulator and protocol test suite.
    """
    clamped_temp = max(16.0, min(30.0, round(state.target_temperature * 2) / 2))
    frac_temp, int_temp_f = math.modf(clamped_temp)
    int_temp = int(int_temp_f)

    if 17 <= int_temp <= 30:
        temp_nibble = (int_temp - 16) & 0x0F
        temp_alt = 0x00
    else:
        temp_nibble = 0x00
        temp_alt = (int_temp - 12) & 0x1F

    half_bit = 0x10 if frac_temp >= 0.5 else 0x00
    mode_bits = (MODE_TO_CODE.get(state.mode, 2) & 0x07) << 5

    indoor_byte, indoor_dec = _encode_sensor_temp(state.indoor_temperature)
    outdoor_byte, outdoor_dec = _encode_sensor_temp(state.outdoor_temperature)

    payload = bytearray(24)
    payload[0] = 0xC0
    payload[1] = 0x01 if state.power else 0x00
    payload[2] = mode_bits | half_bit | temp_nibble
    payload[3] = FAN_TO_CODE.get(state.fan_speed, 102) & 0x7F
    payload[7] = SWING_TO_CODE.get(state.swing_mode, 0) & 0x0F
    payload[8] = 0x20 if state.turbo else 0x00
    payload[9] = 0x10 if state.eco else 0x00
    payload[10] = (0x01 if state.sleep else 0x00) | (0x02 if state.turbo else 0x00)
    payload[11] = indoor_byte
    payload[12] = outdoor_byte
    payload[13] = temp_alt & 0x1F
    payload[14] = 0x00 if state.display_on else 0x70
    payload[15] = ((outdoor_dec & 0x0F) << 4) | (indoor_dec & 0x0F)
    payload[16] = state.error_code & 0xFF
    return wrap_uart_frame(bytes(payload), command_type=command_type)


def _decode_sensor_temp(raw_byte: int, dec_nibble: int, fahrenheit: bool = False) -> Optional[float]:
    if raw_byte == 0xFF:
        return None
    temp = (raw_byte - 50) / 2.0
    decimals = dec_nibble / 10.0
    if not fahrenheit and decimals:
        return round(int(temp) + (decimals if temp >= 0 else -decimals), 1)
    if decimals >= 0.5:
        return round(int(temp) + (0.5 if temp >= 0 else -0.5), 1)
    return round(temp, 1)


def decode_c0_payload(payload: bytes) -> dict[str, Any]:
    """
    Decode a Midea 0xC0 response payload according to Giao_thuc_may_lanh_Comfee.md.
    `payload[0]` must be 0xC0.
    """
    if len(payload) < 13 or payload[0] != 0xC0:
        raise ValueError("Payload không phải gói phản hồi trạng thái C0 hợp lệ")

    power = bool(payload[1] & 0x01)
    mode_code = (payload[2] >> 5) & 0x07
    mode = CODE_TO_MODE.get(mode_code, ACMode.COOL)

    target_temp = float((payload[2] & 0x0F) + 16)
    has_half = bool(payload[2] & 0x10)
    if has_half:
        target_temp += 0.5

    # Alternate target temp at byte 13 (if lower 5 bits != 0, temp = val + 12)
    if len(payload) > 13:
        alt_temp = payload[13] & 0x1F
        if alt_temp != 0:
            target_temp = float(alt_temp + 12) + (0.5 if has_half else 0.0)

    fan_code = payload[3] & 0x7F
    fan_speed = code_to_fan_speed(fan_code)

    swing_code = payload[7] & 0x0F
    swing_mode = CODE_TO_SWING.get(swing_code, SwingMode.OFF)

    turbo = bool(payload[8] & 0x20) or bool(payload[10] & 0x02)
    eco = bool(payload[9] & 0x10)
    sleep = bool(payload[10] & 0x01)
    fahrenheit = bool(payload[10] & 0x04)

    indoor_dec = (payload[15] & 0x0F) if len(payload) > 15 else 0
    outdoor_dec = ((payload[15] >> 4) & 0x0F) if len(payload) > 15 else 0

    indoor_temp = _decode_sensor_temp(payload[11], indoor_dec, fahrenheit)
    outdoor_temp = _decode_sensor_temp(payload[12], outdoor_dec, fahrenheit)

    display_on = (payload[14] != 0x70) if len(payload) > 14 else True
    error_code = payload[16] if len(payload) > 16 else 0

    return {
        "power": power,
        "mode": mode,
        "target_temperature": target_temp,
        "fan_speed": fan_speed,
        "fan_speed_raw": fan_code,
        "swing_mode": swing_mode,
        "eco": eco,
        "turbo": turbo,
        "sleep": sleep,
        "display_on": display_on,
        "indoor_temperature": indoor_temp,
        "outdoor_temperature": outdoor_temp,
        "error_code": error_code,
    }


def decode_c0_frame_to_state(
    frame: bytes,
    previous: Optional[ACState] = None,
    last_tx_hex: Optional[str] = None,
) -> ACState:
    """Validate a complete UART frame and convert its C0 payload into an ACState."""
    info = inspect_frame(frame)
    if not info.valid or not info.decoded_state:
        raise ValueError(f"Khung UART không hợp lệ: {', '.join(info.errors)}")

    d = info.decoded_state
    return ACState(
        power=d["power"],
        mode=ACMode(d["mode"]),
        target_temperature=d["target_temperature"],
        fan_speed=d["fan_speed"],
        swing_mode=SwingMode(d["swing_mode"]),
        eco=d["eco"],
        turbo=d["turbo"],
        sleep=d["sleep"],
        display_on=d["display_on"],
        beep=previous.beep if previous else True,
        indoor_temperature=d["indoor_temperature"],
        outdoor_temperature=d["outdoor_temperature"],
        online=True,
        error_code=d["error_code"],
        last_updated=datetime.now(timezone.utc).isoformat(),
        last_tx_hex=last_tx_hex or (previous.last_tx_hex if previous else None),
        last_rx_hex=format_hex(frame),
    )


def inspect_frame(raw: bytes) -> FrameInspectResponse:
    """Inspect any raw Comfee/Midea UART frame and return full validation diagnostics."""
    errors: list[str] = []
    hex_formatted = format_hex(raw)

    if len(raw) < 13:
        errors.append("Khung quá ngắn (tối thiểu 13 byte)")
        return FrameInspectResponse(
            valid=False,
            errors=errors,
            hex_formatted=hex_formatted,
            length_total=len(raw),
        )

    if raw[0] != FRAME_START:
        errors.append(f"Byte bắt đầu phải là AA (nhận {raw[0]:02X})")

    length_field = raw[1]
    if length_field != len(raw) - 1:
        errors.append(
            f"Độ dài byte 1 là {length_field} (0x{length_field:02X}), nhưng thực tế là {len(raw) - 1}"
        )

    device_type = f"0x{raw[2]:02X}" + (" (Máy lạnh AC)" if raw[2] == DEVICE_TYPE_AC else "")
    xor_valid = (raw[1] ^ raw[2]) == raw[3]
    if not xor_valid:
        errors.append(
            f"Byte 3 XOR sai: kỳ vọng {(raw[1] ^ raw[2]):02X}, nhận {raw[3]:02X}"
        )

    protocol_version = raw[8]
    cmd_map = {
        CMD_CONTROL: "0x02 (Điều khiển)",
        CMD_QUERY: "0x03 (Đọc trạng thái)",
    }
    command_type = cmd_map.get(raw[9], f"0x{raw[9]:02X}")

    payload = raw[10:-2]
    crc_expected = crc8_maxim(payload)
    crc_actual = raw[-2]
    crc_valid = crc_expected == crc_actual
    if not crc_valid:
        errors.append(f"CRC-8 sai: kỳ vọng {crc_expected:02X}, nhận {crc_actual:02X}")

    chk_expected = midea_checksum(raw[:-1])
    chk_actual = raw[-1]
    chk_valid = chk_expected == chk_actual
    if not chk_valid:
        errors.append(
            f"Checksum sai: kỳ vọng {chk_expected:02X}, nhận {chk_actual:02X}"
        )

    payload_type: Optional[str] = None
    decoded_state: Optional[dict[str, Any]] = None
    if payload:
        p0 = payload[0]
        if p0 == 0xC0:
            payload_type = "0xC0 (Phản hồi trạng thái máy lạnh)"
            try:
                decoded = decode_c0_payload(payload)
                decoded_state = {
                    k: (v.value if hasattr(v, "value") else v)
                    for k, v in decoded.items()
                }
            except ValueError as exc:
                errors.append(str(exc))
        elif p0 == 0x41:
            payload_type = "0x41 (Lệnh đọc trạng thái)"
        elif p0 == 0x40:
            payload_type = "0x40 (Lệnh điều khiển máy lạnh)"
        else:
            payload_type = f"0x{p0:02X}"

    return FrameInspectResponse(
        valid=len(errors) == 0,
        errors=errors,
        hex_formatted=hex_formatted,
        length_total=len(raw),
        length_field=length_field,
        device_type=device_type,
        xor_valid=xor_valid,
        protocol_version=protocol_version,
        command_type=command_type,
        crc8_expected=f"0x{crc_expected:02X}",
        crc8_actual=f"0x{crc_actual:02X}",
        crc8_valid=crc_valid,
        checksum_expected=f"0x{chk_expected:02X}",
        checksum_actual=f"0x{chk_actual:02X}",
        checksum_valid=chk_valid,
        payload_type=payload_type,
        decoded_state=decoded_state,
    )
