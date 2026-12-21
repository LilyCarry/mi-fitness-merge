"""Ported from SportRecordGeneralTest.kt & SportRecordIndoorTest.kt + lossless encode roundtrip."""

import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mifit.record_binary import (
    TimedValue,
    encode_record_file,
    parse_record_file,
    parse_second_samples,
)


def _hdr(start: int, proto: int, version: int, validity: bytes) -> bytes:
    return struct.pack("<IbBBB", start, 4, version, proto, 0) + validity


def _seg(
    samples: list[bytes],
    seg_start: int,
    pause_len: int = 0,
    it_len: int = 0,
    count: int | None = None,
) -> bytes:
    c = len(samples) if count is None else count
    return bytes(pause_len) + struct.pack("<II", c, seg_start) + bytes(it_len) + b"".join(samples)


def _tv(*pairs: tuple[int, float]) -> list[TimedValue]:
    return [TimedValue(t, v) for t, v in pairs]


class SportRecordBinaryTest(unittest.TestCase):
    start = 1_794_838_080

    def test_elliptical_calorie_first(self) -> None:
        data = _hdr(self.start, 11, 3, bytes([0xFF, 0xF0])) + _seg(
            [bytes([0x13, 100, 60]), bytes([0x23, 101, 61])],
            self.start,
            it_len=1,
        )
        s = parse_second_samples(data)
        self.assertIsNotNone(s)
        assert s is not None
        self.assertEqual(_tv((self.start, 100.0), (self.start + 1, 101.0)), s.heart_rate)
        self.assertEqual(_tv((self.start, 1.0), (self.start + 1, 2.0)), s.calorie_ticks)
        parsed = parse_record_file(data)
        assert parsed is not None
        self.assertEqual(data, encode_record_file(parsed))

    def test_outdoor_sport_pause_initial_and_gap(self) -> None:
        data = (
            _hdr(self.start, 1, 2, bytes([0xFF, 0xFF]))
            + _seg([bytes([0x10, 120, 0, 0]), bytes([0x00, 121, 0, 0])], self.start, pause_len=4, it_len=1)
            + _seg([bytes([0x20, 110, 0, 0])], self.start + 900, pause_len=4, it_len=1)
        )
        s = parse_second_samples(data)
        assert s is not None
        self.assertEqual(_tv((self.start, 120.0), (self.start + 1, 121.0), (self.start + 900, 110.0)), s.heart_rate)
        self.assertEqual(_tv((self.start, 1.0), (self.start + 1, 0.0), (self.start + 900, 2.0)), s.calorie_ticks)
        parsed = parse_record_file(data)
        assert parsed is not None
        self.assertEqual(data, encode_record_file(parsed))

    def test_yoga_one_dimension(self) -> None:
        data = _hdr(self.start, 12, 3, bytes([0xC0, 0])) + _seg([bytes([80, 0]), bytes([82, 1])], self.start)
        s = parse_second_samples(data)
        assert s is not None
        self.assertEqual(_tv((self.start, 80.0), (self.start + 1, 82.0)), s.heart_rate)
        self.assertEqual(_tv((self.start, 0.0), (self.start + 1, 1.0)), s.calorie_ticks)

    def test_indoor_run_v6(self) -> None:
        sample = lambda bpm: bytes([0x10, bpm]) + bytes(10)
        data = _hdr(self.start, 3, 6, bytes([0xFF] * 4)) + _seg([sample(140), sample(141)], self.start, it_len=5)
        s = parse_second_samples(data)
        assert s is not None
        self.assertEqual(_tv((self.start, 140.0), (self.start + 1, 141.0)), s.heart_rate)
        parsed = parse_record_file(data)
        assert parsed is not None
        self.assertEqual(data, encode_record_file(parsed))

    def test_triathlon_legs(self) -> None:
        swim = bytes([0, 3, 0xFF, 0xFF, 0xFF]) + _seg([bytes(36), bytes(36)], self.start)
        bike = bytes([1, 2, 0xFF, 0xFF]) + _seg(
            [bytes([0x10, 130, 0, 0]), bytes([0x00, 131, 0, 0])],
            self.start + 1800,
            pause_len=4,
            it_len=5,
        )
        data = _hdr(self.start, 17, 2, b"") + swim + bike
        s = parse_second_samples(data)
        assert s is not None
        self.assertEqual(_tv((self.start + 1800, 130.0), (self.start + 1801, 131.0)), s.heart_rate)
        self.assertEqual(_tv((self.start + 1800, 1.0), (self.start + 1801, 0.0)), s.calorie_ticks)

    def test_indoor_strength_v3_and_rejections(self) -> None:
        data = _hdr(self.start, 8, 3, bytes([0xFF, 0xBB])) + _seg(
            [bytes([bpm, 0, 0, 0]) for bpm in (0, 0, 89, 111, 156, 130)],
            self.start,
            it_len=1,
        )
        s = parse_second_samples(data)
        assert s is not None
        self.assertEqual(
            _tv((self.start + 2, 89.0), (self.start + 3, 111.0), (self.start + 4, 156.0), (self.start + 5, 130.0)),
            s.heart_rate,
        )
        # Trailing bytes rejected
        self.assertIsNone(parse_second_samples(data + b"\x01\x02"))
        # Backwards segment rejected
        bad = _hdr(self.start, 8, 3, bytes([0xFF, 0xBB])) + _seg(
            [bytes([100, 0, 0, 0]), bytes([101, 0, 0, 0])], self.start, it_len=1
        ) + _seg([bytes([90, 0, 0, 0])], self.start + 1, it_len=1)
        self.assertIsNone(parse_second_samples(bad))
        # Unsupported version rejected
        self.assertIsNone(parse_second_samples(_hdr(self.start, 8, 7, bytes([0xFF, 0xBB])) + _seg([bytes([100, 0, 0, 0])], self.start, it_len=1)))

    def test_long_workout_keeps_every_second(self) -> None:
        bpm = [90 + i % 60 for i in range(5057)]
        data = _hdr(self.start, 8, 3, bytes([0xFF, 0xBB])) + _seg(
            [bytes([b, 0, 0, 0]) for b in bpm], self.start, it_len=1
        )
        s = parse_second_samples(data)
        assert s is not None
        self.assertEqual(5057, len(s.heart_rate))


if __name__ == "__main__":
    unittest.main()
