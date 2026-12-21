# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Carry
"""Xiaomi Account QR-code login & session persistence (CN region hlth.io.mi.com).

Never logs or prints passToken, ssecurity, or serviceToken.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import tempfile
import time
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

import httpx

ACCOUNT_HOST = "account.xiaomi.com"
LOGIN_PATH = "/pass/serviceLogin"
QR_URL_PATH = "/longPolling/loginUrl"
HEALTH_SID = "miothealth"
HEALTH_STS_CALLBACK = "https://sts-hlth.io.mi.com/healthapp/sts"
ALLOWED_SUFFIXES = ("xiaomi.com", "io.mi.com")
ALLOWED_REGIONS = frozenset({"", "cn", "de", "i2", "ru", "sg", "us"})

# Interoperability defaults (overridable via environment variables).
AUTH_KEY = os.environ.get("MIFIT_AUTH_KEY", "rwelJuWBFJxmbMKD")
DEFAULT_USER_AGENT = os.environ.get(
    "MIFIT_USER_AGENT",
    "Dalvik/2.1.0 (Linux; U; Android 14; Xiaomi) APP/xiaomi.wearable APPV/3.62.0",
)


class AuthError(RuntimeError):
    """Authentication or session exchange failure."""


def _is_allowed_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme != "https" or parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").lower()
    return any(host == suffix or host.endswith("." + suffix) for suffix in ALLOWED_SUFFIXES)


def _parse_login_body(text: str) -> dict:
    prefix = "&&&START&&&"
    if text.startswith(prefix):
        text = text[len(prefix) :]
    return json.loads(text)


def _parse_set_cookies(headers: httpx.Headers) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for sc in headers.get_list("set-cookie"):
        kv = sc.split(";", 1)[0]
        if "=" in kv:
            k, v = kv.split("=", 1)
            cookies[k.strip()] = v.strip()
    return cookies


@dataclass
class QrLoginResult:
    user_id: str
    pass_token: str = ""
    ssecurity_b64: str = ""
    location: str = ""
    c_user_id: str = ""
    device_id: str = ""


def mask_id(user_id: str) -> str:
    if len(user_id) <= 4:
        return "*" * len(user_id)
    return user_id[:3] + "*" * (len(user_id) - 5) + user_id[-2:]


@dataclass
class MiSession:
    user_id: str
    pass_token: str
    ssecurity_b64: str
    service_token: str
    c_user_id: str = ""
    device_id: str = ""
    region: str = "cn"
    user_agent: str = DEFAULT_USER_AGENT
    updated_at: int = 0

    def __post_init__(self) -> None:
        r = (self.region or "cn").strip().lower()
        if r not in ALLOWED_REGIONS:
            raise AuthError(f"Unsupported or invalid region: {self.region!r}")
        self.region = r or "cn"

    def health_host(self) -> str:
        r = (self.region or "cn").strip().lower()
        if r not in ALLOWED_REGIONS:
            raise AuthError(f"Unsupported or invalid region: {self.region!r}")
        if r in ("", "cn"):
            return "hlth.io.mi.com"
        return f"{r}.hlth.io.mi.com"

    def cookie_header(self) -> str:
        identity = f"cUserId={self.c_user_id}" if self.c_user_id else f"userId={self.user_id}"
        parts = [
            f"serviceToken={self.service_token}",
            identity,
            f"PassportDeviceId={self.device_id}",
            "locale=zh_CN",
            f"auth_key={AUTH_KEY}",
        ]
        return "; ".join(parts)

    def save(self, path: Path, *, include_pass_token: bool = False) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = asdict(self)
        if not include_pass_token:
            data["pass_token"] = ""
        payload = json.dumps(data, ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(prefix=".session_", suffix=".tmp", dir=str(path.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(payload)
            if os.name != "nt":
                os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, path)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    @classmethod
    def load(cls, path: Path) -> "MiSession":
        if not path.is_file():
            raise AuthError(f"Session file not found: {path}")
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise AuthError("Session file must contain a JSON object")
        allowed_keys = {f.name for f in fields(cls)}
        filtered = {k: v for k, v in raw.items() if k in allowed_keys}
        return cls(**filtered)


def exchange_pass_token(
    user_id: str,
    pass_token: str,
    *,
    region: str = "cn",
    device_id: str | None = None,
    user_agent: str = DEFAULT_USER_AGENT,
    timeout: float = 20.0,
) -> MiSession:
    """Exchange userId + passToken for ssecurity and STS serviceToken cookies."""
    did = device_id or ("wb_" + secrets.token_hex(8))
    with httpx.Client(
        timeout=timeout,
        follow_redirects=False,
        headers={"User-Agent": user_agent},
    ) as client:
        resp = client.get(
            f"https://{ACCOUNT_HOST}{LOGIN_PATH}",
            params={"_json": "true", "sid": HEALTH_SID},
            headers={"Cookie": f"userId={user_id}; passToken={pass_token}"},
        )
        resp.raise_for_status()
        payload = _parse_login_body(resp.text)

        code = payload.get("code")
        ssecurity_b64 = payload.get("ssecurity")
        location = payload.get("location")
        if code not in (0, "0", None) and not ssecurity_b64:
            raise AuthError(f"serviceLogin failed: {payload.get('desc') or code}")
        if not ssecurity_b64 or not location:
            raise AuthError("serviceLogin response missing ssecurity or location")
        if not _is_allowed_url(str(location)):
            raise AuthError("STS redirect URL is outside allowed Xiaomi domains")

        # Validate base64 shape without logging the secret
        base64.b64decode(ssecurity_b64)

        sts_resp = client.get(str(location))
        sts_resp.raise_for_status()
        cookies = _parse_set_cookies(sts_resp.headers)

        service_token = cookies.get("serviceToken")
        if not service_token:
            raise AuthError("STS callback did not return serviceToken cookie")

        return MiSession(
            user_id=str(payload.get("userId") or user_id),
            pass_token=str(payload.get("passToken") or pass_token),
            ssecurity_b64=str(ssecurity_b64),
            service_token=service_token,
            c_user_id=cookies.get("cUserId", str(payload.get("cUserId") or "")),
            device_id=did,
            region=region,
            user_agent=user_agent,
            updated_at=int(time.time()),
        )


def start_qr_login(
    *,
    user_agent: str = DEFAULT_USER_AGENT,
    device_id: str | None = None,
    client: httpx.Client | None = None,
    timeout: float = 15.0,
) -> dict:
    """Start Xiaomi QR long-polling login flow."""
    did = device_id or ("wb_" + secrets.token_hex(8))
    params = {
        "_qrsize": "480",
        "qs": f"?sid={HEALTH_SID}&_json=true",
        "callback": HEALTH_STS_CALLBACK,
        "_hasLogo": "false",
        "sid": HEALTH_SID,
        "serviceParam": "",
        "_locale": "zh_CN",
        "_dc": str(int(time.time() * 1000)),
    }

    def _do_start(c: httpx.Client) -> dict:
        c.cookies.set("deviceId", did, domain=".xiaomi.com", path="/")
        resp = c.get(f"https://{ACCOUNT_HOST}{QR_URL_PATH}", params=params)
        resp.raise_for_status()
        return _parse_login_body(resp.text)

    if client is not None:
        payload = _do_start(client)
    else:
        with httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            headers={"User-Agent": user_agent},
        ) as own_client:
            payload = _do_start(own_client)

    login_url = payload.get("loginUrl")
    lp = payload.get("lp")
    if not login_url or not lp:
        raise AuthError("Failed to obtain loginUrl / lp from Xiaomi")
    if not _is_allowed_url(str(lp)):
        raise AuthError("Polling URL is outside allowed Xiaomi domains")
    return {
        "login_url": str(login_url),
        "lp": str(lp),
        "qr_url": str(payload.get("qr") or ""),
        "device_id": did,
        "expires_in": int(payload.get("timeout") or 300),
        "tips": str(payload.get("qrTips") or "").strip()
        or "用小米手机「设置 -> 小米账号」右上角扫一扫，或米家 / 小米商城 App 扫码",
    }


def poll_qr_login(
    lp_url: str,
    *,
    user_agent: str = DEFAULT_USER_AGENT,
    device_id: str = "",
    client: httpx.Client | None = None,
    timeout_sec: int = 180,
    on_poll_event: Callable[[str], None] | None = None,
) -> QrLoginResult:
    """Long-poll until user approves QR scan; supports JSON or Set-Cookie passToken and direct STS."""
    if not _is_allowed_url(lp_url):
        raise AuthError("Polling URL is outside allowed Xiaomi domains")
    deadline = time.monotonic() + timeout_sec

    def _emit(msg: str) -> None:
        if on_poll_event is not None:
            on_poll_event(msg)

    def _poll_loop(c: httpx.Client) -> QrLoginResult:
        while time.monotonic() < deadline:
            try:
                resp = c.get(lp_url)
            except httpx.ReadTimeout:
                continue
            except httpx.HTTPError as exc:
                _emit(f"poll transport error: {type(exc).__name__}")
                time.sleep(2.0)
                continue

            cookies = _parse_set_cookies(resp.headers)
            try:
                payload = _parse_login_body(resp.text)
            except ValueError:
                _emit(f"poll non-JSON status={resp.status_code} body_len={len(resp.text)}")
                time.sleep(1.5)
                continue

            code = payload.get("code")
            _emit(
                f"poll status={resp.status_code} code={code} "
                f"keys={sorted(payload.keys())} cookie_names={sorted(cookies.keys())}"
            )

            has_direct_sts = bool(payload.get("ssecurity") and payload.get("location"))
            if code in (0, "0") or has_direct_sts:
                user_id = str(payload.get("userId") or cookies.get("userId") or "")
                pass_token = str(
                    payload.get("passToken")
                    or cookies.get("passToken")
                    or resp.headers.get("passToken")
                    or resp.headers.get("re-pass-token")
                    or ""
                )
                ssecurity_b64 = str(payload.get("ssecurity") or "")
                location = str(payload.get("location") or "")
                c_user_id = str(payload.get("cUserId") or cookies.get("cUserId") or "")
                if user_id and (pass_token or (ssecurity_b64 and location)):
                    return QrLoginResult(
                        user_id=user_id,
                        pass_token=pass_token,
                        ssecurity_b64=ssecurity_b64,
                        location=location,
                        c_user_id=c_user_id,
                        device_id=device_id,
                    )

            if code in (70016, "70016", 87001, "87001", None):
                time.sleep(1.0)
                continue
            raise AuthError(f"QR login failed or expired (code={code})")
        raise AuthError("QR login timed out before approval")

    if client is not None:
        return _poll_loop(client)
    with httpx.Client(
        timeout=httpx.Timeout(connect=10.0, read=45.0, write=10.0, pool=10.0),
        follow_redirects=False,
        headers={"User-Agent": user_agent},
    ) as own_client:
        return _poll_loop(own_client)


def complete_qr_login(
    qr_result: QrLoginResult,
    *,
    region: str = "cn",
    user_agent: str = DEFAULT_USER_AGENT,
    timeout: float = 20.0,
) -> MiSession:
    """Finish QR login using passToken exchange or direct ssecurity+STS location."""
    if qr_result.pass_token:
        return exchange_pass_token(
            qr_result.user_id,
            qr_result.pass_token,
            region=region,
            device_id=qr_result.device_id or None,
            user_agent=user_agent,
            timeout=timeout,
        )
    if qr_result.ssecurity_b64 and qr_result.location:
        if not _is_allowed_url(qr_result.location):
            raise AuthError("STS redirect URL is outside allowed Xiaomi domains")
        base64.b64decode(qr_result.ssecurity_b64)
        with httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            headers={"User-Agent": user_agent},
        ) as client:
            sts_resp = client.get(qr_result.location)
            sts_resp.raise_for_status()
            cookies = _parse_set_cookies(sts_resp.headers)
        service_token = cookies.get("serviceToken")
        if not service_token:
            raise AuthError("STS callback did not return serviceToken cookie")
        return MiSession(
            user_id=qr_result.user_id,
            pass_token="",
            ssecurity_b64=qr_result.ssecurity_b64,
            service_token=service_token,
            c_user_id=cookies.get("cUserId", qr_result.c_user_id),
            device_id=qr_result.device_id or ("wb_" + secrets.token_hex(8)),
            region=region,
            user_agent=user_agent,
            updated_at=int(time.time()),
        )
    raise AuthError("QR login response lacked both passToken and ssecurity/location")
