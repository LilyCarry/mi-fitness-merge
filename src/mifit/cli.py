# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Carry
"""CLI for Mi Fitness workout segment inspection, local merging, and gated upload."""

from __future__ import annotations

import argparse
import json
import shutil
import struct
import sys
from datetime import date, datetime, time as dtime, timezone, timedelta
from pathlib import Path
from typing import Any

import httpx

from .auth import (
    DEFAULT_USER_AGENT,
    MiSession,
    complete_qr_login,
    mask_id,
    poll_qr_login,
    start_qr_login,
)
from .client import MiApiError, MiHealthClient
from .crypto import FILE_TYPE_GPS, FILE_TYPE_RECORD, FdsKeys
from .gps_binary import encode_gps, parse_header as parse_gps_header, parse_points as parse_gps_points
from .merger import WorkoutSegmentInput, extract_tz_in_15min, merge_workouts
from .record_binary import parse_record_file, parse_second_samples

CN_TZ = timezone(timedelta(hours=8))
DEFAULT_SESSION = Path("data/session.json")


def _parse_date_range(start_s: str, end_s: str) -> tuple[int, int]:
    s_dt = datetime.combine(date.fromisoformat(start_s), dtime.min, tzinfo=CN_TZ)
    e_dt = datetime.combine(date.fromisoformat(end_s), dtime.max, tzinfo=CN_TZ)
    return int(s_dt.timestamp()), int(e_dt.timestamp())


def _parse_val(rec: dict[str, Any]) -> dict[str, Any]:
    raw = rec.get("value")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        return json.loads(raw)
    return {}


def _confirm_cloud_write(skip_prompt: bool) -> bool:
    print(
        "[WARNING] Unofficial cloud write to hlth.io.mi.com — proceed at your own risk.",
        flush=True,
    )
    if skip_prompt:
        return True
    answer = input("Type 'yes' to confirm cloud write: ").strip().lower()
    return answer == "yes"


def _cmd_login(args: argparse.Namespace) -> None:
    out_png: Path = args.qr_out
    qr_created = False
    try:
        with httpx.Client(
            timeout=httpx.Timeout(connect=10.0, read=45.0, write=10.0, pool=10.0),
            follow_redirects=False,
            headers={"User-Agent": DEFAULT_USER_AGENT},
        ) as client:
            qr = start_qr_login(client=client)
            if args.show_url:
                print(f"Login URL: {qr['login_url']}", flush=True)
            print(qr["tips"], flush=True)
            try:
                import qrcode

                img = qrcode.make(qr["login_url"])
                out_png.parent.mkdir(parents=True, exist_ok=True)
                img.save(out_png)
                qr_created = True
                print(f"QR image saved to: {out_png}", flush=True)
            except Exception:
                pass
            print("Waiting for scan confirmation...", flush=True)
            qr_res = poll_qr_login(
                qr["lp"],
                device_id=qr["device_id"],
                client=client,
                timeout_sec=args.timeout,
                on_poll_event=lambda msg: print(f"[qr] {msg}", flush=True),
            )
        session = complete_qr_login(qr_res, region=args.region)
        session.save(args.session, include_pass_token=args.save_pass_token)
        token_note = "with pass_token" if args.save_pass_token else "without pass_token"
        print(
            f"Session saved to {args.session} ({token_note}) for user {mask_id(session.user_id)} (region={session.region})",
            flush=True,
        )
    finally:
        if qr_created and not args.keep_qr and out_png.is_file():
            out_png.unlink(missing_ok=True)


def _cmd_list(args: argparse.Namespace) -> None:
    session = MiSession.load(args.session)
    start_ts, end_ts = _parse_date_range(args.start, args.end)
    with MiHealthClient(session) as client:
        recs = client.get_sport_records_by_time(start_ts, end_ts)
    print(f"Found {len(recs)} sport record(s) in {args.start}..{args.end}:")
    for idx, r in enumerate(recs):
        v = _parse_val(r)
        t = int(r.get("time") or v.get("start_time") or 0)
        dt_s = datetime.fromtimestamp(t, tz=CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        print(
            f"  [{idx}] time={t} ({dt_s}) key={r.get('key')} "
            f"proto={v.get('proto_type')} dist={v.get('distance')}m "
            f"dur={v.get('duration')}s sid={r.get('sid')}"
        )


def _cmd_pull(args: argparse.Namespace) -> None:
    session = MiSession.load(args.session)
    start_ts, end_ts = _parse_date_range(args.start, args.end)
    want_times = {int(x) for x in args.times}
    out_dir: Path = args.out
    out_dir.mkdir(parents=True, exist_ok=True)

    errors = 0
    with MiHealthClient(session) as client:
        recs = client.get_sport_records_by_time(start_ts, end_ts)
        selected = [
            r for r in recs
            if not want_times or int(r.get("time") or _parse_val(r).get("start_time") or 0) in want_times
        ]
        print(f"Pulling {len(selected)} record(s) into {out_dir}")
        for r in selected:
            v = _parse_val(r)
            sid = str(r.get("sid") or "")
            t = int(r.get("time") or v.get("start_time") or 0)
            tz_15 = extract_tz_in_15min(r, v)
            proto = int(v.get("proto_type") or 0)

            seg_dir = out_dir / f"{t}_{proto}"
            seg_dir.mkdir(parents=True, exist_ok=True)
            (seg_dir / "summary.json").write_text(
                json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            for label, ft in (("record.bin", FILE_TYPE_RECORD), ("gps.bin", FILE_TYPE_GPS)):
                try:
                    blob = client.download_sport_file(sid, t, tz_15, proto, ft)
                    (seg_dir / label).write_bytes(blob)
                    print(f"  {seg_dir.name}/{label}: {len(blob)} bytes")
                except MiApiError as exc:
                    if str(exc.code) in ("BAD_RESP", "NOT_FOUND", "EMPTY"):
                        print(f"  {seg_dir.name}/{label}: missing/empty ({exc})")
                    else:
                        errors += 1
                        print(f"  {seg_dir.name}/{label}: ERROR ({exc})", file=sys.stderr)
                except Exception as exc:
                    errors += 1
                    print(f"  {seg_dir.name}/{label}: ERROR ({exc})", file=sys.stderr)
    if errors:
        raise SystemExit(1)


def _cmd_inspect(args: argparse.Namespace) -> None:
    seg_dir: Path = args.dir
    summary = json.loads((seg_dir / "summary.json").read_text(encoding="utf-8"))
    v = _parse_val(summary)
    print(f"Summary: sid={summary.get('sid')} key={summary.get('key')} time={summary.get('time')} proto={v.get('proto_type')} dist={v.get('distance')}m dur={v.get('duration')}s")
    gps_path = seg_dir / "gps.bin"
    if gps_path.is_file():
        data = gps_path.read_bytes()
        if not data:
            print("GPS: empty (0 bytes, cleared)")
        else:
            hdr = parse_gps_header(data)
            pts = parse_gps_points(data, enforce_time_window=False)
            print(f"GPS: bytes={len(data)} header={hdr} points={len(pts)}")
    rec_path = seg_dir / "record.bin"
    if rec_path.is_file():
        data = rec_path.read_bytes()
        parsed = parse_record_file(data, session_start_hint=int(summary.get("time") or 0))
        samples = parse_second_samples(data, session_start_hint=int(summary.get("time") or 0))
        print(
            f"RECORD: bytes={len(data)} parsed_lossless={parsed is not None} "
            f"segs={len(parsed.segments) if parsed else 0} "
            f"hr_samples={len(samples.heart_rate) if samples else 0}"
        )


def _cmd_merge(args: argparse.Namespace) -> None:
    inputs: list[WorkoutSegmentInput] = []
    for d in args.segments:
        p = Path(d)
        summary = json.loads((p / "summary.json").read_text(encoding="utf-8"))
        gps_bin = (p / "gps.bin").read_bytes() if (p / "gps.bin").is_file() else None
        rec_bin = (p / "record.bin").read_bytes() if (p / "record.bin").is_file() else None
        inputs.append(WorkoutSegmentInput(record_json=summary, gps_bin=gps_bin, record_bin=rec_bin))

    res = merge_workouts(inputs, new_start_time=args.new_start_time)
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(
        json.dumps(res.summary_record, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if res.gps_bin is not None:
        (out / "gps.bin").write_bytes(res.gps_bin)
    if res.record_bin is not None:
        (out / "record.bin").write_bytes(res.record_bin)
    (out / "merge_report.json").write_text(
        json.dumps(res.report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(res.report, ensure_ascii=False, indent=2))


def _cmd_patch_gps(args: argparse.Namespace) -> None:
    target_dir: Path = args.target_dir
    gps_src: Path = args.gps_from
    out_dir: Path = args.out

    target_summary_path = target_dir / "summary.json"
    if not target_summary_path.is_file():
        raise FileNotFoundError(f"summary.json not found in {target_dir}")
    summary = json.loads(target_summary_path.read_text(encoding="utf-8"))
    v = _parse_val(summary)
    target_time = int(summary["time"])
    target_tz = extract_tz_in_15min(summary, v)
    target_proto = int(v["proto_type"])

    src_gps_path = (gps_src / "gps.bin") if gps_src.is_dir() else gps_src
    if not src_gps_path.is_file():
        raise FileNotFoundError(f"Source gps.bin not found: {src_gps_path}")
    orig_gps = src_gps_path.read_bytes()
    hdr = parse_gps_header(orig_gps)
    if hdr is None or hdr.version not in (1, 2, 3):
        raise ValueError(f"Unsupported source GPS header: {hdr}")
    pts = parse_gps_points(orig_gps, enforce_time_window=False)
    if not pts:
        raise ValueError("Source gps.bin contains 0 GPS points")

    target_end = int(v.get("end_time") or (target_time + int(v.get("duration") or 0)))
    gps_start, gps_end = pts[0].time_sec, pts[-1].time_sec
    overlaps = not (gps_end < target_time - 60 or gps_start > target_end + 60)
    if not overlaps and not args.force_time_mismatch:
        raise ValueError(
            f"Source GPS time range ({gps_start}..{gps_end}) does not overlap target workout "
            f"({target_time}..{target_end}). Pass --force-time-mismatch to override."
        )

    patched_gps = encode_gps(
        pts,
        time_sec=target_time,
        tz_in_15min=target_tz,
        sport_type=target_proto,
        version=hdr.version,
        data_valid=hdr.data_valid,
    )
    if len(patched_gps) != len(orig_gps):
        raise ValueError(
            f"Re-encoded GPS length mismatch: {len(patched_gps)} vs source {len(orig_gps)}"
        )
    if patched_gps[:4] != struct.pack("<I", target_time):
        raise ValueError("Re-encoded GPS header timestamp verification failed")
    if patched_gps[7:] != orig_gps[7:]:
        raise ValueError("Re-encoded GPS payload bytes differ from source after header")

    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(target_summary_path, out_dir / "summary.json")
    (out_dir / "gps.bin").write_bytes(patched_gps)
    print(
        json.dumps(
            {
                "target_sid": str(summary.get("sid") or ""),
                "target_time": target_time,
                "tz_in_15min": target_tz,
                "proto_type": target_proto,
                "gps_version": hdr.version,
                "bytes": len(patched_gps),
                "point_count": len(pts),
                "ts_start": pts[0].time_sec,
                "ts_end": pts[-1].time_sec,
                "payload_identical": patched_gps[7:] == orig_gps[7:],
                "out_dir": str(out_dir),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def _cmd_upload(args: argparse.Namespace) -> None:
    merged_dir: Path = args.dir
    summary = json.loads((merged_dir / "summary.json").read_text(encoding="utf-8"))
    v = _parse_val(summary)
    sid = str(summary["sid"])
    time_sec = int(summary["time"])
    tz_15 = extract_tz_in_15min(summary, v)
    proto = int(v["proto_type"])

    rec_path = merged_dir / "record.bin"
    gps_path = merged_dir / "gps.bin"
    uploads: list[tuple[str, int, bytes]] = []
    if args.gps_only:
        if not gps_path.is_file():
            raise FileNotFoundError(f"gps.bin not found in {merged_dir}")
        uploads.append(("gps.bin", FILE_TYPE_GPS, gps_path.read_bytes()))
    else:
        if rec_path.is_file():
            uploads.append(("record.bin", FILE_TYPE_RECORD, rec_path.read_bytes()))
        if gps_path.is_file():
            uploads.append(("gps.bin", FILE_TYPE_GPS, gps_path.read_bytes()))

    print("=== Upload Plan ===")
    print(f"Target sid={sid} time={time_sec} tz15={tz_15} proto={proto} key={summary.get('key')}")
    for name, ft, blob in uploads:
        suffix = FdsKeys.suffix_for_sport_file(sid, time_sec, tz_15, proto, ft)
        print(f"  1. FDS PUT {name} ({len(blob)} bytes) fileType={ft} suffix={suffix}")
    if args.gps_only:
        print("  2. Skipped up_sport_records (--gps-only)")
    else:
        print(f"  2. POST /app/v1/data/up_sport_records (1 summary record)")

    if not args.execute:
        print("\nDRY RUN only. Re-run with --execute to actually upload to Mi Cloud.")
        return

    session = MiSession.load(args.session)
    with MiHealthClient(session) as client:
        # Overwrite guard: probe cloud before issuing any write requests.
        if args.gps_only:
            try:
                existing_gps = client.download_sport_gps(sid, time_sec, tz_15, proto)
            except MiApiError as exc:
                if str(exc.code) in ("BAD_RESP", "NOT_FOUND", "EMPTY"):
                    existing_gps = b""
                else:
                    raise
            if existing_gps and not args.allow_overwrite:
                raise SystemExit(
                    f"Aborted: cloud gps.bin already exists ({len(existing_gps)} bytes). "
                    "Pass --allow-overwrite to replace it."
                )
        else:
            existing_recs = client.get_sport_records_by_time(time_sec, time_sec)
            key = str(summary.get("key") or "")
            conflict = any(
                str(r.get("sid") or "") == sid
                and str(r.get("key") or "") == key
                and int(r.get("time") or 0) == time_sec
                for r in existing_recs
            )
            if conflict and not args.allow_overwrite:
                raise SystemExit(
                    f"Aborted: cloud sport record already exists for sid={sid} key={key} time={time_sec}. "
                    "Pass --allow-overwrite to replace it."
                )

        if not _confirm_cloud_write(args.yes):
            print("Aborted by user.")
            return

        for name, ft, blob in uploads:
            meta = client.upload_sport_file(sid, time_sec, tz_15, proto, ft, blob)
            print(f"Uploaded {name} -> {meta.obj_name}")
        if not args.gps_only:
            ok = client.upload_sport_records([summary])
            print(f"up_sport_records result: {ok}")


def _cmd_clear_gps(args: argparse.Namespace) -> None:
    target_dir: Path = args.dir
    summary_path = target_dir / "summary.json"
    if not summary_path.is_file():
        raise FileNotFoundError(f"summary.json not found in {target_dir}")
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    v = _parse_val(summary)
    sid = str(summary["sid"])
    time_sec = int(summary["time"])
    tz_15 = extract_tz_in_15min(summary, v)
    proto = int(v["proto_type"])
    suffix = FdsKeys.suffix_for_sport_file(sid, time_sec, tz_15, proto, FILE_TYPE_GPS)

    print("=== Clear GPS Plan ===")
    print(f"Target sid={sid} time={time_sec} tz15={tz_15} proto={proto} key={summary.get('key')}")
    print(f"  1. Overwrite fileType=2 (GPS) with encrypted 0-byte payload suffix={suffix}")
    print("  2. Leave summary.json and record.bin untouched")

    if not args.execute:
        print("\nDRY RUN only. Re-run with --execute to actually clear cloud GPS.")
        return

    print("Reminder: Ensure you have a local backup of gps.bin before clearing cloud data.")
    if not _confirm_cloud_write(args.yes):
        print("Aborted by user.")
        return

    session = MiSession.load(args.session)
    with MiHealthClient(session) as client:
        meta = client.upload_sport_file(sid, time_sec, tz_15, proto, FILE_TYPE_GPS, b"")
        print(f"Cleared gps.bin -> {meta.obj_name}")
        print("Note: If Mi Fitness App already cached this GPS file locally, clear App cache or re-login to refresh.")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mifit", description="Mi Fitness segment merge toolkit")
    sub = p.add_subparsers(dest="cmd", required=True)

    pl = sub.add_parser("login", help="QR login to Mi Account (CN)")
    pl.add_argument("--session", type=Path, default=DEFAULT_SESSION)
    pl.add_argument("--qr-out", type=Path, default=Path("data/login_qr.png"))
    pl.add_argument("--keep-qr", action="store_true", help="Keep temporary QR PNG after login")
    pl.add_argument("--show-url", action="store_true", help="Print raw QR login URL to stdout")
    pl.add_argument(
        "--save-pass-token",
        action="store_true",
        help="Persist high-privilege pass_token to session file (omitted by default)",
    )
    pl.add_argument("--region", default="cn")
    pl.add_argument("--timeout", type=int, default=180)
    pl.set_defaults(func=_cmd_login)

    pls = sub.add_parser("list", help="List sport records in a date range")
    pls.add_argument("--session", type=Path, default=DEFAULT_SESSION)
    pls.add_argument("--start", required=True)
    pls.add_argument("--end", required=True)
    pls.set_defaults(func=_cmd_list)

    pp = sub.add_parser("pull", help="Download sport summaries and FDS binaries")
    pp.add_argument("--session", type=Path, default=DEFAULT_SESSION)
    pp.add_argument("--start", required=True)
    pp.add_argument("--end", required=True)
    pp.add_argument("--times", nargs="*", default=[])
    pp.add_argument("--out", type=Path, default=Path("data/segments"))
    pp.set_defaults(func=_cmd_pull)

    pi = sub.add_parser("inspect", help="Inspect a pulled segment directory")
    pi.add_argument("dir", type=Path)
    pi.set_defaults(func=_cmd_inspect)

    pm = sub.add_parser("merge", help="Merge 2+ pulled segment directories locally")
    pm.add_argument("segments", nargs="+")
    pm.add_argument("--out", type=Path, default=Path("data/merged"))
    pm.add_argument("--new-start-time", type=int, default=None)
    pm.set_defaults(func=_cmd_merge)

    pg = sub.add_parser(
        "patch-gps",
        help="Re-header a source gps.bin to match a target watch workout directory",
    )
    pg.add_argument("target_dir", type=Path, help="Target segment dir containing summary.json")
    pg.add_argument(
        "--gps-from",
        type=Path,
        required=True,
        help="Source gps.bin path or segment dir containing gps.bin",
    )
    pg.add_argument("--out", type=Path, default=Path("data/patched_gps"))
    pg.add_argument(
        "--force-time-mismatch",
        action="store_true",
        help="Allow patching GPS whose timestamps do not overlap target workout window",
    )
    pg.set_defaults(func=_cmd_patch_gps)

    pu = sub.add_parser("upload", help="Upload a merged workout (defaults to --dry-run)")
    pu.add_argument("dir", type=Path)
    pu.add_argument("--session", type=Path, default=DEFAULT_SESSION)
    pu.add_argument(
        "--gps-only",
        action="store_true",
        help="Upload only gps.bin (fileType=2) to FDS without touching record.bin or summary JSON",
    )
    pu.add_argument(
        "--allow-overwrite",
        action="store_true",
        help="Allow replacing an existing cloud workout record or non-empty gps.bin",
    )
    pu.add_argument("--yes", action="store_true", help="Skip interactive confirmation prompt")
    pu.add_argument("--execute", action="store_true", help="Actually send write requests")
    pu.set_defaults(func=_cmd_upload)

    pc = sub.add_parser(
        "clear-gps",
        help="Clear only the cloud gps.bin (fileType=2) by overwriting with 0 bytes (defaults to --dry-run)",
    )
    pc.add_argument("dir", type=Path, help="Segment dir containing summary.json")
    pc.add_argument("--session", type=Path, default=DEFAULT_SESSION)
    pc.add_argument("--yes", action="store_true", help="Skip interactive confirmation prompt")
    pc.add_argument("--execute", action="store_true", help="Actually overwrite cloud GPS with empty payload")
    pc.set_defaults(func=_cmd_clear_gps)

    return p


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
