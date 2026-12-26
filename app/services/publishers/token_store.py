from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import secrets
import tempfile
import threading
import time
from typing import Any

from app.schemas import (
    AccountCapabilities,
    AppError,
    SocialAccountStatus,
    SocialPlatform,
)
from app.services.publishers.base import SOCIAL_PLATFORMS, SocialPublisher


def _dpapi_protect(plaintext: bytes) -> bytes:
    """Encrypt bytes for the current Windows user via DPAPI."""
    class _DataBlob(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_byte)),
        ]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL

    buf = (ctypes.c_byte * len(plaintext)).from_buffer_copy(plaintext)
    in_blob = _DataBlob(len(plaintext), buf)
    out_blob = _DataBlob()
    if not crypt32.CryptProtectData(
        ctypes.byref(in_blob), None, None, None, None, 0x01, ctypes.byref(out_blob)
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(ciphertext: bytes) -> bytes:
    """Decrypt bytes protected by _dpapi_protect for the current Windows user."""
    class _DataBlob(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_byte)),
        ]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL

    buf = (ctypes.c_byte * len(ciphertext)).from_buffer_copy(ciphertext)
    in_blob = _DataBlob(len(ciphertext), buf)
    out_blob = _DataBlob()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, None, None, None, 0x01, ctypes.byref(out_blob)
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


class SocialTokenStore:
    """Thread-safe local OAuth token persistence and one-time CSRF state registry."""

    def __init__(self, secrets_dir: Path, state_ttl_sec: float = 600.0) -> None:
        self.secrets_dir = secrets_dir
        self.tokens_path = secrets_dir / "social_tokens.json"
        self._state_ttl_sec = state_ttl_sec
        self._lock = threading.RLock()
        self._states: dict[str, tuple[SocialPlatform, str, str | None, float]] = {}

    @staticmethod
    def _normalize_store_data(raw: dict[str, Any]) -> dict[str, Any]:
        """Migrate legacy v1 flat {platform: token_data} dicts softly into v2 accounts."""
        if raw.get("schemaVersion") == 2 and isinstance(raw.get("accounts"), dict):
            accounts = {
                str(aid): dict(entry)
                for aid, entry in raw["accounts"].items()
                if isinstance(entry, dict) and entry
            }
            return {"schemaVersion": 2, "accounts": accounts}

        accounts: dict[str, dict[str, Any]] = {}
        for platform in SOCIAL_PLATFORMS:
            legacy_entry = raw.get(platform)
            if isinstance(legacy_entry, dict) and legacy_entry:
                aid = f"{platform}_legacy"
                migrated = dict(legacy_entry)
                migrated.setdefault("account_id", aid)
                migrated.setdefault("platform", platform)
                accounts[aid] = migrated
        return {"schemaVersion": 2, "accounts": accounts}

    def _read_all(self) -> dict[str, Any]:
        if not self.tokens_path.is_file():
            return {"schemaVersion": 2, "accounts": {}}
        raw = json.loads(self.tokens_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {"schemaVersion": 2, "accounts": {}}
        if raw.get("enc") == "dpapi" and isinstance(raw.get("data"), str):
            ciphertext = base64.b64decode(raw["data"].encode("ascii"))
            plaintext = _dpapi_unprotect(ciphertext)
            decoded = json.loads(plaintext.decode("utf-8"))
            return (
                self._normalize_store_data(decoded)
                if isinstance(decoded, dict)
                else {"schemaVersion": 2, "accounts": {}}
            )
        return self._normalize_store_data(raw)

    def _write_all_atomic(self, data: dict[str, dict[str, Any]]) -> None:
        self.secrets_dir.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            plaintext = json.dumps(data, indent=2).encode("utf-8")
            envelope = {
                "v": 1,
                "enc": "dpapi",
                "data": base64.b64encode(_dpapi_protect(plaintext)).decode("ascii"),
            }
            payload = json.dumps(envelope, indent=2)
        else:
            os.chmod(self.secrets_dir, 0o700)
            payload = json.dumps(data, indent=2)
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.secrets_dir,
                suffix=".tmp",
                delete=False,
            ) as tmp:
                tmp.write(payload)
                tmp.flush()
                tmp_path = tmp.name
            if os.name != "nt":
                os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, self.tokens_path)
        except Exception:
            if tmp_path and os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise

    def save_account(
        self,
        platform: SocialPlatform,
        token_data: dict[str, Any],
        *,
        label: str | None = None,
        account_id: str | None = None,
    ) -> str:
        with self._lock:
            data = self._read_all()
            accounts: dict[str, dict[str, Any]] = data["accounts"]
            aid = account_id or f"{platform}_{secrets.token_hex(4)}"
            entry = dict(token_data)
            entry["account_id"] = aid
            entry["platform"] = platform
            clean_label = label.strip() if isinstance(label, str) and label.strip() else None
            if clean_label:
                entry["label"] = clean_label
            accounts[aid] = entry
            self._write_all_atomic(data)
            return aid

    def get_account(self, account_id: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self._read_all()["accounts"].get(account_id)
            return dict(entry) if isinstance(entry, dict) else None

    def delete_account(self, account_id: str) -> bool:
        with self._lock:
            data = self._read_all()
            accounts = data["accounts"]
            if account_id not in accounts:
                return False
            del accounts[account_id]
            self._write_all_atomic(data)
            return True

    def save_tokens(
        self, platform: SocialPlatform, token_data: dict[str, Any]
    ) -> None:
        self.save_account(platform, token_data, account_id=f"{platform}_legacy")

    def get_tokens(self, platform: SocialPlatform) -> dict[str, Any] | None:
        with self._lock:
            accounts = self._read_all()["accounts"]
            legacy_id = f"{platform}_legacy"
            if legacy_id in accounts and isinstance(accounts[legacy_id], dict):
                return dict(accounts[legacy_id])
            for entry in accounts.values():
                if isinstance(entry, dict) and entry.get("platform") == platform:
                    return dict(entry)
            return None

    def delete_tokens(self, platform: SocialPlatform) -> None:
        with self._lock:
            data = self._read_all()
            accounts = data["accounts"]
            to_delete = [
                aid
                for aid, entry in accounts.items()
                if isinstance(entry, dict) and entry.get("platform") == platform
            ]
            if to_delete:
                for aid in to_delete:
                    del accounts[aid]
                self._write_all_atomic(data)

    def list_statuses(
        self, publishers: dict[SocialPlatform, SocialPublisher]
    ) -> list[SocialAccountStatus]:
        with self._lock:
            accounts = self._read_all()["accounts"]
            statuses: list[SocialAccountStatus] = []
            for platform in SOCIAL_PLATFORMS:
                pub = publishers.get(platform)
                caps = (
                    pub.capabilities()
                    if pub is not None
                    else AccountCapabilities(
                        supports_direct_public=False,
                        supports_draft=False,
                        notes="",
                    )
                )
                matched = [
                    (aid, entry)
                    for aid, entry in accounts.items()
                    if isinstance(entry, dict) and entry.get("platform") == platform
                ]
                if not matched:
                    statuses.append(
                        SocialAccountStatus(
                            account_id=None,
                            platform=platform,
                            connected=False,
                            account_name=None,
                            label=None,
                            expires_at=None,
                            capabilities=caps,
                        )
                    )
                    continue

                for aid, entry in matched:
                    account_name = entry.get("account_name") or entry.get("accountName")
                    expires_at = entry.get("expires_at") or entry.get("expiresAt")
                    label = entry.get("label")
                    statuses.append(
                        SocialAccountStatus(
                            account_id=aid,
                            platform=platform,
                            connected=True,
                            account_name=str(account_name) if account_name else None,
                            label=str(label) if label else None,
                            expires_at=str(expires_at) if expires_at else None,
                            capabilities=caps,
                        )
                    )
            return statuses

    def issue_state(
        self,
        platform: SocialPlatform,
        redirect_uri: str,
        label: str | None = None,
    ) -> str:
        with self._lock:
            now = time.monotonic()
            expired = [k for k, (_, _, _, exp) in self._states.items() if exp < now]
            for key in expired:
                del self._states[key]
            state = secrets.token_urlsafe(24)
            clean_label = label.strip() if isinstance(label, str) and label.strip() else None
            self._states[state] = (
                platform,
                redirect_uri,
                clean_label,
                now + self._state_ttl_sec,
            )
            return state

    def consume_state_with_meta(
        self, state: str | None, platform: SocialPlatform
    ) -> tuple[str, str | None]:
        with self._lock:
            if not state:
                raise AppError(400, "INVALID_OAUTH_STATE", "Missing OAuth state.")
            entry = self._states.pop(state, None)
            if entry is None:
                raise AppError(
                    400, "INVALID_OAUTH_STATE", "Invalid or already-used OAuth state."
                )
            stored_platform, redirect_uri, label, expires_at = entry
            if stored_platform != platform:
                raise AppError(
                    400, "INVALID_OAUTH_STATE", "OAuth state does not match platform."
                )
            if time.monotonic() > expires_at:
                raise AppError(400, "INVALID_OAUTH_STATE", "OAuth state has expired.")
            return redirect_uri, label

    def consume_state(self, state: str | None, platform: SocialPlatform) -> str:
        redirect_uri, _ = self.consume_state_with_meta(state, platform)
        return redirect_uri
