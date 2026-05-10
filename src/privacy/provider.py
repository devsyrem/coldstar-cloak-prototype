"""
Abstract base class – TransactionPrivacyProvider.

Both PublicSolanaProvider and CloakPrivacyProvider implement this interface so
call sites (CLI, TUI) can be agnostic about which path is active.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, Optional


class SendPreview:
    """Human-readable summary shown to the user before they confirm."""

    def __init__(
        self,
        *,
        recipient: str,
        amount_lamports: int,
        mint: str,
        fee_lamports: int,
        privacy_mode: str,
        extra_lines: Optional[list[str]] = None,
    ) -> None:
        self.recipient = recipient
        self.amount_lamports = amount_lamports
        self.mint = mint
        self.fee_lamports = fee_lamports
        self.privacy_mode = privacy_mode
        self.extra_lines: list[str] = extra_lines or []

    def format_lines(self) -> list[str]:
        """Return display-ready lines (no ANSI codes)."""
        sol_decimals = 1_000_000_000
        amount_str = (
            f"{self.amount_lamports / sol_decimals:.9f} SOL"
            if self.mint in ("SOL", "So11111111111111111111111111111111111111112", "")
            else f"{self.amount_lamports} base-units ({self.mint[:8]}…)"
        )
        fee_str = f"{self.fee_lamports / sol_decimals:.9f} SOL"
        lines = [
            f"Recipient : {self.recipient}",
            f"Amount    : {amount_str}",
            f"Fee       : ~{fee_str}",
            f"Route     : {self.privacy_mode.upper()}",
        ]
        lines.extend(self.extra_lines)
        return lines


class TransactionResult:
    """Returned by submit_send / cloak operations."""

    def __init__(
        self,
        *,
        success: bool,
        signature: Optional[str] = None,
        error: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.success = success
        self.signature = signature
        self.error = error
        self.metadata = metadata or {}


class TransactionPrivacyProvider(ABC):
    """Interface every privacy backend must implement."""

    # ── send pipeline ──────────────────────────────────────────────────────

    @abstractmethod
    def build_send_preview(
        self,
        *,
        from_pubkey: str,
        to_pubkey: str,
        amount_lamports: int,
        mint: str,
    ) -> SendPreview:
        """Return a human-readable preview without mutating any state."""

    @abstractmethod
    def sign_and_submit_send(
        self,
        *,
        from_pubkey: str,
        to_pubkey: str,
        amount_lamports: int,
        mint: str,
        encrypted_container: dict,
        password: str,
    ) -> TransactionResult:
        """Sign and broadcast the transaction; return a TransactionResult."""

    # ── balance / scanning ─────────────────────────────────────────────────

    @abstractmethod
    def get_balance(self, pubkey: str) -> Optional[Dict[str, Any]]:
        """Return balance info as a dict, or None on error."""

    @abstractmethod
    def scan(self, pubkey: str) -> Optional[Dict[str, Any]]:
        """Scan/refresh balance state; return summary or None on error."""
