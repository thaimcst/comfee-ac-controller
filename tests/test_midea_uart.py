"""Unit tests verifying Comfee/Midea UART frame encoding, CRC-8, checksum, and C0 decoding."""
from __future__ import annotations

import pytest

from app.models import ACMode, ACState, FanSpeed, SwingMode
from app.protocol.midea_uart import (
    CMD_CONTROL,
    CMD_QUERY,
    build_c0_response_frame,
    build_control_frame,
    build_query_frame,
    crc8_maxim,
    decode_c0_frame_to_state,
    decode_c0_payload,
    format_hex,
    inspect_frame,
    midea_checksum,
    parse_hex_string,
)

SPEC_QUERY_HEX = (
    "AA 21 AC 8D 00 00 00 00 00 03 "
    "41 81 00 FF 03 FF 00 02 00 00 00 00 00 00 00 00 00 00 00 00 03 00 37 A4"
)


def test_query_frame_matches_specification_byte_for_byte():
    frame = build_query_frame()
    assert format_hex(frame) == SPEC_QUERY_HEX
    assert len(frame) == 34
    assert frame[0] == 0xAA
    assert frame[1] == 0x21
    assert frame[2] == 0xAC
    assert frame[3] == (0x21 ^ 0xAC) == 0x8D
    assert frame[-2] == 0x37
    assert frame[-1] == 0xA4


def test_inspect_spec_query_frame_valid():
    raw = parse_hex_string(SPEC_QUERY_HEX)
    info = inspect_frame(raw)
    assert info.valid is True
    assert info.errors == []
    assert info.xor_valid is True
    assert info.crc8_valid is True
    assert info.checksum_valid is True
    assert info.crc8_actual == "0x37"
    assert info.checksum_actual == "0xA4"
    assert "0x41" in (info.payload_type or "")


def test_c0_roundtrip_normal_temperature_and_half_degree():
    state = ACState(
        power=True,
        mode=ACMode.COOL,
        target_temperature=25.5,
        fan_speed=FanSpeed.MEDIUM,
        swing_mode=SwingMode.VERTICAL,
        eco=True,
        turbo=False,
        sleep=True,
        display_on=False,
        indoor_temperature=27.3,
        outdoor_temperature=34.5,
        error_code=0,
    )
    frame = build_c0_response_frame(state, command_type=CMD_QUERY)
    info = inspect_frame(frame)
    assert info.valid is True
    assert info.decoded_state is not None

    decoded = decode_c0_frame_to_state(frame)
    assert decoded.power is True
    assert decoded.mode == ACMode.COOL
    assert decoded.target_temperature == 25.5
    assert decoded.fan_speed == FanSpeed.MEDIUM
    assert decoded.swing_mode == SwingMode.VERTICAL
    assert decoded.eco is True
    assert decoded.turbo is False
    assert decoded.sleep is True
    assert decoded.display_on is False
    assert decoded.indoor_temperature == 27.3
    assert decoded.outdoor_temperature == 34.5


def test_c0_alternate_temperature_byte13_for_16c():
    state = ACState(
        power=True,
        mode=ACMode.HEAT,
        target_temperature=16.0,
        fan_speed=FanSpeed.TURBO,
        swing_mode=SwingMode.BOTH,
        turbo=True,
        indoor_temperature=18.0,
        outdoor_temperature=11.5,
    )
    frame = build_c0_response_frame(state, command_type=CMD_CONTROL)
    payload = frame[10:-2]
    # Byte 13 low 5 bits should carry 16 - 12 = 4
    assert (payload[13] & 0x1F) == 4
    decoded = decode_c0_payload(payload)
    assert decoded["target_temperature"] == 16.0
    assert decoded["mode"] == ACMode.HEAT
    assert decoded["fan_speed"] == FanSpeed.TURBO
    assert decoded["swing_mode"] == SwingMode.BOTH
    assert decoded["turbo"] is True


def test_control_frame_has_valid_header_crc_and_checksum():
    state = ACState(
        power=True,
        mode=ACMode.DRY,
        target_temperature=24.5,
        fan_speed=FanSpeed.SILENT,
        swing_mode=SwingMode.HORIZONTAL,
        eco=False,
        sleep=False,
        beep=True,
    )
    frame = build_control_frame(state)
    info = inspect_frame(frame)
    assert info.valid is True
    assert frame[9] == CMD_CONTROL
    assert frame[10] == 0x40
    assert crc8_maxim(frame[10:-2]) == frame[-2]
    assert midea_checksum(frame[:-1]) == frame[-1]


def test_inspect_detects_corrupted_crc_and_checksum():
    raw = bytearray(parse_hex_string(SPEC_QUERY_HEX))
    raw[-2] ^= 0xFF  # corrupt CRC-8
    info = inspect_frame(bytes(raw))
    assert info.valid is False
    assert info.crc8_valid is False
    assert len(info.errors) >= 1
