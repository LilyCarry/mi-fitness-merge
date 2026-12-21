"""Mi Cloud request signing, SkippedRC4, FDS key derivation, and AES-128-CBC."""

from __future__ import annotations

import base64
import hashlib
import os
import struct
import time
from dataclasses import dataclass

from Crypto.Cipher import AES

RC4_DROP_BYTES = 1024
FDS_AES_IV = b"1234567887654321"

FILE_TYPE_RECORD = 0
FILE_TYPE_REPORT = 1
FILE_TYPE_GPS = 2
FILE_TYPE_RECOVER_RATE = 3

DATA_TYPE_SPORT = 1


def b64url_nopad_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    cleaned = text.strip()
    pad = (-len(cleaned)) % 4
    return base64.urlsafe_b64decode(cleaned + ("=" * pad))


class SkippedRC4:
    """RC4 stream cipher discarding the first 1024 keystream bytes (Xiaomi variant)."""

    def __init__(self, key: bytes, drop: int = RC4_DROP_BYTES) -> None:
        if not key:
            raise ValueError("RC4 key must be non-empty")
        state = list(range(256))
        j = 0
        key_len = len(key)
        for k in range(256):
            j = (j + state[k] + key[k % key_len]) & 0xFF
            state[k], state[j] = state[j], state[k]
        self._state = state
        self._i = 0
        self._j = 0
        for _ in range(drop):
            self._next_byte()

    def _next_byte(self) -> int:
        s = self._state
        self._i = (self._i + 1) & 0xFF
        self._j = (self._j + s[self._i]) & 0xFF
        s[self._i], s[self._j] = s[self._j], s[self._i]
        return s[(s[self._i] + s[self._j]) & 0xFF]

    def process(self, data: bytes) -> bytes:
        out = bytearray(len(data))
        for idx, b in enumerate(data):
            out[idx] = b ^ self._next_byte()
        return bytes(out)


def generate_nonce(now_sec: float | None = None) -> str:
    """8 random bytes + big-endian uint32(unix_sec // 60), standard base64."""
    ts = int(time.time() if now_sec is None else now_sec)
    raw = os.urandom(8) + struct.pack(">I", ts // 60)
    return base64.b64encode(raw).decode("ascii")


def compute_signed_nonce(ssecurity_b64: str, nonce_b64: str) -> str:
    ssec = base64.b64decode(ssecurity_b64)
    nonce = base64.b64decode(nonce_b64)
    return base64.b64encode(hashlib.sha256(ssec + nonce).digest()).decode("ascii")


def _rc4_with_signed_nonce(signed_nonce_b64: str, payload: bytes) -> bytes:
    key = base64.b64decode(signed_nonce_b64)
    return SkippedRC4(key).process(payload)


def hash_password(password: str) -> str:
    return hashlib.md5(password.encode("utf-8")).hexdigest().upper()


@dataclass(frozen=True)
class EncryptedRequest:
    nonce: str
    data: str
    rc4_hash: str
    signature: str
    signed_nonce: str


class MiCloudSigner:
    """Builds signed & RC4-encrypted form fields matching Mi Fitness Android/Go/Kotlin."""

    @staticmethod
    def build_encrypted_request(
        path: str,
        ssecurity_b64: str,
        plaintext: str,
        *,
        method: str = "POST",
        nonce_b64: str | None = None,
    ) -> EncryptedRequest:
        m = method.upper()
        nonce = nonce_b64 or generate_nonce()
        signed_nonce = compute_signed_nonce(ssecurity_b64, nonce)

        pre_hash_input = f"{m}&{path}&data={plaintext}&{signed_nonce}"
        rc4_hash_plain = base64.b64encode(
            hashlib.sha1(pre_hash_input.encode("utf-8")).digest()
        ).decode("ascii")
        rc4_hash_enc = base64.b64encode(
            _rc4_with_signed_nonce(signed_nonce, rc4_hash_plain.encode("utf-8"))
        ).decode("ascii")

        enc_data = base64.b64encode(
            _rc4_with_signed_nonce(signed_nonce, plaintext.encode("utf-8"))
        ).decode("ascii")

        sig_input = f"{m}&{path}&data={enc_data}&rc4_hash__={rc4_hash_enc}&{signed_nonce}"
        sig = base64.b64encode(
            hashlib.sha1(sig_input.encode("utf-8")).digest()
        ).decode("ascii")

        return EncryptedRequest(
            nonce=nonce,
            data=enc_data,
            rc4_hash=rc4_hash_enc,
            signature=sig,
            signed_nonce=signed_nonce,
        )

    @staticmethod
    def decrypt_response(signed_nonce_b64: str, response_b64: str) -> bytes:
        ciphertext = base64.b64decode(response_b64.strip())
        return _rc4_with_signed_nonce(signed_nonce_b64, ciphertext)


class FdsKeys:
    """FDS object key material and suffix derivation."""

    @staticmethod
    def gen_data_type_byte(
        data_type: int,
        sport_type: int = 0,
        daily_type: int = 0,
        file_type: int = 0,
    ) -> int:
        return ((data_type << 7) + (sport_type << 2) + (daily_type << 2) + file_type) & 0xFF

    @staticmethod
    def data_id_key_bytes(time_sec: int, tz_in_15min: int, data_type_byte: int) -> bytes:
        if len(str(abs(int(time_sec)))) >= 13:
            return struct.pack(
                "<QbB", int(time_sec), _to_i8(tz_in_15min), data_type_byte & 0xFF
            )
        return struct.pack(
            "<IbB", int(time_sec) & 0xFFFFFFFF, _to_i8(tz_in_15min), data_type_byte & 0xFF
        )

    @classmethod
    def sport_data_id_key_bytes(
        cls, time_sec: int, tz_in_15min: int, proto_type: int, file_type: int
    ) -> bytes:
        type_byte = cls.gen_data_type_byte(
            data_type=DATA_TYPE_SPORT,
            sport_type=proto_type,
            daily_type=0,
            file_type=file_type,
        )
        return cls.data_id_key_bytes(time_sec, tz_in_15min, type_byte)

    @classmethod
    def gps_data_id_key_bytes(
        cls, time_sec: int, tz_in_15min: int, proto_type: int
    ) -> bytes:
        return cls.sport_data_id_key_bytes(time_sec, tz_in_15min, proto_type, FILE_TYPE_GPS)

    @staticmethod
    def suffix(sid: str, data_id_key: bytes) -> str:
        left = b64url_nopad_encode(data_id_key)
        right = b64url_nopad_encode(hashlib.sha1(sid.encode("utf-8")).digest())
        return f"{left}_{right}"

    @classmethod
    def suffix_for_sport_file(
        cls,
        sid: str,
        time_sec: int,
        tz_in_15min: int,
        proto_type: int,
        file_type: int,
    ) -> str:
        return cls.suffix(
            sid, cls.sport_data_id_key_bytes(time_sec, tz_in_15min, proto_type, file_type)
        )

    @classmethod
    def suffix_for_gps(
        cls, sid: str, time_sec: int, tz_in_15min: int, proto_type: int
    ) -> str:
        return cls.suffix_for_sport_file(sid, time_sec, tz_in_15min, proto_type, FILE_TYPE_GPS)

    @staticmethod
    def server_key(suffix: str, time_sec: int) -> str:
        return f"{suffix}_{int(time_sec)}"


def _to_i8(val: int) -> int:
    v = int(val) & 0xFF
    return v - 256 if v >= 128 else v


def pkcs7_pad(data: bytes, block_size: int = 16) -> bytes:
    pad = block_size - (len(data) % block_size)
    return data + bytes([pad]) * pad


def pkcs7_unpad(data: bytes, block_size: int = 16) -> bytes:
    if not data:
        return data
    if len(data) % block_size != 0:
        raise ValueError(f"PKCS7 data length {len(data)} is not a multiple of {block_size}")
    pad = data[-1]
    if not (1 <= pad <= block_size):
        raise ValueError(f"Invalid PKCS7 pad value: {pad}")
    if data[-pad:] != bytes([pad]) * pad:
        raise ValueError("Invalid PKCS7 padding bytes")
    return data[:-pad]


class FdsAes:
    """AES-128-CBC with PKCS7/PKCS5 padding and fixed 16-byte IV for FDS payloads."""

    @staticmethod
    def decode_object_key(object_key: str) -> bytes:
        key = b64url_decode(object_key)
        if len(key) != 16:
            raise ValueError(f"AES-128 key must be 16 bytes, got {len(key)}")
        return key

    @staticmethod
    def encrypt(key: bytes, plaintext: bytes, iv: bytes = FDS_AES_IV) -> bytes:
        if len(key) != 16:
            raise ValueError(f"AES-128 key must be 16 bytes, got {len(key)}")
        cipher = AES.new(key, AES.MODE_CBC, iv)
        return cipher.encrypt(pkcs7_pad(plaintext, 16))

    @staticmethod
    def decrypt(key: bytes, ciphertext: bytes, iv: bytes = FDS_AES_IV) -> bytes:
        if len(key) != 16:
            raise ValueError(f"AES-128 key must be 16 bytes, got {len(key)}")
        if not ciphertext or len(ciphertext) % 16 != 0:
            raise ValueError(f"Ciphertext length {len(ciphertext)} is not a positive multiple of 16")
        cipher = AES.new(key, AES.MODE_CBC, iv)
        return pkcs7_unpad(cipher.decrypt(ciphertext), 16)

    @classmethod
    def encrypt_to_base64(cls, object_key: str, plaintext: bytes) -> str:
        key = cls.decode_object_key(object_key)
        return b64url_nopad_encode(cls.encrypt(key, plaintext))

    @classmethod
    def encrypt_for_fds_upload(cls, object_key: str, plaintext: bytes) -> str:
        """Encrypt plaintext and wrap URL-safe base64 ciphertext as a JSON string literal."""
        b64 = cls.encrypt_to_base64(object_key, plaintext)
        return f'"{b64}"'

    @classmethod
    def decrypt_base64_ciphertext(cls, object_key: str, body: str) -> bytes:
        key = cls.decode_object_key(object_key)
        cleaned = body.strip()
        if len(cleaned) >= 2 and cleaned[0] == '"' and cleaned[-1] == '"':
            cleaned = cleaned[1:-1]
        return cls.decrypt(key, b64url_decode(cleaned))
