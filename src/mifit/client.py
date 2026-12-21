# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Carry
"""Mi Fitness CN cloud HTTP client (read-only + explicitly gated write methods)."""

from __future__ import annotations

import json
import time
import warnings
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx

from .auth import MiSession
from .crypto import (
    FILE_TYPE_GPS,
    FILE_TYPE_RECORD,
    FdsAes,
    FdsKeys,
    MiCloudSigner,
)


class MiApiError(RuntimeError):
    """Cloud API error returned by hlth.io.mi.com."""

    def __init__(self, code: int | str | None, message: str) -> None:
        super().__init__(f"[{code}] {message}" if code is not None else message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class PresignedFdsMeta:
    url: str
    obj_name: str
    obj_key: str
    method: str
    expires_time: int | None
    server_key: str


class MiHealthClient:
    """Signed HTTP client for https://hlth.io.mi.com (classic app/v1 + healthapp lines)."""

    def __init__(
        self,
        session: MiSession,
        *,
        timeout: float = 30.0,
    ) -> None:
        self.session = session
        self.host = session.health_host()
        self._http = httpx.Client(timeout=timeout, follow_redirects=False)
        self._plain = httpx.Client(timeout=max(timeout, 60.0), follow_redirects=True)

    def close(self) -> None:
        self._http.close()
        self._plain.close()

    def __enter__(self) -> "MiHealthClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def encrypted_post(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        sign_path: str | None = None,
    ) -> dict[str, Any]:
        plaintext = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        enc = MiCloudSigner.build_encrypted_request(
            path=sign_path or path,
            ssecurity_b64=self.session.ssecurity_b64,
            plaintext=plaintext,
        )
        form = urlencode(
            {
                "_nonce": enc.nonce,
                "data": enc.data,
                "rc4_hash__": enc.rc4_hash,
                "signature": enc.signature,
            }
        )
        resp = self._http.post(
            f"https://{self.host}{path}",
            content=form,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": self.session.user_agent,
                "Cookie": self.session.cookie_header(),
            },
        )
        if resp.status_code != 200:
            hint = ""
            if resp.status_code in (401, 403):
                hint = " (check session expiry and local system clock / NTP)"
            raise MiApiError(resp.status_code, f"HTTP {resp.status_code} on {path}{hint}")
        raw = MiCloudSigner.decrypt_response(enc.signed_nonce, resp.text.strip())
        data = json.loads(raw.decode("utf-8"))
        code = data.get("code")
        if code not in (None, 0, "0"):
            msg = str(data.get("message") or data.get("msg") or data.get("desc") or "API error")
            if "sign" in msg.lower() or "auth" in msg.lower() or str(code) in ("401", "403"):
                msg += " (check session expiry and local system clock / NTP)"
            raise MiApiError(code, msg)
        return data

    # --- Read-only methods -------------------------------------------------

    def get_sport_records_by_time(
        self,
        start_time: int,
        end_time: int,
        *,
        limit: int = 50,
        max_pages: int = 50,
    ) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        next_key: str | None = None
        seen: set[str] = set()
        truncated = False
        for page_idx in range(max_pages):
            payload: dict[str, Any] = {
                "start_time": int(start_time),
                "end_time": int(end_time),
                "limit": int(limit),
            }
            if next_key:
                payload["next_key"] = next_key
            res = self.encrypted_post("/app/v1/data/get_sport_records_by_time", payload)
            result = res.get("result") or {}
            chunk = result.get("sport_records") or []
            if isinstance(chunk, list):
                records.extend(item for item in chunk if isinstance(item, dict))
            if not result.get("has_more"):
                break
            cand = result.get("next_key")
            if not cand:
                break
            cand_s = str(cand)
            if cand_s in seen:
                raise MiApiError("LOOP", "Repeated next_key cursor detected")
            seen.add(cand_s)
            next_key = cand_s
            if page_idx == max_pages - 1:
                truncated = True
        if truncated:
            warnings.warn(
                f"get_sport_records_by_time hit max_pages={max_pages}; results may be truncated",
                RuntimeWarning,
                stacklevel=2,
            )
        return records

    def gen_download_url(self, sid: str, time_sec: int, suffix: str) -> PresignedFdsMeta:
        payload = {
            "did": sid,
            "items": [{"timestamp": int(time_sec), "suffix": suffix}],
        }
        res = self.encrypted_post(
            "/healthapp/service/gen_download_url",
            payload,
            sign_path="/service/gen_download_url",
        )
        return self._extract_fds_meta(res, FdsKeys.server_key(suffix, time_sec), "gen_download_url")

    def download_fds(self, meta: PresignedFdsMeta) -> bytes:
        resp = self._plain.get(meta.url)
        resp.raise_for_status()
        if not resp.text.strip():
            raise MiApiError("EMPTY", f"Empty FDS response for {meta.server_key}")
        return FdsAes.decrypt_base64_ciphertext(meta.obj_key, resp.text)

    def download_sport_file(
        self,
        sid: str,
        time_sec: int,
        tz_in_15min: int,
        proto_type: int,
        file_type: int,
    ) -> bytes:
        suffix = FdsKeys.suffix_for_sport_file(sid, time_sec, tz_in_15min, proto_type, file_type)
        meta = self.gen_download_url(sid, time_sec, suffix)
        return self.download_fds(meta)

    def download_sport_record(
        self, sid: str, time_sec: int, tz_in_15min: int, proto_type: int
    ) -> bytes:
        return self.download_sport_file(sid, time_sec, tz_in_15min, proto_type, FILE_TYPE_RECORD)

    def download_sport_gps(
        self, sid: str, time_sec: int, tz_in_15min: int, proto_type: int
    ) -> bytes:
        return self.download_sport_file(sid, time_sec, tz_in_15min, proto_type, FILE_TYPE_GPS)

    # --- Write methods (caller must gate behind explicit user action) -------

    def gen_upload_url(self, sid: str, time_sec: int, suffix: str) -> PresignedFdsMeta:
        payload = {
            "did": sid,
            "items": [{"timestamp": int(time_sec), "suffix": suffix}],
        }
        res = self.encrypted_post(
            "/healthapp/service/gen_upload_url",
            payload,
            sign_path="/service/gen_upload_url",
        )
        return self._extract_fds_meta(res, FdsKeys.server_key(suffix, time_sec), "gen_upload_url")

    def upload_fds(self, meta: PresignedFdsMeta, plaintext: bytes) -> int:
        # FDS presigned upload wire format: JSON-quoted URL-safe base64 string, no Content-Type.
        quoted_body = FdsAes.encrypt_for_fds_upload(meta.obj_key, plaintext)
        resp = self._plain.request(
            meta.method.upper(),
            meta.url,
            content=quoted_body.encode("utf-8"),
        )
        resp.raise_for_status()
        return resp.status_code

    def upload_sport_file(
        self,
        sid: str,
        time_sec: int,
        tz_in_15min: int,
        proto_type: int,
        file_type: int,
        plaintext: bytes,
    ) -> PresignedFdsMeta:
        suffix = FdsKeys.suffix_for_sport_file(sid, time_sec, tz_in_15min, proto_type, file_type)
        meta = self.gen_upload_url(sid, time_sec, suffix)
        self.upload_fds(meta, plaintext)
        return meta

    def upload_sport_records(self, sport_records: list[dict[str, Any]]) -> bool:
        phone_id = self.session.device_id or "xiaomiwear_app_manually"
        payload = {
            "phone_id": phone_id,
            "sport_records": sport_records,
        }
        res = self.encrypted_post("/app/v1/data/up_sport_records", payload)
        result = res.get("result") or {}
        return bool(result.get("result", True))

    @staticmethod
    def _extract_fds_meta(
        res: dict[str, Any], server_key: str, label: str
    ) -> PresignedFdsMeta:
        result = res.get("result")
        if not isinstance(result, dict):
            raise MiApiError("BAD_RESP", f"{label}: missing result dict")
        entry = result.get(server_key)
        if not isinstance(entry, dict):
            raise MiApiError("NOT_FOUND", f"{label}: no entry for {server_key}")
        url = entry.get("url")
        obj_key = entry.get("obj_key")
        if not url or not obj_key:
            raise MiApiError("BAD_RESP", f"{label}: missing url or obj_key")
        url_s = str(url)
        parsed = urlparse(url_s)
        if parsed.scheme != "https" or not parsed.hostname:
            raise MiApiError("BAD_URL", f"{label}: presigned URL must use https")
        method = str(entry.get("method") or "PUT").upper()
        if method not in ("GET", "PUT"):
            raise MiApiError("BAD_METHOD", f"{label}: unsupported presigned HTTP method {method!r}")
        expires_time = entry.get("expires_time")
        if expires_time is not None and int(expires_time) < int(time.time()):
            raise MiApiError("EXPIRED", f"{label}: presigned URL already expired")
        return PresignedFdsMeta(
            url=url_s,
            obj_name=str(entry.get("obj_name") or ""),
            obj_key=str(obj_key),
            method=method,
            expires_time=expires_time,
            server_key=server_key,
        )
