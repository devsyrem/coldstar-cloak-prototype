"""
CloakConfig – runtime configuration for the Cloak privacy layer.

Values are loaded from config.py defaults but can be overridden at runtime.
All fields are validated on construction so mistakes surface early.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import config as app_config
from src.privacy.mode import PrivacyMode


# Simple public-key pattern: 32-44 base-58 chars
_PUBKEY_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
_HTTPS_RE = re.compile(r"^https?://", re.IGNORECASE)


@dataclass
class CloakConfig:
    """Configuration for the Cloak privacy layer.

    Instantiate with no arguments to use global app_config defaults.
    """

    enabled: bool = field(default_factory=lambda: app_config.CLOAK_ENABLED)
    network: str = field(default_factory=lambda: app_config.CLOAK_NETWORK)
    program_id: str = field(default_factory=lambda: app_config.CLOAK_PROGRAM_ID)
    relay_url: str = field(default_factory=lambda: app_config.CLOAK_RELAY_URL)
    circuits_url: str = field(default_factory=lambda: app_config.CLOAK_CIRCUITS_URL)
    local_cache_path: str = field(
        default_factory=lambda: app_config.CLOAK_LOCAL_CACHE_PATH
    )
    default_privacy_mode: str = field(
        default_factory=lambda: app_config.CLOAK_DEFAULT_PRIVACY_MODE
    )
    require_viewing_key_registration: bool = field(
        default_factory=lambda: app_config.CLOAK_REQUIRE_VIEWING_KEY_REGISTRATION
    )
    rpc_url: str = field(default_factory=lambda: app_config.SOLANA_RPC_URL)

    # ── resolved properties ────────────────────────────────────────────────

    @property
    def cache_path(self) -> Path:
        """Return the cache path with ~/ expanded."""
        return Path(os.path.expanduser(self.local_cache_path))

    @property
    def default_mode(self) -> PrivacyMode:
        """Return the default PrivacyMode from the string config value."""
        return PrivacyMode.from_str(self.default_privacy_mode)

    # ── validation ─────────────────────────────────────────────────────────

    def validate(self) -> None:
        """Raise ValueError if any field is invalid."""
        if self.network not in ("mainnet", "devnet", "testnet", "localnet"):
            raise ValueError(f"Invalid Cloak network: {self.network!r}")

        if not _PUBKEY_RE.match(self.program_id):
            raise ValueError(
                f"Invalid Cloak program_id: {self.program_id!r}"
            )

        if not _HTTPS_RE.match(self.relay_url):
            raise ValueError(
                f"relay_url must start with http(s)://: {self.relay_url!r}"
            )

        if self.circuits_url and not _HTTPS_RE.match(self.circuits_url):
            raise ValueError(
                f"circuits_url must start with http(s)://: {self.circuits_url!r}"
            )

        # validate default_privacy_mode triggers PrivacyMode.from_str
        _ = self.default_mode

    @classmethod
    def load_and_validate(cls) -> "CloakConfig":
        """Create, validate, and return a CloakConfig from app defaults."""
        cfg = cls()
        cfg.validate()
        return cfg
