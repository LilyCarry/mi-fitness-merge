# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Carry
"""Sport RECORD binary (fileType = 0) exact layout parser and lossless encoder.

Implements the multi-segment binary wire layout cross-checked against
better-mi-fitness-sync's SportRecordFormats.kt and SportRecordBinary.kt.

Key design for lossless merging:
Each parsed Segment keeps its raw `pause_initial`, `it_summary`, and `samples`
bytes alongside its `start_time` and `count`, plus `sample_stride` and field
positions. Re-encoding a merged workout preserves every single telemetry column
(HR, calorie tick, steps, distance, stride, landing impact, cadence, pace,
running power, elevation, etc.) byte-for-byte without losing unknown sub-fields.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from enum import Enum


class Kind(Enum):
    FOUR_DIMENSION = "four"
    ONE_DIMENSION = "one"


@dataclass(frozen=True)
class Dimension:
    type_id: int
    byte_size: int = 1
    since_version: int = 1
    until_version: int = 9999
    value_shift: int = 0
    value_mask: int = 0xFF


@dataclass(frozen=True)
class SummaryField:
    byte_count: int
    since_version: int = 1


@dataclass(frozen=True)
class Format:
    kind: Kind
    validity_lens: dict[int, int]
    dimensions: tuple[Dimension, ...]
    pause_initial: tuple[SummaryField, ...] = ()
    it_summary: tuple[SummaryField, ...] = ()
    per_second_samples: bool = True


def _d(type_id: int, byte_size: int = 1, since: int = 1, until: int = 9999) -> Dimension:
    return Dimension(type_id, byte_size, since, until)


def _cal_nibble(since: int = 1) -> Dimension:
    return Dimension(2, 1, since, value_shift=4, value_mask=0xF)


def _f(byte_count: int, since: int = 1) -> SummaryField:
    return SummaryField(byte_count, since)


_HR_AND_CAL = (_d(5), _d(2))


def format_for(proto: int, version: int) -> Format | None:
    fmt: Format | None = None
    if proto in (1, 2, 4, 5, 15):
        fmt = Format(
            Kind.FOUR_DIMENSION,
            {1: 2, 2: 2},
            (_cal_nibble(), _d(5), _d(6), _d(9)),
            pause_initial=(_f(4),),
            it_summary=(_f(1, since=2),),
        )
    elif proto == 3:
        fmt = Format(
            Kind.FOUR_DIMENSION,
            {1: 2, 2: 2, 3: 2, 4: 2, 5: 3, 6: 4, 7: 5, 8: 5, 9: 6},
            (
                _cal_nibble(),
                _d(5),
                _d(9),
                _d(40, since=3),
                _d(44, 4, since=5),
                _d(48, since=6),
                _d(49, since=6),
                _d(12, 2, since=6),
                _d(57, 2, since=7),
                _d(79, 2, since=9),
                _d(80, 2, since=9),
            ),
            it_summary=(_f(1, since=2), _f(4, since=4), _f(2, since=7), _f(4, since=8)),
        )
    elif proto == 6:
        fmt = Format(
            Kind.FOUR_DIMENSION,
            {1: 2, 2: 2},
            (_d(2), _d(5), _d(6)),
            pause_initial=(_f(4),),
            it_summary=(_f(1, since=2),),
        )
    elif proto == 7:
        if version == 1:
            fmt = Format(Kind.ONE_DIMENSION, {1: 1}, _HR_AND_CAL)
        else:
            fmt = Format(
                Kind.FOUR_DIMENSION,
                {2: 2, 3: 2, 4: 2, 5: 3, 6: 4},
                (
                    _cal_nibble(since=2),
                    _d(5, since=2),
                    _d(9, since=2),
                    _d(23, since=2),
                    _d(47, 2, since=5),
                    _d(51, 2, since=6),
                    _d(50, since=6),
                ),
                it_summary=(_f(1, since=3), _f(4, since=4)),
            )
    elif proto in (8, 12, 16):
        if proto == 8 and version >= 3:
            fmt = Format(
                Kind.FOUR_DIMENSION,
                {3: 2, 4: 2, 5: 2, 6: 2},
                (_d(5, since=3), _d(2, since=3), _d(38, since=3), _d(39, since=3)),
                it_summary=(
                    _f(1, since=2),
                    _f(4, since=4),
                    _f(2, since=5),
                    _f(2, since=5),
                    _f(2, since=5),
                ),
            )
        elif proto == 16:
            fmt = Format(
                Kind.ONE_DIMENSION,
                {1: 1, 2: 1, 3: 2, 4: 2, 5: 2, 6: 2},
                _HR_AND_CAL,
                it_summary=(_f(1, since=2),),
            )
        elif proto == 8:
            fmt = Format(
                Kind.ONE_DIMENSION,
                {1: 1, 2: 1},
                _HR_AND_CAL,
                it_summary=(_f(1, since=2),),
            )
        else:
            fmt = Format(
                Kind.ONE_DIMENSION,
                {1: 1, 2: 1, 3: 2, 4: 2, 5: 2, 6: 2},
                _HR_AND_CAL,
            )
    elif proto in (9, 10):
        fmt = Format(
            Kind.ONE_DIMENSION,
            {1: 2, 2: 2, 3: 3},
            (
                _d(-1), _d(1, 4), _d(11), _d(12, 2), _d(13, 2), _d(9, 2), _d(2, 2),
                _d(16, 2), _d(10, 2), _d(17), _d(18), _d(19), _d(20), _d(21), _d(22),
                _d(3, 2, since=2), _d(81, since=3), _d(82, since=3), _d(83, since=3),
                _d(84, 2, since=3), _d(85, 4, since=3), _d(86, since=3),
            ),
            per_second_samples=False,
        )
    elif proto == 11:
        fmt = Format(
            Kind.FOUR_DIMENSION,
            {1: 1, 2: 1, 3: 2},
            (_cal_nibble(), _d(5), _d(49, since=3)),
            it_summary=(_f(1, since=2),),
        )
    elif proto == 13:
        fmt = Format(
            Kind.FOUR_DIMENSION,
            {1: 2, 2: 2, 3: 2, 4: 2},
            (_d(5), _d(2), _d(24, until=3), _d(52, since=4)),
            it_summary=(_f(1, since=2), _f(4, since=3)),
        )
    elif proto == 14:
        if version < 5:
            fmt = Format(
                Kind.ONE_DIMENSION,
                {1: 1, 2: 1, 3: 1, 4: 1},
                (_d(5), _d(2), _d(35), _d(36), _d(37, since=2)),
                it_summary=(_f(1, since=3), _f(4, since=4)),
            )
        else:
            fmt = Format(
                Kind.FOUR_DIMENSION,
                {5: 3, 6: 3},
                (_d(5, since=5), _d(2, since=5), _d(53, 2, since=5), _d(36, since=5), _d(37, since=5)),
                it_summary=(_f(1, since=3), _f(4, since=4)),
            )
    elif proto == 18:
        fmt = Format(Kind.FOUR_DIMENSION, {1: 2}, (_d(5), _d(2), _d(29), _d(9)))
    elif proto == 19:
        fmt = Format(Kind.FOUR_DIMENSION, {1: 2}, (_d(5), _d(2), _d(27), _d(9)))
    elif proto == 20:
        fmt = Format(
            Kind.ONE_DIMENSION,
            {1: 1},
            (_d(1, 4), _d(2, 2), _d(3, 2), _d(31, 2), _d(32, 2), _d(33, 2), _d(34, 2)),
            per_second_samples=False,
        )
    elif proto == 21:
        fmt = Format(
            Kind.FOUR_DIMENSION,
            {1: 2, 2: 3, 3: 3, 4: 3},
            (
                _d(2), _d(5), _d(87, 4, since=4), _d(88, 2, since=4),
                _d(7, until=3), _d(9, until=3), _d(51, 2, since=2),
            ),
            pause_initial=(_f(1), _f(4)),
            it_summary=(_f(4, since=3), _f(4, since=3), _f(2, since=3), _f(2, since=3), _f(1, since=3)),
        )
    elif proto == 22:
        fmt = Format(
            Kind.FOUR_DIMENSION,
            {1: 2, 2: 3, 3: 3, 4: 3, 5: 5, 6: 6, 7: 6, 8: 7, 9: 7},
            (
                _cal_nibble(), _d(5), _d(87, 4, since=9), _d(6, 2, since=9),
                _d(6, until=8), _d(9, until=8), _d(40, since=2), _d(44, 4, since=4),
                _d(48, since=5), _d(49, since=5), _d(12, 2, since=5),
                _d(56, 2, since=6), _d(57, 2, since=6),
                _d(79, 2, since=8), _d(80, 2, since=8),
            ),
            pause_initial=(_f(4),),
            it_summary=(_f(1), _f(4, since=3), _f(4, since=6), _f(2, since=6), _f(4, since=7)),
        )
    elif proto == 23:
        fmt = Format(
            Kind.FOUR_DIMENSION,
            {1: 2, 2: 2, 3: 3, 4: 3, 5: 3, 6: 3, 7: 4},
            (
                _cal_nibble(), _d(5), _d(87, 4, since=6), _d(6, 2, since=6),
                _d(6, until=5), _d(9, until=5), _d(51, 2, since=3), _d(50, since=3),
            ),
            pause_initial=(_f(4),),
            it_summary=(_f(1), _f(4, since=2), _f(2, since=4), _f(4, since=5)),
        )
    elif proto == 24:
        fmt = Format(
            Kind.FOUR_DIMENSION,
            {1: 2, 2: 2},
            (_d(5), _d(2), _d(7, until=1), _d(87, 4, since=2)),
            pause_initial=(_f(4),),
        )
    elif proto == 25:
        fmt = Format(
            Kind.FOUR_DIMENSION,
            {1: 2, 2: 2},
            (_d(70), _d(71, 2), _d(72, 2), _d(73, 2)),
            it_summary=(
                _f(1), _f(4), _f(4), _f(2), _f(2), _f(2),
                _f(2, since=2), _f(2, since=2), _f(2, since=2),
            ),
        )
    elif proto == 26:
        fmt = Format(Kind.ONE_DIMENSION, {1: 1}, (_d(5), _d(2), _d(39)))

    if fmt is None or version not in fmt.validity_lens:
        return None
    return fmt


@dataclass(frozen=True)
class TimedValue:
    time_sec: int
    value: float


@dataclass(frozen=True)
class SampleLayout:
    stride: int
    hr_offset: int
    cal_offset: int
    cal_shift: int
    cal_mask: int
    per_second: bool
    field_offsets: dict[int, tuple[int, int]] = field(default_factory=dict)


@dataclass
class RecordSegment:
    start_time: int
    count: int
    pause_initial: bytes
    it_summary: bytes
    samples: bytes  # length == count * layout.stride


@dataclass
class ParsedRecordFile:
    time_sec: int
    tz_in_15min: int
    version: int
    proto: int
    reserved: int
    validity: bytes
    layout: SampleLayout
    segments: list[RecordSegment]


@dataclass(frozen=True)
class SecondSamples:
    heart_rate: list[TimedValue]
    calorie_ticks: list[TimedValue]
    cadence_spm: list[TimedValue] = field(default_factory=list)
    pace_sec_per_km: list[TimedValue] = field(default_factory=list)
    speed_mps: list[TimedValue] = field(default_factory=list)
    distance_ticks: list[TimedValue] = field(default_factory=list)
    elevation_m: list[TimedValue] = field(default_factory=list)


def compute_sample_layout(
    data: bytes, fmt: Format, version: int, validity_off: int
) -> SampleLayout | None:
    vlen = fmt.validity_lens[version]
    if validity_off + vlen > len(data):
        return None
    stride = 0
    hr_off = -1
    cal_off = -1
    cal_shift = 0
    cal_mask = 0xFF
    vidx = 0
    field_offsets: dict[int, tuple[int, int]] = {}

    for dim in fmt.dimensions:
        if not (dim.since_version <= version <= dim.until_version):
            continue
        if fmt.kind == Kind.FOUR_DIMENSION:
            bi = vidx // 2
            if bi >= vlen:
                return None
            byte = data[validity_off + bi]
            nibble = (byte >> 4) if (vidx % 2 == 0) else (byte & 0xF)
            vidx += 1
            stored = (nibble & 0x8) != 0
            val_stored = (nibble & 0x4) != 0
        else:
            stored = True
            if dim.type_id >= 0:
                bi = vidx // 8
                if bi >= vlen:
                    return None
                bit = (data[validity_off + bi] & (1 << (7 - (vidx % 8)))) != 0
                vidx += 1
                val_stored = bit
            else:
                val_stored = False

        if not stored:
            continue
        if val_stored:
            field_offsets[dim.type_id] = (stride, dim.byte_size)
            if dim.type_id == 5:
                hr_off = stride
            elif dim.type_id == 2:
                cal_off = stride
                cal_shift = dim.value_shift
                cal_mask = dim.value_mask
        stride += dim.byte_size

    if stride <= 0:
        return None
    return SampleLayout(stride, hr_off, cal_off, cal_shift, cal_mask, fmt.per_second_samples, field_offsets)


def _parse_segments_raw(
    data: bytes,
    offset: int,
    fmt: Format,
    version: int,
    validity_off: int,
    file_start: int,
    *,
    max_segments: int = 10_000,
    prev_end: int = 0,
) -> tuple[SampleLayout, list[RecordSegment], int] | None:
    layout = compute_sample_layout(data, fmt, version, validity_off)
    if layout is None:
        return None
    pause_len = sum(f.byte_count for f in fmt.pause_initial if f.since_version <= version)
    it_len = sum(f.byte_count for f in fmt.it_summary if f.since_version <= version)
    seg_hdr = pause_len + 8 + it_len

    segments: list[RecordSegment] = []
    off = offset
    seen = False
    while off < len(data) and len(segments) < max_segments:
        if off + seg_hdr > len(data):
            return None
        pause_bytes = bytes(data[off : off + pause_len])
        count, seg_start = struct.unpack_from("<II", data, off + pause_len)
        it_bytes = bytes(data[off + pause_len + 8 : off + seg_hdr])
        if seg_start > 1_000_000_000:
            start = seg_start
        elif not seen and file_start > 1_000_000_000:
            start = file_start
        else:
            return None
        if start < prev_end:
            return None
        samples_off = off + seg_hdr
        samples_len = count * layout.stride
        if samples_len > len(data) - samples_off:
            return None
        samples = bytes(data[samples_off : samples_off + samples_len])
        segments.append(
            RecordSegment(
                start_time=start,
                count=count,
                pause_initial=pause_bytes,
                it_summary=it_bytes,
                samples=samples,
            )
        )
        prev_end = start + count
        seen = True
        off = samples_off + samples_len
    if not segments:
        return None
    return layout, segments, off


def parse_record_file(data: bytes, session_start_hint: int = 0) -> ParsedRecordFile | None:
    """Losslessly parse a non-triathlon sport RECORD binary file."""
    if len(data) < 8:
        return None
    hdr_time, tz, version, proto, reserved = struct.unpack_from("<IbBBB", data, 0)
    if proto == 17:
        return None
    fmt = format_for(proto, version)
    if fmt is None:
        return None
    vlen = fmt.validity_lens[version]
    if 8 + vlen > len(data):
        return None
    validity = bytes(data[8 : 8 + vlen])
    file_start = hdr_time if hdr_time > 1_000_000_000 else session_start_hint
    parsed = _parse_segments_raw(data, 8 + vlen, fmt, version, 8, file_start)
    if parsed is None:
        return None
    layout, segments, consumed = parsed
    if consumed != len(data):
        return None
    return ParsedRecordFile(
        time_sec=hdr_time,
        tz_in_15min=tz,
        version=version,
        proto=proto,
        reserved=reserved,
        validity=validity,
        layout=layout,
        segments=segments,
    )


def encode_record_file(rec: ParsedRecordFile) -> bytes:
    """Losslessly encode a ParsedRecordFile back to Mi Fitness RECORD binary."""
    out = bytearray()
    out += struct.pack(
        "<IbBBB",
        int(rec.time_sec) & 0xFFFFFFFF,
        _to_i8(rec.tz_in_15min),
        rec.version & 0xFF,
        rec.proto & 0xFF,
        rec.reserved & 0xFF,
    )
    out += rec.validity
    for seg in rec.segments:
        expected_len = seg.count * rec.layout.stride
        if len(seg.samples) != expected_len:
            raise ValueError(
                f"Segment sample byte length {len(seg.samples)} != count({seg.count}) * stride({rec.layout.stride})"
            )
        out += seg.pause_initial
        out += struct.pack("<II", int(seg.count) & 0xFFFFFFFF, int(seg.start_time) & 0xFFFFFFFF)
        out += seg.it_summary
        out += seg.samples
    return bytes(out)


def parse_second_samples(data: bytes, session_start_hint: int = 0) -> SecondSamples | None:
    """Exact per-second extractor matching SportRecordBinary.parseSecondSamples."""
    if len(data) < 8:
        return None
    hdr_time, _, version, proto, _ = struct.unpack_from("<IbBBB", data, 0)
    file_start = hdr_time if hdr_time > 1_000_000_000 else session_start_hint

    hr: list[TimedValue] = []
    cal: list[TimedValue] = []
    cad: list[TimedValue] = []
    pace: list[TimedValue] = []
    spd: list[TimedValue] = []
    dist: list[TimedValue] = []
    elev: list[TimedValue] = []
    total_count = 0
    saw_hr = False

    def _collect(layout: SampleLayout, segments: list[RecordSegment]) -> None:
        nonlocal total_count, saw_hr
        for seg in segments:
            if layout.hr_offset >= 0 and seg.count > 0:
                saw_hr = True
            total_count += seg.count
            for i in range(seg.count):
                base = i * layout.stride
                t = seg.start_time + i
                if layout.hr_offset >= 0:
                    bpm = seg.samples[base + layout.hr_offset]
                    if 30 <= bpm <= 230:
                        hr.append(TimedValue(t, float(bpm)))
                if layout.cal_offset >= 0 and layout.per_second:
                    tick = (seg.samples[base + layout.cal_offset] >> layout.cal_shift) & layout.cal_mask
                    cal.append(TimedValue(t, float(tick)))
                if 49 in layout.field_offsets:
                    fo, fsz = layout.field_offsets[49]
                    if fsz == 1:
                        v = seg.samples[base + fo]
                        if 30 <= v <= 260:
                            cad.append(TimedValue(t, float(v)))
                if 12 in layout.field_offsets:
                    fo, fsz = layout.field_offsets[12]
                    if fsz == 2:
                        v = struct.unpack_from("<H", seg.samples, base + fo)[0]
                        if 60 <= v <= 3600:
                            pace.append(TimedValue(t, float(v)))
                if 51 in layout.field_offsets:
                    fo, fsz = layout.field_offsets[51]
                    if fsz == 2:
                        v = struct.unpack_from("<H", seg.samples, base + fo)[0] / 100.0
                        if 0.1 <= v <= 50.0:
                            spd.append(TimedValue(t, float(v)))
                if 9 in layout.field_offsets:
                    fo, fsz = layout.field_offsets[9]
                    if fsz == 1:
                        v = seg.samples[base + fo]
                        dist.append(TimedValue(t, float(v)))
                    elif fsz == 2:
                        # 15-bit distance in proto 22/23 v9/v6
                        raw16 = struct.unpack_from("<H", seg.samples, base + fo)[0]
                        dist.append(TimedValue(t, float(raw16 & 0x7FFF)))
                if 87 in layout.field_offsets:
                    fo, fsz = layout.field_offsets[87]
                    if fsz == 4:
                        v = struct.unpack_from("<f", seg.samples, base + fo)[0]
                        if -500.0 <= v <= 9000.0:
                            elev.append(TimedValue(t, float(v)))

    if proto == 17:
        if version not in (1, 2):
            return None
        off = 8
        prev_end = 0
        while off < len(data):
            if off + 2 > len(data):
                return None
            sub_type = data[off]
            sub_ver = data[off + 1]
            if sub_type == 0:
                sub_proto = 10
            elif sub_type == 1:
                sub_proto = 23 if version >= 2 else 6
            elif sub_type == 2:
                sub_proto = 22 if version >= 2 else 1
            else:
                return None
            fmt = format_for(sub_proto, sub_ver)
            if fmt is None:
                return None
            vlen = fmt.validity_lens[sub_ver]
            body_off = off + 2 + vlen
            if body_off > len(data):
                return None
            res = _parse_segments_raw(
                data, body_off, fmt, sub_ver, off + 2, file_start, max_segments=1, prev_end=prev_end
            )
            if res is None:
                return None
            layout, segs, off = res
            _collect(layout, segs)
            prev_end = segs[-1].start_time + segs[-1].count
        consumed = off
    else:
        parsed = parse_record_file(data, session_start_hint=session_start_hint)
        if parsed is None:
            return None
        _collect(parsed.layout, parsed.segments)
        consumed = len(data)

    if consumed != len(data) or total_count == 0 or not saw_hr:
        return None
    return SecondSamples(
        heart_rate=hr,
        calorie_ticks=cal,
        cadence_spm=cad,
        pace_sec_per_km=pace,
        speed_mps=spd,
        distance_ticks=dist,
        elevation_m=elev,
    )


def _to_i8(val: int) -> int:
    v = int(val) & 0xFF
    return v - 256 if v >= 128 else v
