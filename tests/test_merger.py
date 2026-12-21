"""Tests for merging split outdoor running segments with a Bluetooth disconnect gap."""

import json
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mifit.gps_binary import GpsPoint, encode_gps, parse_points
from mifit.merger import WorkoutSegmentInput, extract_tz_in_15min, merge_workouts
from mifit.record_binary import parse_record_file, parse_second_samples


def _make_outdoor_proto1_v2_record(file_start: int, seg_start: int, hrs: list[int]) -> bytes:
    # proto=1, v2: validity FF FF, pause_initial=4B, it_summary=1B, sample=[calNib, hr, flags, distTick]
    hdr = struct.pack("<IbBBB", file_start, 32, 2, 1, 0) + bytes([0xFF, 0xFF])
    pause_init = struct.pack("<f", 95.0)
    samples = b"".join(bytes([0x10, bpm, 0, 3]) for bpm in hrs)
    return hdr + pause_init + struct.pack("<II", len(hrs), seg_start) + bytes([0]) + samples


class MergerTest(unittest.TestCase):
    def test_merge_two_split_outdoor_segments_with_gap(self) -> None:
        t1 = 1_750_000_000
        t2 = t1 + 120  # 60s workout + 60s BT disconnect gap

        hrs1 = [130 + (i % 10) for i in range(60)]
        hrs2 = [150 + (i % 10) for i in range(40)]

        gps1 = [
            GpsPoint(t1 + i, 113.50 + i * 0.00002, 34.70 + i * 0.00001, accuracy=3.5, speed_mps=3.0, gps_source=3, altitude=100.0, hdop=1.0)
            for i in range(60)
        ]
        # Duplicate timestamp at boundary + continued points after gap
        gps2 = [gps1[-1]] + [
            GpsPoint(t2 + i, 113.51 + i * 0.00002, 34.71 + i * 0.00001, accuracy=4.0, speed_mps=3.2, gps_source=3, altitude=102.0, hdop=1.1)
            for i in range(40)
        ]

        seg1 = WorkoutSegmentInput(
            record_json={
                "sid": "dev_band_10",
                "key": "outdoor_running",
                "time": t1,
                "category": "running",
                "zone_offset": 28800,
                "zone_name": "Asia/Shanghai",
                "value": json.dumps(
                    {
                        "proto_type": 1,
                        "sport_type": 1,
                        "start_time": t1,
                        "end_time": t1 + 60,
                        "duration": 60,
                        "distance": 180,
                        "calories": 25,
                        "steps": 170,
                        "avg_hrm": 135,
                        "max_hrm": 140,
                        "min_hrm": 130,
                        "avg_pace": 333,
                        "avg_speed": 10.8,
                        "avg_cadence": 170,
                        "avg_stride": 100,
                        "max_pace": 380,
                        "min_pace": 310,
                        "rise_height": 12.4,
                        "fall_height": 8.1,
                        "max_height": 110.5,
                        "min_height": 95.0,
                        "avg_height": 100.0,
                        "hrm_aerobic_duration": 45,
                        "hrm_anaerobic_duration": 15,
                        "three_pace_zone_duration": 50,
                        "four_pace_zone_duration": 10,
                        "timezone": 32,
                    }
                ),
            },
            gps_bin=encode_gps(gps1, time_sec=t1, tz_in_15min=32, sport_type=1, version=3),
            record_bin=_make_outdoor_proto1_v2_record(t1, t1, hrs1),
        )
        seg2 = WorkoutSegmentInput(
            record_json={
                "sid": "dev_band_10",
                "key": "outdoor_running",
                "time": t2,
                "category": "running",
                "zone_offset": 28800,
                "zone_name": "Asia/Shanghai",
                "value": json.dumps(
                    {
                        "proto_type": 1,
                        "sport_type": 1,
                        "start_time": t2,
                        "end_time": t2 + 40,
                        "duration": 40,
                        "distance": 130,
                        "calories": 18,
                        "steps": 115,
                        "avg_hrm": 155,
                        "max_hrm": 160,
                        "min_hrm": 150,
                        "avg_pace": 308,
                        "avg_speed": 11.7,
                        "avg_cadence": 172,
                        "avg_stride": 110,
                        "max_pace": 350,
                        "min_pace": 285,
                        "rise_height": 7.6,
                        "fall_height": 11.9,
                        "max_height": 118.2,
                        "min_height": 92.4,
                        "avg_height": 105.0,
                        "hrm_aerobic_duration": 20,
                        "hrm_anaerobic_duration": 20,
                        "three_pace_zone_duration": 15,
                        "four_pace_zone_duration": 25,
                        "timezone": 32,
                    }
                ),
            },
            gps_bin=encode_gps(gps2, time_sec=t2, tz_in_15min=32, sport_type=1, version=3),
            record_bin=_make_outdoor_proto1_v2_record(t2, t2, hrs2),
        )

        # Pass out-of-order to verify sorting
        res = merge_workouts([seg2, seg1])
        merged_val = json.loads(res.summary_record["value"])
        self.assertEqual(t1, res.summary_record["time"])
        self.assertEqual(t2 + 40, merged_val["end_time"])
        self.assertEqual(100, merged_val["duration"])
        self.assertEqual(310, merged_val["distance"])
        self.assertEqual(43, merged_val["calories"])
        self.assertEqual(285, merged_val["steps"])
        self.assertAlmostEqual(11.16, merged_val["avg_speed"], places=2)
        self.assertEqual(159, merged_val["max_hrm"])
        self.assertEqual(130, merged_val["min_hrm"])
        self.assertEqual(32, res.report["tz_in_15min"])
        self.assertAlmostEqual(20.0, merged_val["rise_height"], places=2)
        self.assertAlmostEqual(20.0, merged_val["fall_height"], places=2)
        self.assertEqual(65, merged_val["hrm_aerobic_duration"])
        self.assertEqual(35, merged_val["hrm_anaerobic_duration"])
        self.assertEqual(65, merged_val["three_pace_zone_duration"])
        self.assertEqual(35, merged_val["four_pace_zone_duration"])
        self.assertEqual(380, merged_val["max_pace"])
        self.assertEqual(285, merged_val["min_pace"])
        self.assertAlmostEqual(118.2, merged_val["max_height"], places=2)
        self.assertAlmostEqual(92.4, merged_val["min_height"], places=2)
        self.assertAlmostEqual(102.0, merged_val["avg_height"], places=2)
        self.assertEqual(104, merged_val["avg_stride"])

        # Verify GPS deduplication and gap preservation
        assert res.gps_bin is not None
        decoded_gps = parse_points(res.gps_bin, enforce_time_window=False)
        self.assertEqual(100, len(decoded_gps))
        self.assertEqual(1, res.report["gps"]["duplicates_removed"])
        self.assertEqual(1, len(res.report["gps"]["gaps"]))
        self.assertEqual(61, res.report["gps"]["gaps"][0]["gap_sec"])

        # Verify RECORD binary preserves 2 segments + real pause gap + all 100 HR samples
        assert res.record_bin is not None
        parsed_rec = parse_record_file(res.record_bin)
        self.assertIsNotNone(parsed_rec)
        assert parsed_rec is not None
        self.assertEqual(2, len(parsed_rec.segments))
        samples = parse_second_samples(res.record_bin)
        assert samples is not None
        self.assertEqual(100, len(samples.heart_rate))
        self.assertEqual(t1, samples.heart_rate[0].time_sec)
        self.assertEqual(t2, samples.heart_rate[60].time_sec)

    def test_extract_tz_in_15min_precedence(self) -> None:
        meta = {"zone_offset": 28800}
        self.assertEqual(36, extract_tz_in_15min(meta, {"timezone": 36, "time_zone": 20, "tz_in_15min": 16}))
        self.assertEqual(20, extract_tz_in_15min(meta, {"time_zone": 20, "tz_in_15min": 16}))
        self.assertEqual(16, extract_tz_in_15min(meta, {"tz_in_15min": 16}))
        self.assertEqual(32, extract_tz_in_15min(meta, {}))

    def test_rejects_mismatched_sid(self) -> None:
        s1 = WorkoutSegmentInput(record_json={"sid": "a", "time": 100, "value": '{"proto_type":1}'})
        s2 = WorkoutSegmentInput(record_json={"sid": "b", "time": 200, "value": '{"proto_type":1}'})
        with self.assertRaises(ValueError):
            merge_workouts([s1, s2])

    def test_rejects_anti_cheat_flagged_segment(self) -> None:
        s1 = WorkoutSegmentInput(
            record_json={
                "sid": "a",
                "time": 100,
                "cheat_info": json.dumps({"v": "1", "items": [{"id": 210, "score": 0.8}]}),
                "value": '{"proto_type":22}',
            }
        )
        s2 = WorkoutSegmentInput(
            record_json={"sid": "a", "time": 200, "value": '{"proto_type":22}'}
        )
        with self.assertRaises(ValueError):
            merge_workouts([s1, s2])


if __name__ == "__main__":
    unittest.main()
