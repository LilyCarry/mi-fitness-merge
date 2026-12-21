"""Unit tests for QR login polling, header/direct-STS token handling, and safe diagnostics."""

import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mifit.auth import AuthError, MiSession, QrLoginResult, complete_qr_login, poll_qr_login

LP_URL = "https://c3.lp.account.xiaomi.com/lp/s?ticket=test"


def _prefix_json(obj: dict) -> str:
    return "&&&START&&&" + json.dumps(obj)


class QrAuthTest(unittest.TestCase):
    def test_poll_qr_pass_token_in_json(self) -> None:
        events: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text=_prefix_json({"code": 0, "userId": 123456, "passToken": "SECRET_PT_JSON"}),
            )

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            res = poll_qr_login(
                LP_URL,
                device_id="wb_test1",
                client=client,
                timeout_sec=5,
                on_poll_event=events.append,
            )

        self.assertEqual("123456", res.user_id)
        self.assertEqual("SECRET_PT_JSON", res.pass_token)
        self.assertEqual("wb_test1", res.device_id)
        joined = "\n".join(events)
        self.assertNotIn("SECRET_PT_JSON", joined)
        self.assertNotIn("123456", joined)
        self.assertIn("keys=", joined)

    def test_poll_qr_pass_token_in_set_cookie(self) -> None:
        events: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text=_prefix_json({"code": 0, "userId": "998877"}),
                headers=[
                    ("set-cookie", "passToken=SECRET_PT_COOKIE; Path=/; HttpOnly"),
                    ("set-cookie", "cUserId=SECRET_CUID; Path=/"),
                ],
            )

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            res = poll_qr_login(
                LP_URL,
                device_id="wb_test2",
                client=client,
                timeout_sec=5,
                on_poll_event=events.append,
            )

        self.assertEqual("998877", res.user_id)
        self.assertEqual("SECRET_PT_COOKIE", res.pass_token)
        self.assertEqual("SECRET_CUID", res.c_user_id)
        joined = "\n".join(events)
        self.assertNotIn("SECRET_PT_COOKIE", joined)
        self.assertNotIn("SECRET_CUID", joined)
        self.assertNotIn("998877", joined)
        self.assertIn("cookie_names=['cUserId', 'passToken']", joined)

    def test_poll_qr_direct_sts_and_complete(self) -> None:
        events: list[str] = []
        ssec = base64.b64encode(b"0123456789abcdef").decode()
        loc = "https://sts-hlth.io.mi.com/healthapp/sts?ticket=SECRET_LOC"

        def lp_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text=_prefix_json(
                    {
                        "code": 0,
                        "userId": "556677",
                        "ssecurity": ssec,
                        "location": loc,
                    }
                ),
            )

        with httpx.Client(transport=httpx.MockTransport(lp_handler)) as client:
            res = poll_qr_login(
                LP_URL,
                device_id="wb_test3",
                client=client,
                timeout_sec=5,
                on_poll_event=events.append,
            )

        self.assertEqual("", res.pass_token)
        self.assertEqual(ssec, res.ssecurity_b64)
        self.assertEqual(loc, res.location)
        joined = "\n".join(events)
        self.assertNotIn(ssec, joined)
        self.assertNotIn("SECRET_LOC", joined)
        self.assertNotIn("556677", joined)

        real_client = httpx.Client

        def sts_handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual("sts-hlth.io.mi.com", request.url.host)
            return httpx.Response(
                200,
                text="ok",
                headers=[
                    ("set-cookie", "serviceToken=SECRET_SVC; Path=/"),
                    ("set-cookie", "cUserId=CUID_1; Path=/"),
                ],
            )

        with patch(
            "mifit.auth.httpx.Client",
            side_effect=lambda **kw: real_client(transport=httpx.MockTransport(sts_handler), **kw),
        ):
            session = complete_qr_login(res, region="cn")

        self.assertEqual("556677", session.user_id)
        self.assertEqual("SECRET_SVC", session.service_token)
        self.assertEqual(ssec, session.ssecurity_b64)
        self.assertEqual("CUID_1", session.c_user_id)
        self.assertEqual("wb_test3", session.device_id)

    def test_poll_qr_tolerates_read_timeout(self) -> None:
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            if calls["n"] == 1:
                raise httpx.ReadTimeout("idle timeout")
            return httpx.Response(
                200,
                text=_prefix_json({"code": 0, "userId": "42", "passToken": "PT_OK"}),
            )

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            res = poll_qr_login(LP_URL, client=client, timeout_sec=5)

        self.assertEqual(2, calls["n"])
        self.assertEqual("42", res.user_id)
        self.assertEqual("PT_OK", res.pass_token)

    def test_complete_qr_rejects_empty_result(self) -> None:
        with self.assertRaises(RuntimeError):
            complete_qr_login(QrLoginResult(user_id="1"))

    def test_session_region_validation_and_persistence(self) -> None:
        with self.assertRaises(AuthError):
            MiSession(
                user_id="1",
                pass_token="SECRET_PT",
                ssecurity_b64="AAAA",
                service_token="SECRET_ST",
                region="evil.example#",
            )

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "session.json"
            s = MiSession(
                user_id="1",
                pass_token="SECRET_PT",
                ssecurity_b64="AAAA",
                service_token="SECRET_ST",
                region="cn",
            )
            s.save(p)
            loaded = MiSession.load(p)
            self.assertEqual("", loaded.pass_token)
            self.assertEqual("hlth.io.mi.com", loaded.health_host())

            s.save(p, include_pass_token=True)
            loaded_full = MiSession.load(p)
            self.assertEqual("SECRET_PT", loaded_full.pass_token)

            raw = json.loads(p.read_text(encoding="utf-8"))
            raw["unknown_future_field"] = 123
            p.write_text(json.dumps(raw), encoding="utf-8")
            loaded_tolerated = MiSession.load(p)
            self.assertEqual("1", loaded_tolerated.user_id)


if __name__ == "__main__":
    unittest.main()
