"""
Encrypted local Cloak UTXO cache.

Storage format
--------------
A single JSON file on disk whose structure is:

    {
        "version": 2,
        "algo": "argon2i_xsalsa20poly1305",
        "salt": "<hex>",
        "nonce": "<hex>",
        "ciphertext": "<hex>"   // encrypts the inner JSON payload below
    }

Inner (plaintext) payload:

    {
        "utxos": [
            {
                "serialized_hex": "<128-byte Cloak UTXO, hex-encoded>",
                "mint": "<base-58 pubkey>",
                "amount_lamports": <int>,
                "leaf_index": <int | null>,
                "commitment_hex": "<hex | null>",
                "spent": false
            },
            ...
        ],
        "nk_hex": "<hex>",            // viewing key nullifier key
        "scan_cursor": "<sig | null>", // last scanned signature
        "last_scan_ts": <int | null>   // unix ms
    }

Security notes
--------------
* Uses the same NaCl argon2i + XSalsa20-Poly1305 primitive as wallet.py so
  that no new crypto primitives are introduced.
* The encrypted blob is written atomically (write to .tmp then rename).
* Raw UTXO bytes, nk, and blinding values are never written unencrypted.
* Debug logs NEVER include nk, utxo private key, or blinding fields.
"""

from __future__ import annotations

import gc
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

import nacl.pwhash
import nacl.secret
import nacl.utils


# ── schema version ────────────────────────────────────────────────────────────
_CACHE_VERSION = 2
_CACHE_ALGO = "argon2i_xsalsa20poly1305"

# ── default empty payload ─────────────────────────────────────────────────────
def _empty_payload() -> Dict[str, Any]:
    return {
        "utxos": [],
        "nk_hex": "",
        "scan_cursor": None,
        "last_scan_ts": None,
    }


# ── low-level NaCl helpers ────────────────────────────────────────────────────

def _derive_key(password: str, salt: bytes) -> bytes:
    """Derive a 32-byte encryption key from *password* and *salt*."""
    pw_bytes = password.encode("utf-8")
    try:
        key = nacl.pwhash.argon2i.kdf(
            nacl.secret.SecretBox.KEY_SIZE,
            pw_bytes,
            salt,
            opslimit=nacl.pwhash.argon2i.OPSLIMIT_INTERACTIVE,
            memlimit=nacl.pwhash.argon2i.MEMLIMIT_INTERACTIVE,
        )
        return key
    finally:
        del pw_bytes
        gc.collect()


def _encrypt_payload(payload: dict, password: str) -> dict:
    """Serialize and encrypt *payload*; return the envelope dict."""
    plaintext = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    salt = nacl.utils.random(nacl.pwhash.argon2i.SALTBYTES)
    key = _derive_key(password, salt)
    try:
        box = nacl.secret.SecretBox(key)
        nonce = nacl.utils.random(nacl.secret.SecretBox.NONCE_SIZE)
        encrypted = box.encrypt(plaintext, nonce)
        return {
            "version": _CACHE_VERSION,
            "algo": _CACHE_ALGO,
            "salt": salt.hex(),
            "nonce": nonce.hex(),
            "ciphertext": encrypted.ciphertext.hex(),
        }
    finally:
        del key
        gc.collect()


def _decrypt_payload(envelope: dict, password: str) -> dict:
    """Decrypt *envelope* and return the inner payload dict."""
    if envelope.get("version") not in (1, 2):
        raise ValueError("Unsupported cache version")
    if envelope.get("algo") != _CACHE_ALGO:
        raise ValueError(f"Unsupported cache algo: {envelope.get('algo')!r}")

    salt = bytes.fromhex(envelope["salt"])
    nonce = bytes.fromhex(envelope["nonce"])
    ciphertext = bytes.fromhex(envelope["ciphertext"])

    key = _derive_key(password, salt)
    try:
        box = nacl.secret.SecretBox(key)
        plaintext = box.decrypt(ciphertext, nonce)
        return json.loads(plaintext.decode("utf-8"))
    finally:
        del key
        gc.collect()


# ── public API ────────────────────────────────────────────────────────────────

class CloakCache:
    """Encrypted on-disk cache for Cloak UTXO state.

    All mutating methods load the cache, apply the change, and write it back.
    The cache file is written atomically.

    Parameters
    ----------
    cache_path:
        Path to the encrypted cache file (may not exist yet).
    password:
        Wallet encryption password; used for both reading and writing.
    """

    def __init__(self, cache_path: Path, password: str) -> None:
        self._path = cache_path
        self._password = password

    # ── internal helpers ───────────────────────────────────────────────────

    def _load(self) -> dict:
        """Load and decrypt the cache, or return an empty payload."""
        if not self._path.exists():
            return _empty_payload()
        try:
            with open(self._path, "r") as fh:
                envelope = json.load(fh)
            return _decrypt_payload(envelope, self._password)
        except Exception:
            # Corrupted or wrong password – return empty and let the caller
            # decide whether to treat this as a hard error.
            return _empty_payload()

    def _save(self, payload: dict) -> None:
        """Encrypt and atomically write *payload* to disk."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        envelope = _encrypt_payload(payload, self._password)
        tmp_path = self._path.with_suffix(".enc.tmp")
        try:
            with open(tmp_path, "w") as fh:
                json.dump(envelope, fh)
            os.replace(tmp_path, self._path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

    def _verify_password(self) -> bool:
        """Return True if the current password can decrypt the cache."""
        if not self._path.exists():
            return True   # no cache yet → any password is valid
        try:
            with open(self._path, "r") as fh:
                envelope = json.load(fh)
            _decrypt_payload(envelope, self._password)
            return True
        except Exception:
            return False

    # ── UTXO access ────────────────────────────────────────────────────────

    def get_spendable_utxos(self) -> List[dict]:
        """Return a list of UTXO dicts that have not been spent."""
        payload = self._load()
        return [u for u in payload.get("utxos", []) if not u.get("spent", False)]

    def get_all_utxos(self) -> List[dict]:
        """Return all UTXO dicts including spent ones."""
        payload = self._load()
        return payload.get("utxos", [])

    def add_utxos(self, new_utxos: List[dict]) -> None:
        """Append *new_utxos* to the cache (no-op if list is empty)."""
        if not new_utxos:
            return
        payload = self._load()
        payload["utxos"].extend(new_utxos)
        self._save(payload)

    def mark_spent(self, commitment_hexes: List[str]) -> None:
        """Mark UTXOs whose commitment_hex is in *commitment_hexes* as spent."""
        if not commitment_hexes:
            return
        target = set(commitment_hexes)
        payload = self._load()
        for utxo in payload["utxos"]:
            if utxo.get("commitment_hex") in target:
                utxo["spent"] = True
        self._save(payload)

    # ── viewing key ────────────────────────────────────────────────────────

    def get_nk_hex(self) -> Optional[str]:
        """Return the stored nullifier key (hex), or None if not set."""
        payload = self._load()
        nk = payload.get("nk_hex", "")
        return nk if nk else None

    def set_nk_hex(self, nk_hex: str) -> None:
        """Store the nullifier key (hex) – overwrites any previous value."""
        payload = self._load()
        payload["nk_hex"] = nk_hex
        self._save(payload)

    # ── scan cursor ────────────────────────────────────────────────────────

    def get_scan_cursor(self) -> Optional[str]:
        payload = self._load()
        return payload.get("scan_cursor")

    def set_scan_cursor(self, signature: Optional[str], ts_ms: Optional[int] = None) -> None:
        payload = self._load()
        payload["scan_cursor"] = signature
        if ts_ms is not None:
            payload["last_scan_ts"] = ts_ms
        self._save(payload)

    # ── balance estimate ───────────────────────────────────────────────────

    def get_estimated_balance(self) -> Dict[str, int]:
        """Return {mint_base58: lamports} summed over spendable UTXOs."""
        balances: Dict[str, int] = {}
        for utxo in self.get_spendable_utxos():
            mint = utxo.get("mint", "")
            amount = utxo.get("amount_lamports", 0)
            balances[mint] = balances.get(mint, 0) + amount
        return balances

    # ── cache management ───────────────────────────────────────────────────

    def clear_and_reset(self) -> None:
        """Delete all cached data.  Caller must trigger a rescan afterwards."""
        payload = _empty_payload()
        self._save(payload)

    def exists(self) -> bool:
        return self._path.exists()

    def verify_password(self) -> bool:
        return self._verify_password()
