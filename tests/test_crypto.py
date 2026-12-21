"""Ported from better-mi-fitness-sync CryptoParityTest.kt."""

import base64
import hashlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mifit.crypto import (
    MiCloudSigner,
    SkippedRC4,
    compute_signed_nonce,
    generate_nonce,
    hash_password,
)


class CryptoParityTest(unittest.TestCase):
    ssecurity = base64.b64encode(b"test-ssecurity-16b").decode("ascii")
    nonce = base64.b64encode(b"12bytesnonce").decode("ascii")
    expected_signed_nonce = "1pBrTAq6mHpeOnEOvny8EWXI5Qdep3FZlr5fllYk5K0="
    expected_rc4 = "/qsdcUhDyVUee+M="
    expected_sha1 = "SYg7NOWg9IIk3WIw9HHp3Bvb6vU="
    expected_sha256 = "nf5vFdGrc6+Jhzk5T9Iv1yoD2wGDRYLyS7Lhxmx6rq4="
    expected_md5_hex = "5F4DCC3B5AA765D61D8327DEB882CF99"

    def test_signed_nonce_matches_go_output(self) -> None:
        self.assertEqual(
            self.expected_signed_nonce,
            compute_signed_nonce(self.ssecurity, self.nonce),
        )

    def test_rc4_encrypt_with_skip_matches_go_output(self) -> None:
        key = base64.b64decode(self.expected_signed_nonce)
        encrypted = SkippedRC4(key).process(b"hello world")
        self.assertEqual(self.expected_rc4, base64.b64encode(encrypted).decode("ascii"))

    def test_sha1_matches_go_output(self) -> None:
        self.assertEqual(
            self.expected_sha1,
            base64.b64encode(hashlib.sha1(b"test input").digest()).decode("ascii"),
        )

    def test_sha256_matches_go_output(self) -> None:
        self.assertEqual(
            self.expected_sha256,
            base64.b64encode(hashlib.sha256(b"test input").digest()).decode("ascii"),
        )

    def test_md5_hex_matches_go_output(self) -> None:
        self.assertEqual(self.expected_md5_hex, hash_password("password"))

    def test_encrypt_then_decrypt_is_identity(self) -> None:
        plaintext = '{"key":"heart_rate","limit":50}'
        req = MiCloudSigner.build_encrypted_request(
            path="/app/v1/data/get_latest_fitness_data",
            ssecurity_b64=self.ssecurity,
            plaintext=plaintext,
        )
        decrypted = MiCloudSigner.decrypt_response(req.signed_nonce, req.data)
        self.assertEqual(plaintext, decrypted.decode("utf-8"))

    def test_nonce_is_12_bytes_base64(self) -> None:
        decoded = base64.b64decode(generate_nonce())
        self.assertEqual(12, len(decoded))


if __name__ == "__main__":
    unittest.main()
