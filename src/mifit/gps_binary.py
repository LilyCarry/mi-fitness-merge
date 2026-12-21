# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Carry
"""Sport GPS binary (fileType = 2) parser and encoder.

Implements classic v1/v2/v3 fixed-stride tracks and v4 TGC header reading,
cross-checked against better-mi-fitness-sync's SportGpsBinary.kt.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass

SERVER_SPORT_ID_LEN = 7
MAX_WORKOUT_SPAN_SEC = 86_400


@dataclass(frozen=True)
class GpsPoint:
    time_sec: int
    longitude: float
    latitude: float
    accuracy: float | None = None
    speed_mps: float | None = None
    altitude: float | None = None
    hdop: float | None = None
    gps_source: int | None = None


@dataclass(frozen=True)
class GpsHeader:
    time_sec: int
    tz_in_15min: int
    version: int
    sport_type: int
    data_valid: bytes
    body_offset: int


def gps_valid_len(version: int) -> int:
    if version in (1, 2, 3, 4):
        return 1
    if version == 5:
        return 2
    return -1


def gps_stride(version: int) -> int:
    if version == 1:
        return 12
    if version == 2:
        return 18
    if version == 3:
        return 26
    raise ValueError(f"Unsupported classic GPS stride for version {version}")


def decode_valid_bits(data_valid: bytes, field_count: int = 8) -> list[bool]:
    out = [False] * field_count
    for i in range(field_count):
        bi = i // 8
        bit = i % 8
        if bi >= len(data_valid):
            break
        out[i] = (data_valid[bi] & (1 << (7 - bit))) != 0
    if not any(out):
        out[0] = out[1] = out[2] = True
    return out


def encode_valid_bits(valid: list[bool], byte_len: int) -> bytes:
    buf = bytearray(byte_len)
    for i, flag in enumerate(valid):
        if flag:
            bi = i // 8
            bit = i % 8
            if bi < byte_len:
                buf[bi] |= 1 << (7 - bit)
    return bytes(buf)


def parse_header(data: bytes) -> GpsHeader | None:
    if len(data) < SERVER_SPORT_ID_LEN + 1:
        return None
    time_sec, tz, version, sport_type = struct.unpack_from("<IbBB", data, 0)
    vlen = gps_valid_len(version)
    if vlen < 0:
        return None
    voff = SERVER_SPORT_ID_LEN + 1
    if len(data) < voff + vlen:
        return None
    return GpsHeader(
        time_sec=time_sec,
        tz_in_15min=tz,
        version=version,
        sport_type=sport_type,
        data_valid=bytes(data[voff : voff + vlen]),
        body_offset=voff + vlen,
    )


def parse_points(data: bytes, *, enforce_time_window: bool = True) -> list[GpsPoint]:
    header = parse_header(data)
    if header is None:
        return []
    valid = decode_valid_bits(header.data_valid, 8)
    if header.version in (1, 2, 3):
        return _parse_classic(
            data,
            header,
            valid,
            stride=gps_stride(header.version),
            enforce_time_window=enforce_time_window,
        )
    if header.version == 4:
        return _parse_tgc_v4(data, header, valid, enforce_time_window=enforce_time_window)
    return []


def _parse_classic(
    data: bytes,
    header: GpsHeader,
    valid: list[bool],
    *,
    stride: int,
    enforce_time_window: bool,
) -> list[GpsPoint]:
    if header.data_valid[0] == 0 or not (valid[0] and valid[1] and valid[2]):
        return []
    length = len(data) - header.body_offset
    counted_len = length - 4
    has_count = False
    if counted_len >= 0:
        complete = counted_len // stride
        count = struct.unpack_from("<I", data, header.body_offset)[0]
        has_count = count == complete or (counted_len % stride != 0 and count == complete + 1)
    start = header.body_offset + 4 if has_count else header.body_offset
    return _read_fixed_records(
        data,
        start,
        len(data),
        header,
        valid,
        stride=stride,
        enforce_time_window=enforce_time_window,
    )


def _parse_tgc_v4(
    data: bytes,
    header: GpsHeader,
    valid: list[bool],
    *,
    enforce_time_window: bool,
) -> list[GpsPoint]:
    if len(data) < header.body_offset + 4:
        return []
    count = struct.unpack_from("<I", data, header.body_offset)[0]
    field_sizes = [4, 4, 4, 4, 2, 0, 4, 4]
    rec_size = sum(sz for i, sz in enumerate(field_sizes) if valid[i])
    if rec_size <= 0 or count > 500_000:
        return []
    start = header.body_offset + 4
    end = min(len(data), start + count * rec_size)
    # Classic v4 typically has all 8 fields (rec_size=26); handle general subset too.
    if rec_size == 26:
        return _read_fixed_records(
            data, start, end, header, valid, stride=26, enforce_time_window=enforce_time_window
        )
    points: list[GpsPoint] = []
    off = start
    while off + rec_size <= end:
        p = off
        t = 0
        lon = 0.0
        lat = 0.0
        acc = None
        spd = None
        src = None
        alt = None
        hdop = None
        for fi, sz in enumerate(field_sizes):
            if not valid[fi]:
                continue
            if fi == 0:
                t = struct.unpack_from("<I", data, p)[0]
            elif fi == 1:
                lon = struct.unpack_from("<f", data, p)[0]
            elif fi == 2:
                lat = struct.unpack_from("<f", data, p)[0]
            elif fi == 3:
                v = struct.unpack_from("<f", data, p)[0]
                acc = v if math.isfinite(v) and v >= 0 else None
            elif fi == 4:
                packed = struct.unpack_from("<H", data, p)[0]
                spd = (packed >> 4) / 10.0
                if valid[5]:
                    src = packed & 0xF
            elif fi == 6:
                v = struct.unpack_from("<f", data, p)[0]
                alt = v if math.isfinite(v) else None
            elif fi == 7:
                v = struct.unpack_from("<f", data, p)[0]
                hdop = v if math.isfinite(v) and v >= 0 else None
            p += sz
        if -180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0 and (lon != 0.0 or lat != 0.0):
            points.append(
                GpsPoint(
                    time_sec=t,
                    longitude=lon,
                    latitude=lat,
                    accuracy=acc,
                    speed_mps=spd,
                    altitude=alt,
                    hdop=hdop,
                    gps_source=src,
                )
            )
        off += rec_size
    return points


def _read_fixed_records(
    data: bytes,
    start: int,
    end: int,
    header: GpsHeader,
    valid: list[bool],
    *,
    stride: int,
    enforce_time_window: bool,
) -> list[GpsPoint]:
    points: list[GpsPoint] = []
    off = start
    while off + stride <= end:
        t, lon, lat = struct.unpack_from("<Iff", data, off)
        off_cur = off
        off += stride
        if enforce_time_window and not (header.time_sec <= t <= header.time_sec + MAX_WORKOUT_SPAN_SEC):
            continue
        if points and t <= points[-1].time_sec:
            continue
        if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0) or (lon == 0.0 and lat == 0.0):
            continue

        acc = None
        spd = None
        src = None
        alt = None
        hdop = None
        if stride >= 16 and valid[3]:
            v = struct.unpack_from("<f", data, off_cur + 12)[0]
            if math.isfinite(v) and v >= 0.0:
                acc = v
        if stride >= 18:
            packed = struct.unpack_from("<H", data, off_cur + 16)[0]
            if valid[4]:
                spd = (packed >> 4) / 10.0
            if valid[5]:
                src = packed & 0xF
        if stride >= 22 and valid[6]:
            v = struct.unpack_from("<f", data, off_cur + 18)[0]
            if math.isfinite(v):
                alt = v
        if stride >= 26 and valid[7]:
            v = struct.unpack_from("<f", data, off_cur + 22)[0]
            if math.isfinite(v) and v >= 0.0:
                hdop = v

        points.append(
            GpsPoint(
                time_sec=t,
                longitude=float(lon),
                latitude=float(lat),
                accuracy=acc,
                speed_mps=spd,
                altitude=alt,
                hdop=hdop,
                gps_source=src,
            )
        )
    return points


def encode_gps(
    points: list[GpsPoint],
    *,
    time_sec: int,
    tz_in_15min: int,
    sport_type: int,
    version: int = 3,
    include_count: bool = False,
    data_valid: bytes | None = None,
) -> bytes:
    """Encode GPS points into classic Mi Fitness binary (v1, v2, or v3)."""
    if version not in (1, 2, 3):
        raise ValueError(f"Classic GPS encoder supports version 1, 2, or 3 (got {version})")
    if data_valid is None:
        valid = [True, True, True, False, False, False, False, False]
        if version >= 2:
            valid[3] = any(p.accuracy is not None for p in points)
            valid[4] = any(p.speed_mps is not None for p in points)
            valid[5] = any(p.gps_source is not None for p in points)
        if version >= 3:
            valid[6] = any(p.altitude is not None for p in points)
            valid[7] = any(p.hdop is not None for p in points)
        data_valid = encode_valid_bits(valid, 1)
    else:
        if len(data_valid) != 1:
            raise ValueError("v1-v3 data_valid must be 1 byte")

    out = bytearray()
    out += struct.pack("<IbBBB", int(time_sec) & 0xFFFFFFFF, _to_i8(tz_in_15min), version, sport_type & 0xFF, 0)
    out += data_valid
    if include_count:
        out += struct.pack("<I", len(points))

    for p in points:
        out += struct.pack("<Iff", int(p.time_sec) & 0xFFFFFFFF, float(p.longitude), float(p.latitude))
        if version >= 2:
            acc = float(p.accuracy) if p.accuracy is not None else 0.0
            spd_tenths = int(round((p.speed_mps or 0.0) * 10.0))
            spd_tenths = max(0, min(0x0FFF, spd_tenths))
            src = (p.gps_source or 0) & 0xF
            packed = (spd_tenths << 4) | src
            out += struct.pack("<fH", acc, packed)
        if version >= 3:
            alt = float(p.altitude) if p.altitude is not None else 0.0
            hdop = float(p.hdop) if p.hdop is not None else 0.0
            out += struct.pack("<ff", alt, hdop)
    return bytes(out)


def _to_i8(val: int) -> int:
    v = int(val) & 0xFF
    return v - 256 if v >= 128 else v
