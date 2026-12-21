"""Ported from better-mi-fitness-sync FdsKeysTest.kt and FdsAesQuotedBodyTest.kt."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mifit.crypto import (
    DATA_TYPE_SPORT,
    FILE_TYPE_GPS,
    FdsAes,
    FdsKeys,
    b64url_nopad_encode,
)


class FdsKeysAndAesTest(unittest.TestCase):
    def test_gen_data_type_byte_sport_gps_proto22(self) -> None:
        self.assertEqual(
            218,
            FdsKeys.gen_data_type_byte(
                data_type=DATA_TYPE_SPORT,
                sport_type=22,
                file_type=FILE_TYPE_GPS,
            ),
        )

    def test_gps_key_bytes_matches_outdoor_running_fixture(self) -> None:
        b = FdsKeys.gps_data_id_key_bytes(1_784_279_686, 28, 22)
        self.assertEqual(bytes([0x86, 0xF2, 0x59, 0x6A, 28, 0xDA]), b)

    def test_suffix_is_stable_and_url_safe_nopad(self) -> None:
        suffix = FdsKeys.suffix_for_gps("xiaomiwear_app", 1_784_279_686, 28, 22)
        parts = suffix.split("_")
        self.assertEqual(2, len(parts))
        for part in parts:
            self.assertFalse(any(c in part for c in "=+/" ))
        self.assertTrue(FdsKeys.server_key(suffix, 1_784_279_686).endswith("_1784279686"))

    def test_healthkit_10_byte_key_material_for_millis(self) -> None:
        b = FdsKeys.sport_data_id_key_bytes(1_784_279_686_000, 32, 22, FILE_TYPE_GPS)
        self.assertEqual(10, len(b))

    def test_round_trip_aes_cbc_pkcs7(self) -> None:
        key = bytes([(i * 17) & 0xFF for i in range(16)])
        plain = b"mi-fitness-fds-gps-test-payload"
        cipher = FdsAes.encrypt(key, plain)
        self.assertEqual(plain, FdsAes.decrypt(key, cipher))

    def test_object_key_url_safe_base64(self) -> None:
        raw = bytes(range(16))
        enc = b64url_nopad_encode(raw)
        self.assertEqual(raw, FdsAes.decode_object_key(enc))

    def test_plain_and_json_quoted_body_roundtrip(self) -> None:
        key = bytes([(i * 7 + 3) & 0xFF for i in range(16)])
        obj_key = b64url_nopad_encode(key)
        plain = b"strength record bytes"
        body = FdsAes.encrypt_to_base64(obj_key, plain)
        quoted = FdsAes.encrypt_for_fds_upload(obj_key, plain)
        self.assertEqual(f'"{body}"', quoted)
        self.assertEqual(plain, FdsAes.decrypt_base64_ciphertext(obj_key, body))
        self.assertEqual(plain, FdsAes.decrypt_base64_ciphertext(obj_key, quoted))


if __name__ == "__main__":
    unittest.main()
