"""
CloakPrivacyProvider – drives the TypeScript Cloak bridge.

Architecture
------------
This module calls the Node.js ``cloak_bridge`` script as a subprocess.
All communication happens over stdin/stdout using newline-delimited JSON.
The bridge handles all Cloak SDK interactions (proof generation, relay
submission, chain-note scanning).

Security constraints
--------------------
* The wallet encrypted container and password are passed to the bridge via
  stdin only (never as process arguments which would appear in ``ps`` output).
* The bridge is responsible for decrypting the wallet keypair using libsodium
  and must never log the raw keypair, password, UTXO private key, blinding,
  or viewing key bytes.
* Output UTXOs returned by the bridge are encrypted by this module using the
  existing Coldstar NaCl scheme before persisting to disk.
* Sensitive fields are cleared from Python memory with gc.collect() after use.
"""

from __future__ import annotations

import gc
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.privacy.cache import CloakCache
from src.privacy.config import CloakConfig
from src.privacy.provider import (
    SendPreview,
    TransactionPrivacyProvider,
    TransactionResult,
)
from src.ui import print_info, print_warning, print_error

# Bridge script location (cloak_bridge/dist/index.cjs, built from TS)
_BRIDGE_DIR = Path(__file__).parent.parent.parent / "cloak_bridge"
_BRIDGE_ENTRY = _BRIDGE_DIR / "dist" / "index.cjs"
_BRIDGE_SRC_ENTRY = _BRIDGE_DIR / "src" / "index.ts"   # fallback: tsx

# Never log these keys even in debug output
_SECRET_FIELDS = {"nk_hex", "serialized_hex", "password", "ciphertext", "salt"}

_SOL_MINT = "So11111111111111111111111111111111111111112"


def _redact(obj: Any) -> Any:
    """Return a copy of *obj* with secret fields replaced by '<redacted>'."""
    if isinstance(obj, dict):
        return {
            k: "<redacted>" if k in _SECRET_FIELDS else _redact(v)
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_redact(item) for item in obj]
    return obj


class CloakBridgeError(RuntimeError):
    """Raised when the Cloak bridge returns an error or is unavailable."""

    def __init__(self, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


def _find_node() -> Optional[str]:
    """Return the path to the node executable, or None."""
    for candidate in ("node", "/usr/local/bin/node", "/opt/homebrew/bin/node"):
        try:
            result = subprocess.run(
                [candidate, "--version"],
                capture_output=True,
                timeout=5,
            )
            if result.returncode == 0:
                return candidate
        except (FileNotFoundError, subprocess.TimeoutExpired):
            continue
    return None


def _find_tsx() -> Optional[str]:
    """Return the path to the tsx executable, or None."""
    for candidate in (
        "tsx",
        str(_BRIDGE_DIR / "node_modules" / ".bin" / "tsx"),
        "/usr/local/bin/tsx",
        "/opt/homebrew/bin/npx",
    ):
        try:
            result = subprocess.run(
                [candidate, "--version"],
                capture_output=True,
                timeout=5,
            )
            if result.returncode == 0:
                return candidate
        except (FileNotFoundError, subprocess.TimeoutExpired):
            continue
    return None


def _run_bridge(command: dict, timeout: int = 180) -> dict:
    """
    Send *command* JSON to the bridge subprocess and return the parsed reply.

    The bridge reads one JSON object from stdin and writes one JSON object
    to stdout.  Stderr is forwarded to the Python process stderr.

    Raises
    ------
    CloakBridgeError
        If the bridge is unavailable, times out, or returns an error payload.
    """
    # Determine how to invoke the bridge
    if _BRIDGE_ENTRY.exists():
        node = _find_node()
        if node is None:
            raise CloakBridgeError(
                "Node.js not found. Install Node >=18 to use Cloak privacy."
            )
        cmd = [node, str(_BRIDGE_ENTRY)]
    elif _BRIDGE_SRC_ENTRY.exists():
        tsx = _find_tsx()
        if tsx is None:
            raise CloakBridgeError(
                "Neither cloak_bridge/dist/index.cjs nor tsx was found.\n"
                "Build the bridge:  cd cloak_bridge && npm install && npm run build"
            )
        cmd = [tsx, str(_BRIDGE_SRC_ENTRY)]
    else:
        raise CloakBridgeError(
            "Cloak bridge not built. Run:  cd cloak_bridge && npm install && npm run build"
        )

    payload_bytes = (json.dumps(command) + "\n").encode("utf-8")

    try:
        proc = subprocess.run(
            cmd,
            input=payload_bytes,
            capture_output=True,
            timeout=timeout,
            cwd=str(_BRIDGE_DIR),
        )
    except subprocess.TimeoutExpired:
        raise CloakBridgeError(
            "Cloak bridge timed out. The proof generation may need more time; "
            "check your internet connection.",
            retryable=True,
        )
    except FileNotFoundError as exc:
        raise CloakBridgeError(f"Bridge executable not found: {exc}") from exc

    # Forward bridge stderr (logs) – bridge must not include secrets there
    if proc.stderr:
        stderr_text = proc.stderr.decode("utf-8", errors="replace")
        try:
            # Standard file-backed stderr
            sys.stderr.buffer.write(proc.stderr)
            sys.stderr.flush()
        except AttributeError:
            # Textual (or other TUI) has replaced sys.stderr with a text-only
            # capture object that has no .buffer attribute
            sys.stderr.write(stderr_text)
            sys.stderr.flush()

    if not proc.stdout:
        raise CloakBridgeError("Bridge produced no output")

    try:
        reply = json.loads(proc.stdout.decode("utf-8").strip())
    except json.JSONDecodeError as exc:
        raise CloakBridgeError(f"Bridge returned invalid JSON: {exc}") from exc

    if not reply.get("success"):
        msg = reply.get("error", "Unknown bridge error")
        retryable = reply.get("retryable", False)
        raise CloakBridgeError(msg, retryable=retryable)

    return reply


class CloakPrivacyProvider(TransactionPrivacyProvider):
    """
    Privacy backend that routes transactions through the Cloak shielded pool.

    Parameters
    ----------
    config:
        Runtime Cloak configuration.
    cache_password:
        Password used to encrypt/decrypt the local UTXO cache.  This is
        typically the same password used to encrypt the wallet keypair.
    """

    def __init__(self, config: CloakConfig, cache_password: str) -> None:
        self._cfg = config
        self._cache = CloakCache(config.cache_path, cache_password)

    # ── SendPreview ────────────────────────────────────────────────────────

    def build_send_preview(
        self,
        *,
        from_pubkey: str,
        to_pubkey: str,
        amount_lamports: int,
        mint: str,
    ) -> SendPreview:
        from src.privacy.config import CloakConfig
        fee_note = (
            "Protocol fee: 0.005 SOL fixed + 0.3% variable (on withdrawal paths)"
        )
        return SendPreview(
            recipient=to_pubkey,
            amount_lamports=amount_lamports,
            mint=mint,
            fee_lamports=5_000_000,   # conservative estimate
            privacy_mode="cloak (shielded)",
            extra_lines=[
                "Route      : Cloak shielded pool (ZK proof)",
                f"Program    : {self._cfg.program_id[:16]}…",
                f"Relay      : {self._cfg.relay_url}",
                fee_note,
                "NOTE: Proof generation may take up to 60 seconds.",
                "WARNING: Privacy reduces – but does not eliminate – linkability.",
            ],
        )

    # ── sign_and_submit_send (shield-to-shield transfer) ──────────────────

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
        """
        Execute a private transfer using the Cloak shielded pool.

        The flow:
        1. Load spendable UTXOs from encrypted cache.
        2. Call the bridge ``transfer`` command.
        3. Update the cache: mark spent UTXOs, add change UTXO.
        """
        spendable = self._cache.get_spendable_utxos()
        nk_hex = self._cache.get_nk_hex()
        if not spendable or not nk_hex:
            return TransactionResult(
                success=False,
                error=(
                    "No spendable shielded balance found.  "
                    "Run 'coldstar cloak deposit' first, then 'coldstar cloak scan'."
                ),
            )

        total_shielded = sum(u["amount_lamports"] for u in spendable)
        if total_shielded < amount_lamports:
            return TransactionResult(
                success=False,
                error=(
                    f"Insufficient shielded balance: have {total_shielded} lamports, "
                    f"need {amount_lamports}."
                ),
            )

        command = {
            "command": "transfer",
            "rpc_url": self._cfg.rpc_url,
            "program_id": self._cfg.program_id,
            "relay_url": self._cfg.relay_url,
            "network": self._cfg.network,
            "from_pubkey": from_pubkey,
            "to_pubkey": to_pubkey,
            "amount_lamports": amount_lamports,
            "mint": mint or _SOL_MINT,
            "nk_hex": nk_hex,
            "serialized_utxos": [u["serialized_hex"] for u in spendable],
            "utxo_mints": [u.get("mint", _SOL_MINT) for u in spendable],
            "encrypted_container": encrypted_container,
            "password": password,
        }

        try:
            reply = _run_bridge(command)
        except CloakBridgeError as exc:
            return TransactionResult(
                success=False,
                error=str(exc),
                metadata={"retryable": exc.retryable},
            )
        finally:
            del command
            gc.collect()

        # Update cache: mark spent, add change UTXO
        spent_commitments = reply.get("spent_commitments", [])
        self._cache.mark_spent(spent_commitments)

        change_utxos = reply.get("change_utxos", [])
        if change_utxos:
            self._cache.add_utxos(change_utxos)

        return TransactionResult(
            success=True,
            signature=reply.get("signature"),
            metadata={
                "route": "cloak",
                "mint": mint,
                "spent_count": len(spent_commitments),
                "change_utxos": len(change_utxos),
            },
        )

    # ── deposit ────────────────────────────────────────────────────────────

    def deposit(
        self,
        *,
        from_pubkey: str,
        amount_lamports: int,
        mint: str,
        encrypted_container: dict,
        password: str,
    ) -> TransactionResult:
        """Deposit public SOL/SPL funds into the Cloak shielded pool."""
        command = {
            "command": "deposit",
            "rpc_url": self._cfg.rpc_url,
            "program_id": self._cfg.program_id,
            "relay_url": self._cfg.relay_url,
            "network": self._cfg.network,
            "from_pubkey": from_pubkey,
            "amount_lamports": amount_lamports,
            "mint": mint or _SOL_MINT,
            "encrypted_container": encrypted_container,
            "password": password,
        }

        try:
            reply = _run_bridge(command)
        except CloakBridgeError as exc:
            return TransactionResult(
                success=False,
                error=str(exc),
                metadata={"retryable": exc.retryable},
            )
        finally:
            del command
            gc.collect()

        # Persist the new UTXO and viewing key into the encrypted cache
        nk_hex = reply.get("nk_hex")
        if nk_hex:
            self._cache.set_nk_hex(nk_hex)

        new_utxos = reply.get("output_utxos", [])
        if new_utxos:
            self._cache.add_utxos(new_utxos)

        return TransactionResult(
            success=True,
            signature=reply.get("signature"),
            metadata={
                "route": "cloak_deposit",
                "mint": mint,
                "amount_lamports": amount_lamports,
                "leaf_index": reply.get("leaf_index"),
                "estimated_balance": self._cache.get_estimated_balance(),
            },
        )

    # ── withdraw ───────────────────────────────────────────────────────────

    def withdraw(
        self,
        *,
        to_pubkey: str,
        amount_lamports: Optional[int],   # None → full withdrawal
        mint: str,
        encrypted_container: dict,
        password: str,
        from_pubkey: str,
    ) -> TransactionResult:
        """Withdraw shielded funds to a public address."""
        spendable = self._cache.get_spendable_utxos()
        nk_hex = self._cache.get_nk_hex()
        if not spendable or not nk_hex:
            return TransactionResult(
                success=False,
                error="No spendable shielded balance. Run 'coldstar cloak scan' first.",
            )

        total = sum(u["amount_lamports"] for u in spendable)
        is_full = amount_lamports is None
        if not is_full and amount_lamports > total:
            return TransactionResult(
                success=False,
                error=(
                    f"Insufficient shielded balance: have {total} lamports, "
                    f"need {amount_lamports}."
                ),
            )

        command = {
            "command": "withdraw",
            "rpc_url": self._cfg.rpc_url,
            "program_id": self._cfg.program_id,
            "relay_url": self._cfg.relay_url,
            "network": self._cfg.network,
            "from_pubkey": from_pubkey,
            "to_pubkey": to_pubkey,
            "amount_lamports": amount_lamports,  # null → full withdrawal
            "mint": mint or _SOL_MINT,
            "nk_hex": nk_hex,
            "serialized_utxos": [u["serialized_hex"] for u in spendable],
            "utxo_mints": [u.get("mint", _SOL_MINT) for u in spendable],
            "encrypted_container": encrypted_container,
            "password": password,
        }

        try:
            reply = _run_bridge(command)
        except CloakBridgeError as exc:
            return TransactionResult(
                success=False,
                error=str(exc),
                metadata={"retryable": exc.retryable},
            )
        finally:
            del command
            gc.collect()

        # Update cache
        spent_commitments = reply.get("spent_commitments", [])
        self._cache.mark_spent(spent_commitments)

        change_utxos = reply.get("change_utxos", [])
        if change_utxos:
            self._cache.add_utxos(change_utxos)

        return TransactionResult(
            success=True,
            signature=reply.get("signature"),
            metadata={
                "route": "cloak_withdraw",
                "mint": mint,
                "to_pubkey": to_pubkey,
                "change_utxos": len(change_utxos),
            },
        )

    # ── scan ───────────────────────────────────────────────────────────────

    def scan(self, pubkey: str) -> Optional[Dict[str, Any]]:
        """Scan chain notes and update the local UTXO cache."""
        nk_hex = self._cache.get_nk_hex()
        if not nk_hex:
            print_warning(
                "No viewing key found. Run 'coldstar cloak deposit' first "
                "or import a viewing key with 'coldstar cloak import-viewing-key'."
            )
            return None

        cursor = self._cache.get_scan_cursor()
        command = {
            "command": "scan",
            "rpc_url": self._cfg.rpc_url,
            "program_id": self._cfg.program_id,
            "relay_url": self._cfg.relay_url,
            "network": self._cfg.network,
            "wallet_pubkey": pubkey,
            "nk_hex": nk_hex,
            "until_signature": cursor,
        }

        try:
            reply = _run_bridge(command)
        except CloakBridgeError as exc:
            print_error(f"Cloak scan failed: {exc}")
            return None
        finally:
            del command
            gc.collect()

        # Persist scan results
        new_utxos = reply.get("new_utxos", [])
        if new_utxos:
            self._cache.add_utxos(new_utxos)

        last_sig = reply.get("last_signature")
        last_ts = reply.get("last_ts_ms")
        self._cache.set_scan_cursor(last_sig, last_ts)

        return reply.get("summary")

    # ── balance ────────────────────────────────────────────────────────────

    def get_balance(self, pubkey: str) -> Optional[Dict[str, Any]]:
        """Return estimated shielded balance from cache (no network call)."""
        balances = self._cache.get_estimated_balance()
        return {"shielded": balances, "route": "cloak"}

    # ── viewing key management ─────────────────────────────────────────────

    def export_viewing_key(self) -> Optional[str]:
        """
        Return the viewing key (nk) as a hex string.

        Caller is responsible for warning the user before displaying.
        This method does NOT log or print the key.
        """
        return self._cache.get_nk_hex()

    def import_viewing_key(self, nk_hex: str) -> bool:
        """Store an externally provided viewing key into the cache."""
        try:
            # Basic sanity: must be 64 hex chars (32 bytes)
            if len(nk_hex) != 64 or not all(c in "0123456789abcdefABCDEF" for c in nk_hex):
                return False
            self._cache.set_nk_hex(nk_hex.lower())
            return True
        except Exception:
            return False

    # ── cache management ───────────────────────────────────────────────────

    def clear_cache_and_rescan(self, pubkey: str) -> Optional[Dict[str, Any]]:
        """Clear local UTXO cache and perform a full rescan."""
        self._cache.clear_and_reset()
        return self.scan(pubkey)
