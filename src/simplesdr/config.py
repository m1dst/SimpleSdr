"""Environment configuration (contracts/http-api.md, "Configuration contract")."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit


class ConfigError(ValueError):
    pass


_BITRATE = re.compile(r"^(32|48|64|80|96|112|128|160|192)k$")


@dataclass(frozen=True)
class Config:
    owrx_url: str = "http://host.docker.internal:8073"
    owrx_data_dir: Path = Path("/owrx/data")
    owrx_etc_dir: Path = Path("/owrx/etc")
    owrx_magic_key: str = field(default="", repr=False)  # secrets stay out of logs/tracebacks
    # OpenWebRX admin login, used to read all bookmarks when the data dir isn't mounted.
    owrx_admin_user: str = ""
    owrx_admin_password: str = field(default="", repr=False)
    port: int = 8080
    audio_bitrate: str = "96k"
    grace_seconds: float = 15.0
    log_level: str = "INFO"
    encoder_path: str = ""  # "" = auto (lame, then ffmpeg)
    # Tunables mostly useful for tests.
    connect_timeout: float = 10.0
    no_audio_timeout: float = 10.0
    profile_switch_interval: float = 5.0

    @property
    def ws_url(self) -> str:
        parts = urlsplit(self.owrx_url)
        scheme = "wss" if parts.scheme == "https" else "ws"
        path = parts.path.rstrip("/") + "/ws/"
        return urlunsplit((scheme, parts.netloc, path, "", ""))

    @property
    def status_url(self) -> str:
        parts = urlsplit(self.owrx_url)
        return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/") + "/status.json", "", ""))

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Config":
        env = dict(os.environ if env is None else env)

        def get(name: str, default: str) -> str:
            value = env.get(name, "").strip()
            return value if value else default

        url = get("OWRX_URL", cls.owrx_url).rstrip("/")
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ConfigError(f"OWRX_URL must be an http(s) URL, got {url!r}")

        try:
            port = int(get("PORT", str(cls.port)))
        except ValueError as exc:
            raise ConfigError("PORT must be an integer") from exc
        if not 1 <= port <= 65535:
            raise ConfigError(f"PORT out of range: {port}")

        bitrate = get("AUDIO_BITRATE", cls.audio_bitrate).lower()
        if not _BITRATE.match(bitrate):
            raise ConfigError(f"AUDIO_BITRATE must be one of 32k..192k (e.g. 96k), got {bitrate!r}")

        try:
            grace = float(get("GRACE_SECONDS", str(cls.grace_seconds)))
        except ValueError as exc:
            raise ConfigError("GRACE_SECONDS must be a number") from exc
        if grace < 0:
            raise ConfigError("GRACE_SECONDS must be >= 0")

        level = get("LOG_LEVEL", cls.log_level).upper()
        if level not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            raise ConfigError(f"LOG_LEVEL invalid: {level!r}")

        admin_user = env.get("OWRX_ADMIN_USER", "").strip()
        admin_password = env.get("OWRX_ADMIN_PASSWORD", "")  # not stripped: spaces may be part of it
        if bool(admin_user) != bool(admin_password):
            raise ConfigError("set both OWRX_ADMIN_USER and OWRX_ADMIN_PASSWORD, or neither")

        return cls(
            owrx_url=url,
            owrx_data_dir=Path(get("OWRX_DATA_DIR", str(cls.owrx_data_dir))),
            owrx_etc_dir=Path(get("OWRX_ETC_DIR", str(cls.owrx_etc_dir))),
            owrx_magic_key=env.get("OWRX_MAGIC_KEY", "").strip(),
            owrx_admin_user=admin_user,
            owrx_admin_password=admin_password,
            port=port,
            audio_bitrate=bitrate,
            grace_seconds=grace,
            log_level=level,
            encoder_path=get("ENCODER_PATH", cls.encoder_path),
        )
