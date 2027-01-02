"""The settings that can be changed in the web UI while everything runs, and their API: /api/settings."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Literal, Optional, get_args

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .auth import Password


ATTACHMENT_MB, MOST_ATTACHMENT_MB = 100, 2000  # of a file in a chat: unless somebody changes it, and at most


class Preferences:
    """What the settings are now. ``auth`` ("user:password") and ``auto_unload`` are what .env says: a password there
    can't be changed here, and the other one counts until it is changed here. ``file`` None: nothing is stored."""

    def __init__(self, file: Optional[Path] = None, auth: str = "", auto_unload: bool = True):
        self.file = file
        self.default_auto_unload = auto_unload
        self.env_password = Password.from_auth(auth) if auth else None
        self._lock = threading.Lock()
        self._stored: dict[str, Any] = {}
        if file is not None and file.exists():
            try:
                self._stored = json.loads(file.read_text(encoding="utf-8"))
                self.own_password = self._read_password()
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
                # Going on without it could mean going on without the password.
                raise SystemExit(f"{file} can't be read ({e}). Correct it, or delete it to start with the default settings.") from e
        else:
            self.own_password = None

    def _read_password(self) -> Optional[Password]:
        stored = self._stored.get("password")
        return Password(bytes.fromhex(stored["salt"]), bytes.fromhex(stored["scrypt"])) if stored else None

    @property
    def password(self) -> Optional[Password]:
        return self.env_password or self.own_password

    @property
    def auto_unload(self) -> bool:
        return bool(self._stored.get("auto_unload", self.default_auto_unload))

    @property
    def attachment_mb(self) -> int:
        """How large a file can be that goes with a message to a model. The services get it with each request."""
        return int(self._stored.get("attachment_mb") or ATTACHMENT_MB)

    @property
    def keys(self) -> dict[str, str]:
        """The keys of other providers of models (see providers.py)."""
        return self._stored.get("keys") or {}

    def change(self, auto_unload: Optional[bool] = None, password: Optional[str] = None, keys: Optional[dict[str, str]] = None, attachment_mb: Optional[int] = None) -> None:
        """None leaves a setting as it is. An empty password or key takes it away."""
        with self._lock:
            stored, own = dict(self._stored), self.own_password
            if auto_unload is not None:
                stored["auto_unload"] = auto_unload
            if attachment_mb is not None:
                stored["attachment_mb"] = attachment_mb
            if password is not None:
                own = Password.new(password) if password else None
                stored["password"] = {"salt": own.salt.hex(), "scrypt": own.digest.hex()} if own else None
            if keys:
                stored["keys"] = {k: v for k, v in (self.keys | keys).items() if v}
            self._save(stored)
            self._stored, self.own_password = stored, own

    def _save(self, stored: dict[str, Any]) -> None:
        if self.file is None:
            return
        self.file.parent.mkdir(parents=True, exist_ok=True)
        new = self.file.with_name(self.file.name + ".new")
        with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(stored, f, indent=2)
        os.replace(new, self.file)


ProviderId = Literal["anthropic", "openrouter"]


class Current(BaseModel):
    auto_unload: bool = Field(description="Unload the other services' models before a service uses the GPU")
    attachment_mb: int = Field(description="How large a file can be that is attached to a message, in MB")
    password: bool = Field(description="Whether a password is needed")
    password_from_env: bool = Field(description="The password is AUTH in .env, and can only be changed there")
    keys: dict[str, bool] = Field(description="Whether there is a key for each of the other providers of models")


class Change(BaseModel):
    auto_unload: Optional[bool] = None
    attachment_mb: Optional[int] = Field(None, ge=1, le=MOST_ATTACHMENT_MB, description="How large a file can be that is attached to a message in any chat, in MB")
    password: Optional[str] = Field(None, max_length=200, description="The new password; empty for none")
    keys: Optional[dict[ProviderId, str]] = Field(None, description="API keys to set; empty to remove. They are never shown again")


def add_settings_routes(app: FastAPI, preferences: Preferences) -> None:
    @app.get("/api/settings", tags=["AI Studio"], summary="The settings")
    def settings() -> Current:
        return Current(auto_unload=preferences.auto_unload, attachment_mb=preferences.attachment_mb, password=preferences.password is not None,
                       password_from_env=preferences.env_password is not None,
                       keys={name: bool(preferences.keys.get(name)) for name in get_args(ProviderId)})

    @app.patch("/api/settings", tags=["AI Studio"], summary="Change settings. What you leave out stays as it is")
    def change_settings(change: Change, request: Request, response: Response) -> Current:
        password = change.password
        if password is not None:
            if preferences.env_password is not None:
                raise HTTPException(409, "The password is set by AUTH in the .env file. Change it there.")
            password = password.strip()
            if not password.isprintable():
                raise HTTPException(422, "The password has characters that can't be typed")
        keys = {name: key.strip() for name, key in (change.keys or {}).items()}
        if any(len(key) > 500 or not key.isascii() or " " in key or not key.isprintable() for key in keys.values()):
            raise HTTPException(422, "That isn't an API key")
        try:
            preferences.change(change.auto_unload, password, keys, change.attachment_mb)
        except OSError as e:
            raise HTTPException(500, f"The settings can't be stored: {e}") from e
        if password:  # whoever sets it stays signed in
            response.headers["Set-Cookie"] = preferences.password.session_cookie(request.scope)
        return settings()
