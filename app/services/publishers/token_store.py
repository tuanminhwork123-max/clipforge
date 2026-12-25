from __future__ import annotations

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


class SocialTokenStore:
    """Thread-safe local OAuth token persistence and one-time CSRF state registry."""

    def __init__(self, secrets_dir: Path, state_ttl_sec: float = 600.0) -> None:
        self.secrets_dir = secrets_dir
        self.tokens_path = secrets_dir / "social_tokens.json"
        self._state_ttl_sec = state_ttl_sec
        self._lock = threading.RLock()
        self._states: dict[str, tuple[SocialPlatform, str, float]] = {}

    def _read_all(self) -> dict[str, dict[str, Any]]:
        if not self.tokens_path.is_file():
            return {}
        raw = json.loads(self.tokens_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}

    def _write_all_atomic(self, data: dict[str, dict[str, Any]]) -> None:
        self.secrets_dir.mkdir(parents=True, exist_ok=True)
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
            os.replace(tmp_path, self.tokens_path)
        except Exception:
            if tmp_path and os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise

    def save_tokens(
        self, platform: SocialPlatform, token_data: dict[str, Any]
    ) -> None:
        with self._lock:
            data = self._read_all()
            data[platform] = dict(token_data)
            self._write_all_atomic(data)

    def get_tokens(self, platform: SocialPlatform) -> dict[str, Any] | None:
        with self._lock:
            entry = self._read_all().get(platform)
            return dict(entry) if isinstance(entry, dict) else None

    def delete_tokens(self, platform: SocialPlatform) -> None:
        with self._lock:
            data = self._read_all()
            if platform in data:
                del data[platform]
                self._write_all_atomic(data)

    def list_statuses(
        self, publishers: dict[SocialPlatform, SocialPublisher]
    ) -> list[SocialAccountStatus]:
        with self._lock:
            data = self._read_all()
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
                entry = data.get(platform)
                connected = isinstance(entry, dict) and bool(entry)
                account_name = (
                    (entry.get("account_name") or entry.get("accountName"))
                    if connected
                    else None
                )
                expires_at = (
                    (entry.get("expires_at") or entry.get("expiresAt"))
                    if connected
                    else None
                )
                statuses.append(
                    SocialAccountStatus(
                        platform=platform,
                        connected=connected,
                        account_name=str(account_name) if account_name else None,
                        expires_at=str(expires_at) if expires_at else None,
                        capabilities=caps,
                    )
                )
            return statuses

    def issue_state(self, platform: SocialPlatform, redirect_uri: str) -> str:
        with self._lock:
            now = time.monotonic()
            expired = [k for k, (_, _, exp) in self._states.items() if exp < now]
            for key in expired:
                del self._states[key]
            state = secrets.token_urlsafe(24)
            self._states[state] = (platform, redirect_uri, now + self._state_ttl_sec)
            return state

    def consume_state(self, state: str | None, platform: SocialPlatform) -> str:
        with self._lock:
            if not state:
                raise AppError(400, "INVALID_OAUTH_STATE", "Missing OAuth state.")
            entry = self._states.pop(state, None)
            if entry is None:
                raise AppError(
                    400, "INVALID_OAUTH_STATE", "Invalid or already-used OAuth state."
                )
            stored_platform, redirect_uri, expires_at = entry
            if stored_platform != platform:
                raise AppError(
                    400, "INVALID_OAUTH_STATE", "OAuth state does not match platform."
                )
            if time.monotonic() > expires_at:
                raise AppError(400, "INVALID_OAUTH_STATE", "OAuth state has expired.")
            return redirect_uri
