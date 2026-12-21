# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Carry
"""Merge split Mi Fitness workout segments (summary JSON + RECORD + GPS)."""

from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass
from typing import Any

from .gps_binary import GpsPoint, encode_gps, parse_header as parse_gps_header, parse_points as parse_gps_points
from .record_binary import (
    ParsedRecordFile,
    RecordSegment,
    encode_record_file,
    parse_record_file,
    parse_second_samples,
)


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6_371_000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


@dataclass
class WorkoutSegmentInput:
    """One pulled workout fragment: cloud record JSON + optional decrypted FDS binaries."""

    record_json: dict[str, Any]
    gps_bin: bytes | None = None
    record_bin: bytes | None = None

    @property
    def start_time(self) -> int:
        val = self._parsed_value()
        return int(val.get("start_time") or self.record_json.get("time") or 0)

    def _parsed_value(self) -> dict[str, Any]:
        raw = self.record_json.get("value")
        if isinstance(raw, dict):
            return raw
        if isinstance(raw, str) and raw.strip():
            return json.loads(raw)
        return {}


@dataclass
class MergeResult:
    summary_record: dict[str, Any]
    gps_bin: bytes | None
    record_bin: bytes | None
    report: dict[str, Any]


def extract_tz_in_15min(record_meta: dict[str, Any], value: dict[str, Any]) -> int:
    """Resolve timezone offset in 15-minute units from workout summary JSON and metadata."""
    for key in ("timezone", "time_zone", "tz_in_15min"):
        val = value.get(key)
        if val is not None:
            return int(val)
    zone_offset = record_meta.get("zone_offset")
    return int(zone_offset if zone_offset is not None else 28800) // 900


_INT_SUM_FIELDS = (
    "total_cal",
    "uphill_duration",
    "downhill_duration",
    "hrm_sooth_relax_duration",
    "hrm_warm_up_duration",
    "hrm_fat_burning_duration",
    "hrm_aerobic_duration",
    "hrm_anaerobic_duration",
    "hrm_extreme_duration",
    "one_pace_zone_duration",
    "two_pace_zone_duration",
    "three_pace_zone_duration",
    "four_pace_zone_duration",
    "five_pace_zone_duration",
    "forefoot_landing_duration",
    "golpe_landing_duration",
    "heel_landing_duration",
    "hang_in_air_duration",
)

_MAX_INT_FIELDS = (
    "max_pace",
    "max_cadence",
    "max_running_power",
    "max_air_duration",
    "max_equal_pace",
)

_MAX_FLOAT_FIELDS = (
    ("max_speed", 3, True),
    ("max_height", 2, False),
    ("max_landing_impact", 2, True),
    ("max_vertical_amplitude", 2, True),
    ("max_vertical_stride_ratio", 2, True),
)

_MIN_INT_FIELDS = (
    "min_pace",
    "min_cadence",
    "min_touchdown_duration",
)

_MIN_FLOAT_FIELDS = (
    ("min_speed", 3, True),
    ("min_height", 2, False),
    ("min_touchdown_air_ratio", 2, True),
    ("min_vertical_amplitude", 2, True),
    ("min_vertical_stride_ratio", 2, True),
)

_WEIGHTED_AVG_INT_FIELDS = (
    "avg_stride",
    "avg_equal_pace",
    "avg_touchdown_duration",
    "avg_air_duration",
    "avg_running_power",
)

_WEIGHTED_AVG_FLOAT_FIELDS = (
    "avg_height",
    "avg_touchdown_air_ratio",
    "avg_landing_impact",
    "avg_vertical_amplitude",
    "avg_vertical_stride_ratio",
)


def _pick_first_present(dicts: list[dict[str, Any]], key: str) -> Any:
    for d in dicts:
        if key in d and d[key] is not None:
            return d[key]
    return None


def merge_gps_tracks(
    segments: list[WorkoutSegmentInput],
    *,
    merged_start_time: int,
    tz_in_15min: int,
    proto_type: int,
) -> tuple[bytes | None, dict[str, Any]]:
    all_points: list[GpsPoint] = []
    target_version = 3
    data_valid: bytes | None = None
    seen_ts: set[int] = set()
    dup_count = 0
    gap_events: list[dict[str, int]] = []

    for seg in segments:
        if not seg.gps_bin:
            continue
        hdr = parse_gps_header(seg.gps_bin)
        if hdr is not None:
            if hdr.version in (1, 2, 3):
                target_version = max(target_version, hdr.version) if len(segments) > 1 else hdr.version
                if data_valid is None and hdr.version == target_version:
                    data_valid = hdr.data_valid
        pts = parse_gps_points(seg.gps_bin, enforce_time_window=False)
        for p in pts:
            if p.time_sec in seen_ts:
                dup_count += 1
                continue
            seen_ts.add(p.time_sec)
            all_points.append(p)

    if not all_points:
        return None, {"point_count": 0, "duplicates_removed": dup_count, "gaps": []}

    all_points.sort(key=lambda p: p.time_sec)
    # Use highest classic version compatible with available fields
    if any(p.altitude is not None or p.hdop is not None for p in all_points):
        target_version = 3
    elif any(p.accuracy is not None or p.speed_mps is not None or p.gps_source is not None for p in all_points):
        target_version = min(max(target_version, 2), 3)
    else:
        target_version = 1

    # Detect disconnect gaps (> 15s between consecutive fixes) without fabricating points
    for prev, cur in zip(all_points, all_points[1:]):
        dt = cur.time_sec - prev.time_sec
        if dt > 15:
            gap_events.append({"from_ts": prev.time_sec, "to_ts": cur.time_sec, "gap_sec": dt})

    # Recompute GPS distance ignoring teleport jumps (> 15s gap)
    gps_dist_m = 0.0
    for prev, cur in zip(all_points, all_points[1:]):
        if cur.time_sec - prev.time_sec <= 15:
            gps_dist_m += haversine_m(prev.latitude, prev.longitude, cur.latitude, cur.longitude)

    encoded = encode_gps(
        all_points,
        time_sec=merged_start_time,
        tz_in_15min=tz_in_15min,
        sport_type=proto_type,
        version=target_version,
        include_count=False,
        data_valid=None,  # auto-derive accurate mask from present fields
    )
    return encoded, {
        "version": target_version,
        "point_count": len(all_points),
        "duplicates_removed": dup_count,
        "gaps": gap_events,
        "connected_distance_m": round(gps_dist_m, 2),
    }


def merge_record_binaries(
    segments: list[WorkoutSegmentInput],
    *,
    merged_start_time: int,
    tz_in_15min: int,
    proto_type: int,
) -> tuple[bytes | None, dict[str, Any]]:
    parsed_list: list[ParsedRecordFile] = []
    for seg in segments:
        if not seg.record_bin:
            continue
        p = parse_record_file(seg.record_bin, session_start_hint=seg.start_time)
        if p is None:
            raise ValueError(
                f"Failed to losslessly parse RECORD binary for segment starting at {seg.start_time}"
            )
        parsed_list.append(p)

    if not parsed_list:
        return None, {"segment_count": 0, "sample_count": 0}

    ref = parsed_list[0]
    for p in parsed_list[1:]:
        if (p.proto, p.version, p.validity, p.layout.stride) != (
            ref.proto,
            ref.version,
            ref.validity,
            ref.layout.stride,
        ):
            raise ValueError(
                "Incompatible RECORD binary layouts across segments: "
                f"({ref.proto}, v{ref.version}, stride={ref.layout.stride}) vs "
                f"({p.proto}, v{p.version}, stride={p.layout.stride})"
            )

    # Flatten & deduplicate overlapping seconds across segments while keeping real gaps separate.
    all_raw_segs: list[RecordSegment] = []
    for p in parsed_list:
        all_raw_segs.extend(p.segments)
    all_raw_segs.sort(key=lambda s: s.start_time)

    merged_segs: list[RecordSegment] = []
    prev_end = 0
    trimmed_overlap_sec = 0
    pause_gaps: list[dict[str, int]] = []
    stride = ref.layout.stride

    for s in all_raw_segs:
        start = s.start_time
        samples = s.samples
        count = s.count
        if count <= 0:
            continue
        if prev_end > 0 and start < prev_end:
            skip = prev_end - start
            if skip >= count:
                trimmed_overlap_sec += count
                continue
            trimmed_overlap_sec += skip
            start += skip
            count -= skip
            samples = samples[skip * stride :]
        elif prev_end > 0 and start > prev_end:
            pause_gaps.append({"from_ts": prev_end, "to_ts": start, "gap_sec": start - prev_end})

        merged_segs.append(
            RecordSegment(
                start_time=start,
                count=count,
                pause_initial=s.pause_initial,
                it_summary=s.it_summary,
                samples=samples,
            )
        )
        prev_end = start + count

    merged = ParsedRecordFile(
        time_sec=merged_start_time,
        tz_in_15min=tz_in_15min,
        version=ref.version,
        proto=proto_type,
        reserved=ref.reserved,
        validity=ref.validity,
        layout=ref.layout,
        segments=merged_segs,
    )
    blob = encode_record_file(merged)
    samples = parse_second_samples(blob, session_start_hint=merged_start_time)
    hr_vals = [x.value for x in (samples.heart_rate if samples else [])]
    cad_vals = [x.value for x in (samples.cadence_spm if samples else [])]
    return blob, {
        "proto": proto_type,
        "version": ref.version,
        "stride": stride,
        "segment_count": len(merged_segs),
        "sample_count": sum(s.count for s in merged_segs),
        "trimmed_overlap_sec": trimmed_overlap_sec,
        "pause_gaps": pause_gaps,
        "avg_hr": round(sum(hr_vals) / len(hr_vals), 1) if hr_vals else None,
        "max_hr": int(max(hr_vals)) if hr_vals else None,
        "min_hr": int(min(hr_vals)) if hr_vals else None,
        "avg_cadence": round(sum(cad_vals) / len(cad_vals), 1) if cad_vals else None,
    }


def _has_anti_cheat_flags(record_json: dict[str, Any]) -> bool:
    raw = record_json.get("cheat_info")
    if not raw:
        return False
    obj: Any = raw
    if isinstance(raw, str):
        if not raw.strip():
            return False
        try:
            obj = json.loads(raw)
        except ValueError:
            return True
    if isinstance(obj, dict):
        items = obj.get("items")
        return isinstance(items, list) and len(items) > 0
    return False


def merge_workouts(
    segments: list[WorkoutSegmentInput],
    *,
    new_start_time: int | None = None,
) -> MergeResult:
    """Merge 2+ split workout segments from the same device sid and sport proto_type."""
    if len(segments) < 2:
        raise ValueError("Need at least 2 workout segments to merge")

    ordered = sorted(segments, key=lambda s: s.start_time)
    if any(_has_anti_cheat_flags(s.record_json) for s in ordered):
        raise ValueError(
            "Refusing to merge segments carrying server anti-cheat flags in cheat_info"
        )
    values = [s._parsed_value() for s in ordered]
    sids = {str(s.record_json.get("sid") or "") for s in ordered}
    if len(sids) != 1:
        raise ValueError(f"Segments have different sid values: {sorted(sids)}")
    sid = next(iter(sids))

    proto_types = {int(v.get("proto_type", 0)) for v in values}
    if len(proto_types) != 1:
        raise ValueError(f"Segments have different proto_type values: {sorted(proto_types)}")
    proto_type = next(iter(proto_types))

    base_meta = copy.deepcopy(ordered[0].record_json)
    merged_val = copy.deepcopy(values[0])

    orig_start = min(int(v.get("start_time") or s.start_time) for s, v in zip(ordered, values))
    orig_end = max(
        int(v.get("end_time") or (s.start_time + int(v.get("duration") or 0)))
        for s, v in zip(ordered, values)
    )
    merged_start = int(new_start_time) if new_start_time is not None else orig_start
    tz_offset_sec = int(base_meta.get("zone_offset") if base_meta.get("zone_offset") is not None else 28800)
    tz_in_15min = extract_tz_in_15min(base_meta, merged_val)

    # Merge GPS & RECORD binaries (preserve original timestamps if merged_start == orig_start;
    # if testing with a shifted start time, keep sample timestamps relative? Warn in report.)
    gps_blob, gps_report = merge_gps_tracks(
        ordered,
        merged_start_time=merged_start,
        tz_in_15min=tz_in_15min,
        proto_type=proto_type,
    )
    rec_blob, rec_report = merge_record_binaries(
        ordered,
        merged_start_time=merged_start,
        tz_in_15min=tz_in_15min,
        proto_type=proto_type,
    )

    # Recompute core summary statistics from segments + exact second-level stream
    total_duration = sum(int(v.get("duration") or 0) for v in values)
    if rec_report.get("sample_count"):
        total_duration = int(rec_report["sample_count"])

    seg_distance_sum = sum(float(v.get("distance") or 0.0) for v in values)
    total_distance = int(round(seg_distance_sum))
    total_calories = int(round(sum(float(v.get("calories") or 0.0) for v in values)))
    total_steps = sum(int(v.get("steps") or 0) for v in values)

    merged_val["start_time"] = merged_start
    merged_val["end_time"] = orig_end if new_start_time is None else (merged_start + max(orig_end - orig_start, total_duration))
    merged_val["time"] = merged_start
    merged_val["duration"] = total_duration
    merged_val["distance"] = total_distance
    merged_val["calories"] = total_calories
    if any("steps" in v for v in values):
        merged_val["steps"] = total_steps

    for key in ("rise_height", "fall_height", "total_rise", "total_fall"):
        vals = [float(v[key]) for v in values if v.get(key) is not None]
        if vals:
            merged_val[key] = round(sum(vals), 2)

    for key in _INT_SUM_FIELDS:
        vals = [int(v[key]) for v in values if v.get(key) is not None]
        if vals:
            merged_val[key] = sum(vals)

    for key in _MAX_INT_FIELDS:
        vals = [int(v[key]) for v in values if v.get(key) is not None and int(v[key]) > 0]
        if vals:
            merged_val[key] = max(vals)

    for key, digits, positive_only in _MAX_FLOAT_FIELDS:
        vals = [
            float(v[key])
            for v in values
            if v.get(key) is not None and (not positive_only or float(v[key]) > 0)
        ]
        if vals:
            merged_val[key] = round(max(vals), digits)

    for key in _MIN_INT_FIELDS:
        vals = [int(v[key]) for v in values if v.get(key) is not None and int(v[key]) > 0]
        if vals:
            merged_val[key] = min(vals)

    for key, digits, positive_only in _MIN_FLOAT_FIELDS:
        vals = [
            float(v[key])
            for v in values
            if v.get(key) is not None and (not positive_only or float(v[key]) > 0)
        ]
        if vals:
            merged_val[key] = round(min(vals), digits)

    seg_weights = [max(1, int(v.get("duration") or 1)) for v in values]
    for key in _WEIGHTED_AVG_INT_FIELDS:
        pairs = [(float(v[key]), w) for v, w in zip(values, seg_weights) if v.get(key) is not None]
        if pairs:
            merged_val[key] = int(round(sum(x * w for x, w in pairs) / sum(w for _, w in pairs)))

    for key in _WEIGHTED_AVG_FLOAT_FIELDS:
        pairs = [(float(v[key]), w) for v, w in zip(values, seg_weights) if v.get(key) is not None]
        if pairs:
            merged_val[key] = round(sum(x * w for x, w in pairs) / sum(w for _, w in pairs), 2)

    if total_distance > 0 and total_duration > 0:
        avg_speed = (total_distance / total_duration) * 3.6
        avg_pace = total_duration / (total_distance / 1000.0)
        if _pick_first_present(values, "avg_speed") is not None:
            merged_val["avg_speed"] = round(avg_speed, 3)
        if _pick_first_present(values, "avg_pace") is not None:
            merged_val["avg_pace"] = int(round(avg_pace))
    if total_steps > 0 and total_duration > 0 and _pick_first_present(values, "avg_cadence") is not None:
        merged_val["avg_cadence"] = int(round(total_steps / (total_duration / 60.0)))

    # Heart rate stats: prefer exact decoded second-level stream when present
    if rec_report.get("avg_hr") is not None:
        merged_val["avg_hrm"] = int(round(rec_report["avg_hr"]))
        merged_val["max_hrm"] = int(rec_report["max_hr"])
        merged_val["min_hrm"] = int(rec_report["min_hr"])
    else:
        hrs = [float(v["avg_hrm"]) for v in values if v.get("avg_hrm") is not None]
        if hrs:
            w = [max(1, int(v.get("duration") or 1)) for v in values if v.get("avg_hrm") is not None]
            merged_val["avg_hrm"] = int(round(sum(h * wt for h, wt in zip(hrs, w)) / sum(w)))
        max_hrs = [int(v["max_hrm"]) for v in values if v.get("max_hrm") is not None]
        min_hrs = [int(v["min_hrm"]) for v in values if v.get("min_hrm") is not None]
        if max_hrs:
            merged_val["max_hrm"] = max(max_hrs)
        if min_hrs:
            merged_val["min_hrm"] = min(min_hrs)

    # Clear per-segment server-side fields not valid on merged record
    summary_record: dict[str, Any] = {
        "sid": sid,
        "key": base_meta.get("key") or "outdoor_running",
        "time": merged_start,
        "category": base_meta.get("category") or "",
        "zone_offset": tz_offset_sec,
        "zone_name": base_meta.get("zone_name") or "Asia/Shanghai",
        "value": json.dumps(merged_val, ensure_ascii=False, separators=(",", ":")),
        "deleted": False,
    }

    report = {
        "sid": sid,
        "key": summary_record["key"],
        "proto_type": proto_type,
        "tz_in_15min": tz_in_15min,
        "source_segment_count": len(ordered),
        "source_times": [s.start_time for s in ordered],
        "merged_time": merged_start,
        "merged_end_time": merged_val["end_time"],
        "duration_sec": total_duration,
        "distance_m": total_distance,
        "calories": total_calories,
        "steps": total_steps,
        "avg_hrm": merged_val.get("avg_hrm"),
        "max_hrm": merged_val.get("max_hrm"),
        "min_hrm": merged_val.get("min_hrm"),
        "avg_pace_sec_per_km": merged_val.get("avg_pace"),
        "gps": gps_report,
        "record": rec_report,
    }
    return MergeResult(
        summary_record=summary_record,
        gps_bin=gps_blob,
        record_bin=rec_blob,
        report=report,
    )
