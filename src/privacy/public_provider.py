"""
PublicSolanaProvider – wraps the existing Coldstar transaction path.

This provider delegates to the existing TransactionManager and SolanaNetwork
so that refactoring the privacy module does NOT change public-send behaviour.
"""

from __future__ import annotations

import base64
from typing import Any, Dict, Optional

from src.network import SolanaNetwork
from src.transaction import TransactionManager
from src.ui import print_info, print_warning
from src.privacy.provider import (
    SendPreview,
    TransactionPrivacyProvider,
    TransactionResult,
)

_NATIVE_SOL_MINT = "So11111111111111111111111111111111111111112"
_FEE_LAMPORTS = 5_000  # typical Solana base fee


class PublicSolanaProvider(TransactionPrivacyProvider):
    """Sends transactions via the public Solana mempool (existing path)."""

    def __init__(self, rpc_url: str) -> None:
        self._rpc_url = rpc_url
        self._network = SolanaNetwork(rpc_url)
        self._tx_manager = TransactionManager()

    # ── TransactionPrivacyProvider interface ───────────────────────────────

    def build_send_preview(
        self,
        *,
        from_pubkey: str,
        to_pubkey: str,
        amount_lamports: int,
        mint: str,
    ) -> SendPreview:
        return SendPreview(
            recipient=to_pubkey,
            amount_lamports=amount_lamports,
            mint=mint,
            fee_lamports=_FEE_LAMPORTS,
            privacy_mode="public",
            extra_lines=[
                "WARNING: This is a public on-chain transaction.",
                "Sender, recipient, and amount are visible to everyone.",
            ],
        )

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
        """Build, sign, and broadcast a SOL transfer transaction."""
        try:
            blockhash_info = self._network.get_latest_blockhash()
            if blockhash_info is None:
                return TransactionResult(
                    success=False, error="Failed to fetch latest blockhash"
                )
            blockhash, _ = blockhash_info

            amount_sol = amount_lamports / 1_000_000_000
            unsigned_tx = self._tx_manager.create_transfer_transaction(
                from_pubkey=from_pubkey,
                to_pubkey=to_pubkey,
                amount_sol=amount_sol,
                recent_blockhash=blockhash,
            )
            if unsigned_tx is None:
                return TransactionResult(
                    success=False, error="Failed to build transaction"
                )

            signed_tx = self._tx_manager.sign_transaction_secure(
                unsigned_tx, encrypted_container, password
            )
            if signed_tx is None:
                return TransactionResult(
                    success=False, error="Failed to sign transaction"
                )

            signature = self._network.send_transaction(
                base64.b64encode(signed_tx).decode("utf-8")
            )
            if signature is None:
                return TransactionResult(
                    success=False, error="Failed to broadcast transaction"
                )

            return TransactionResult(
                success=True,
                signature=signature,
                metadata={"route": "public", "mint": mint},
            )
        except Exception as exc:
            return TransactionResult(success=False, error=str(exc))

    def get_balance(self, pubkey: str) -> Optional[Dict[str, Any]]:
        balance = self._network.get_balance(pubkey)
        if balance is None:
            return None
        return {"sol": balance, "route": "public"}

    def scan(self, pubkey: str) -> Optional[Dict[str, Any]]:
        # Public path has no scanner – just return current balance.
        return self.get_balance(pubkey)
