"""Ported from better-mi-fitness-sync SportGpsBinaryTest.kt & ClassicGpsTest.kt + encode roundtrip."""

import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mifit.gps_binary import GpsPoint, encode_gps, parse_header, parse_points


class SportGpsBinaryTest(unittest.TestCase):
    start = 1_700_000_000

    def _hdr(self, version: int, flags: int = 0xFF, start: int | None = None, tz: int = 0) -> bytes:
        s = self.start if start is None else start
        return struct.pack("<IbBBB", s, tz, version, 22, 0) + bytes([flags])

    def _fix(self, second: int, lon: float = 12.5, lat: float = 45.5) -> bytes:
        return struct.pack("<Iff", self.start + second, lon, lat)

    def _v2(self, second: int) -> bytes:
        return self._fix(second) + struct.pack("<fBB", 3.5, 0x53, 0x02)  # 3.7 m/s, src=3

    def test_classic_v1_header_and_points(self) -> None:
        start = 1_784_279_686
        blob = struct.pack("<IbBBB", start, 28, 1, 22, 0) + bytes([0xE0])
        blob += struct.pack("<Iff", start + 10, 106.8, -6.2)
        h = parse_header(blob)
        self.assertIsNotNone(h)
        assert h is not None
        self.assertEqual(start, h.time_sec)
        self.assertEqual(1, h.version)
        self.assertEqual(22, h.sport_type)
        pts = parse_points(blob)
        self.assertEqual(1, len(pts))
        self.assertTrue(106.7 <= pts[0].longitude <= 106.9)
        self.assertTrue(-6.3 <= pts[0].latitude <= -6.1)

    def test_all_flags_on_v2_preserve_every_timestamp_and_gaps(self) -> None:
        seconds = [s for s in range(40) if s not in range(17, 21)]
        blob = self._hdr(2) + b"".join(self._v2(s) for s in seconds)
        pts = parse_points(blob)
        self.assertEqual([self.start + s for s in seconds], [p.time_sec for p in pts])
        for p in pts:
            self.assertEqual(12.5, p.longitude)
            self.assertEqual(45.5, p.latitude)
            self.assertEqual(3.5, p.accuracy)
            self.assertAlmostEqual(3.7, p.speed_mps or 0.0, places=5)
            self.assertEqual(3, p.gps_source)
            self.assertIsNone(p.altitude)
            self.assertIsNone(p.hdop)

    def test_disabled_fields_still_occupy_space(self) -> None:
        pts = parse_points(self._hdr(2, 0xE4) + self._v2(0) + self._v2(1))
        self.assertEqual(2, len(pts))
        self.assertIsNone(pts[-1].accuracy)
        self.assertIsNone(pts[-1].speed_mps)
        self.assertEqual(3, pts[-1].gps_source)
        full = self._v2(0) + struct.pack("<ff", -5.0, 1.5)
        v3 = parse_points(self._hdr(3, 0xE3) + full)[0]
        self.assertEqual(-5.0, v3.altitude)
        self.assertEqual(1.5, v3.hdop)

    def test_counted_v1_and_malformed_bodies(self) -> None:
        data = self._hdr(1) + struct.pack("<I", 2) + self._fix(1) + self._fix(2)
        self.assertEqual(2, len(parse_points(data)))
        self.assertEqual([], parse_points(self._hdr(1) + struct.pack("<I", 3) + self._fix(0)))
        self.assertEqual(1, len(parse_points(self._hdr(2) + self._v2(0) + bytes([1]))))
        self.assertEqual(1, len(parse_points(self._hdr(1) + self._fix(1) + self._fix(2)[:7])))
        self.assertEqual(2, len(parse_points(data + bytes([1, 2, 3]))))
        self.assertEqual(1, len(parse_points(self._hdr(1) + struct.pack("<I", 2) + self._fix(1) + self._fix(2)[:5])))
        self.assertEqual([], parse_points(self._hdr(2, 0xC0) + self._v2(0)))
        self.assertEqual([], parse_points(self._hdr(2)))

    def test_encode_decode_byte_exact_roundtrip_v1_v2_v3(self) -> None:
        pts = [
            GpsPoint(self.start + 0, 113.5, 34.7, accuracy=4.0, speed_mps=3.2, gps_source=3, altitude=105.5, hdop=0.9),
            GpsPoint(self.start + 1, 113.5001, 34.7001, accuracy=3.5, speed_mps=3.5, gps_source=3, altitude=106.0, hdop=0.8),
        ]
        for ver in (1, 2, 3):
            blob = encode_gps(pts, time_sec=self.start, tz_in_15min=32, sport_type=22, version=ver)
            decoded = parse_points(blob)
            self.assertEqual(2, len(decoded))
            reencoded = encode_gps(decoded, time_sec=self.start, tz_in_15min=32, sport_type=22, version=ver)
            self.assertEqual(blob, reencoded, f"version {ver} roundtrip mismatch")


if __name__ == "__main__":
    unittest.main()
