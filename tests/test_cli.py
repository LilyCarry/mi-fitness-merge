"""Offline CLI tests for patch-gps and clear-gps dry-run behavior."""

import io
import json
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mifit.cli import main
from mifit.gps_binary import GpsPoint, encode_gps, parse_header, parse_points


class CliOfflineTest(unittest.TestCase):
    def test_patch_gps_and_clear_gps_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            watch_dir = root / "watch"
            phone_dir = root / "phone"
            out_dir = root / "patched"
            watch_dir.mkdir()
            phone_dir.mkdir()

            watch_ts = 1_750_000_000
            phone_ts = watch_ts + 1
            summary = {
                "sid": "dev_watch_01",
                "key": "outdoor_running",
                "time": watch_ts,
                "category": "running",
                "zone_offset": 28800,
                "zone_name": "Asia/Shanghai",
                "value": json.dumps(
                    {
                        "proto_type": 22,
                        "sport_type": 1,
                        "timezone": 32,
                        "start_time": watch_ts,
                        "duration": 60,
                        "distance": 200,
                    }
                ),
            }
            (watch_dir / "summary.json").write_text(json.dumps(summary), encoding="utf-8")

            pts = [
                GpsPoint(
                    time_sec=phone_ts + i,
                    longitude=113.50 + i * 0.00002,
                    latitude=34.70 + i * 0.00001,
                    accuracy=4.0,
                    speed_mps=3.2,
                    gps_source=2,
                )
                for i in range(10)
            ]
            src_gps = encode_gps(
                pts,
                time_sec=phone_ts,
                tz_in_15min=32,
                sport_type=22,
                version=2,
                data_valid=b"\xfc",
            )
            (phone_dir / "gps.bin").write_bytes(src_gps)

            buf = io.StringIO()
            with redirect_stdout(buf):
                main(["patch-gps", str(watch_dir), "--gps-from", str(phone_dir), "--out", str(out_dir)])
            report = json.loads(buf.getvalue())
            self.assertEqual(watch_ts, report["target_time"])
            self.assertEqual(10, report["point_count"])
            self.assertTrue(report["payload_identical"])

            patched_gps = (out_dir / "gps.bin").read_bytes()
            self.assertEqual(len(src_gps), len(patched_gps))
            self.assertEqual(struct.pack("<I", watch_ts), patched_gps[:4])
            self.assertEqual(src_gps[7:], patched_gps[7:])
            hdr = parse_header(patched_gps)
            assert hdr is not None
            self.assertEqual(watch_ts, hdr.time_sec)
            self.assertEqual(10, len(parse_points(patched_gps, enforce_time_window=False)))

            buf_clear = io.StringIO()
            with redirect_stdout(buf_clear):
                main(["clear-gps", str(out_dir)])
            clear_out = buf_clear.getvalue()
            self.assertIn("=== Clear GPS Plan ===", clear_out)
            self.assertIn("DRY RUN only", clear_out)
            self.assertIn("dev_watch_01", clear_out)

            # Empty 0-byte gps.bin should inspect cleanly
            (out_dir / "gps.bin").write_bytes(b"")
            buf_inspect = io.StringIO()
            with redirect_stdout(buf_inspect):
                main(["inspect", str(out_dir)])
            self.assertIn("GPS: empty (0 bytes, cleared)", buf_inspect.getvalue())

            # Non-overlapping GPS timestamps should fail unless --force-time-mismatch
            old_dir = root / "old_phone"
            old_dir.mkdir()
            old_pts = [
                GpsPoint(
                    time_sec=watch_ts - 86_400 + i,
                    longitude=113.50,
                    latitude=34.70,
                    accuracy=4.0,
                    speed_mps=3.2,
                    gps_source=2,
                )
                for i in range(5)
            ]
            old_gps = encode_gps(
                old_pts,
                time_sec=watch_ts - 86_400,
                tz_in_15min=32,
                sport_type=22,
                version=2,
                data_valid=b"\xfc",
            )
            (old_dir / "gps.bin").write_bytes(old_gps)
            with self.assertRaises(ValueError):
                main(["patch-gps", str(watch_dir), "--gps-from", str(old_dir), "--out", str(root / "bad_out")])
            buf_force = io.StringIO()
            with redirect_stdout(buf_force):
                main(
                    [
                        "patch-gps",
                        str(watch_dir),
                        "--gps-from",
                        str(old_dir),
                        "--out",
                        str(root / "forced_out"),
                        "--force-time-mismatch",
                    ]
                )
            self.assertEqual(5, json.loads(buf_force.getvalue())["point_count"])


if __name__ == "__main__":
    unittest.main()
