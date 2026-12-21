"""Unit tests for MiHealthClient FDS metadata validation."""

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mifit.client import MiApiError, MiHealthClient


class ClientMetaValidationTest(unittest.TestCase):
    def test_rejects_missing_exact_server_key(self) -> None:
        res = {
            "result": {
                "other_key": {
                    "url": "https://example.com/obj",
                    "obj_key": "AAAAAAAAAAAAAAAAAAAAAA",
                    "method": "PUT",
                }
            }
        }
        with self.assertRaises(MiApiError) as ctx:
            MiHealthClient._extract_fds_meta(res, "expected_key", "gen_upload_url")
        self.assertEqual("NOT_FOUND", ctx.exception.code)

    def test_rejects_non_https_url(self) -> None:
        res = {
            "result": {
                "k": {
                    "url": "http://example.com/obj",
                    "obj_key": "AAAAAAAAAAAAAAAAAAAAAA",
                    "method": "PUT",
                }
            }
        }
        with self.assertRaises(MiApiError) as ctx:
            MiHealthClient._extract_fds_meta(res, "k", "gen_upload_url")
        self.assertEqual("BAD_URL", ctx.exception.code)

    def test_rejects_unsupported_method(self) -> None:
        res = {
            "result": {
                "k": {
                    "url": "https://example.com/obj",
                    "obj_key": "AAAAAAAAAAAAAAAAAAAAAA",
                    "method": "DELETE",
                }
            }
        }
        with self.assertRaises(MiApiError) as ctx:
            MiHealthClient._extract_fds_meta(res, "k", "gen_upload_url")
        self.assertEqual("BAD_METHOD", ctx.exception.code)

    def test_rejects_expired_presigned_url(self) -> None:
        res = {
            "result": {
                "k": {
                    "url": "https://example.com/obj",
                    "obj_key": "AAAAAAAAAAAAAAAAAAAAAA",
                    "method": "PUT",
                    "expires_time": int(time.time()) - 60,
                }
            }
        }
        with self.assertRaises(MiApiError) as ctx:
            MiHealthClient._extract_fds_meta(res, "k", "gen_upload_url")
        self.assertEqual("EXPIRED", ctx.exception.code)


if __name__ == "__main__":
    unittest.main()
