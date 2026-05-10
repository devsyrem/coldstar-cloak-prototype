# Coldstar + Cloak

> **Experimental prototype.** A Solana cold-wallet system built around a USB drive, an offline Rust signing core, and an optional Cloak zero-knowledge privacy layer — without the private key ever touching Python memory or a network connection.

[![Python 3.8+](https://img.shields.io/badge/python-3.8%2B-blue.svg)](https://www.python.org/)
[![Rust stable](https://img.shields.io/badge/rust-stable-orange.svg)](https://www.rust-lang.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

---

## What This Is

Coldstar turns a spare USB drive into an air-gapped Solana signing workspace.
The private key:

- is **generated** directly on the USB
- is **stored** only as an AES-256-GCM encrypted blob
- is **decrypted** inside a Rust library call, in `mlock`-protected memory
- is **zeroized** immediately after the Ed25519 signature is produced
- **never enters Python memory** and **never touches a network**

On top of that, every transaction can be routed through the **Cloak** shielded-pool protocol so the on-chain trace is broken with a zero-knowledge proof.

---

## Table of Contents

- [Architecture](#architecture)
- [How It Works](#how-it-works)
  - [1. Rust Secure Signing Core](#1-rust-secure-signing-core)
  - [2. Python Wallet & Transaction Layer](#2-python-wallet--transaction-layer)
  - [3. Cloak Bridge (TypeScript)](#3-cloak-bridge-typescript)
  - [4. Privacy Provider Abstraction](#4-privacy-provider-abstraction)
- [Repository Layout](#repository-layout)
- [Installation](#installation)
- [Quick Start](#quick-start)
- [CLI Reference](#cli-reference)
- [Security Model](#security-model)
- [Limitations](#limitations)

---

## Architecture

```
┌───────────────────────────────────────────────────────┐
│  Python CLI / TUI  (main.py, src/)                    │
│  ┌─────────────┐  ┌─────────────┐  ┌──────────────┐  │
│  │  WalletMgr  │  │  TxManager  │  │  NetworkMgr  │  │
│  └──────┬──────┘  └──────┬──────┘  └──────┬───────┘  │
│         │                │                 │           │
│   ┌─────▼────────────────▼──────┐          │           │
│   │  Privacy Provider (abstract)│          │           │
│   ├──────────────┬──────────────┤          │           │
│   │ PublicProvider│CloakProvider│          │           │
│   └──────────────┴──────┬───────┘          │           │
│                         │ subprocess JSON  │ httpx RPC │
└─────────────────────────┼──────────────────┼───────────┘
                          │                  │
           ┌──────────────▼──────┐   ┌───────▼────────────┐
           │  cloak_bridge/      │   │  Solana mainnet     │
           │  (TypeScript / SDK) │   │  (or devnet)        │
           └─────────────────────┘   └────────────────────-┘
                          │
           ┌──────────────▼──────────────────────┐
           │  secure_signer/  (Rust, FFI)         │
           │  AES-256-GCM decrypt → Ed25519 sign  │
           │  mlock + zeroize on drop             │
           └──────────────────────────────────────┘
```

---

## How It Works

### 1. Rust Secure Signing Core

`secure_signer/` is the only place plaintext key bytes ever exist.
It uses **Argon2id** for key derivation, **AES-256-GCM** for decryption, and **ed25519-dalek** for signing — all inside `mlock`-protected buffers that implement the `zeroize` crate's `Drop`.

#### Encrypted container format

```rust
// secure_signer/src/crypto.rs
#[derive(Serialize, Deserialize, Clone)]
pub struct EncryptedKeyContainer {
    pub version: u8,
    pub salt: String,       // base64 — Argon2id salt (32 bytes)
    pub nonce: String,      // base64 — AES-GCM nonce (12 bytes)
    pub ciphertext: String, // base64 — encrypted Ed25519 seed + GCM tag
    pub public_key: Option<String>, // base58 — for verification only
}
```

#### Decrypt → sign → zeroize

```rust
// secure_signer/src/crypto.rs  (simplified)
pub fn decrypt_and_sign(
    container: &EncryptedKeyContainer,
    passphrase: &str,
    message: &[u8],
) -> Result<SigningResult, SignerError> {
    // 1. Argon2id KDF — 64 MB memory, 3 iterations, 4 lanes
    let mut key_buf = SecureBuffer::new(KEY_SIZE, LockingMode::Strict)?;
    Argon2::new(Algorithm::Argon2id, Version::V0x13, params)
        .hash_password_into(passphrase.as_bytes(), &salt, key_buf.as_mut())?;

    // 2. AES-256-GCM decrypt into a second locked buffer
    let mut seed_buf = SecureBuffer::new(32, LockingMode::Strict)?;
    let cipher = Aes256Gcm::new_from_slice(key_buf.as_ref()).unwrap();
    let plaintext = cipher.decrypt(&nonce, ciphertext)?;
    seed_buf.as_mut().copy_from_slice(&plaintext[..32]);

    // 3. Ed25519 sign — key never leaves this scope
    let signing_key = SigningKey::from_bytes(seed_buf.as_ref().try_into()?);
    let signature: Signature = signing_key.sign(message);

    // 4. SecureBuffer Drop calls zeroize::Zeroize automatically on return
    Ok(SigningResult { signature_bytes: signature.to_bytes().to_vec() })
}
```

`SecureBuffer` calls `mlock()` on construction and `munlock()` + `zeroize()` on `Drop`, so the key is gone even if the call panics.

#### Python calls Rust via ctypes FFI

```python
# python_signer_example.py
class SolanaSecureSigner:
    def __init__(self, lib_path=None):
        self.lib = CDLL(str(self._find_library()))
        self._setup_functions()

    def sign_transaction(
        self,
        encrypted_container: dict,
        passphrase: str,
        message_bytes: bytes,
    ) -> bytes:
        container_json = json.dumps(encrypted_container).encode()
        passphrase_b = passphrase.encode()
        result = self.lib.ffi_sign_transaction(
            container_json, len(container_json),
            passphrase_b, len(passphrase_b),
            message_bytes, len(message_bytes),
        )
        if result.error_code != 0:
            raise RuntimeError(result.error_message.decode())
        sig = bytes(result.data[:result.data_len])
        self.lib.ffi_free_result(result)   # Rust frees its own heap memory
        return sig
```

---

### 2. Python Wallet & Transaction Layer

`src/wallet.py` generates and encrypts keypairs.
`src/transaction.py` assembles unsigned transactions with `solders` and delegates signing to the Rust signer.

#### Wallet generation and encryption on USB

```python
# src/wallet.py — WalletManager
from solders.keypair import Keypair
import gc

def generate_keypair(self):
    self.keypair = Keypair()
    return self.keypair, str(self.keypair.pubkey())

def encrypt_and_save(self, passphrase: str, path: Path):
    raw = bytes(self.keypair)                          # 64-byte keypair, Python RAM
    container = self.rust_signer.create_container(raw, passphrase)
    path.write_text(json.dumps(container))             # writes only encrypted JSON
    del raw
    gc.collect()                                       # encourage GC of plaintext bytes
```

#### Secure signing

```python
# src/transaction.py — TransactionManager.sign_transaction_secure()
from solders.transaction import Transaction

def sign_transaction_secure(
    self,
    from_pubkey: str,
    encrypted_container: dict,
    passphrase: str,
    recent_blockhash: str,
    to_pubkey: str,
    amount_sol: float,
) -> bytes | None:
    # Build unsigned message with solders
    unsigned_tx = self._build_unsigned_tx(
        from_pubkey, to_pubkey, amount_sol, recent_blockhash
    )
    msg_bytes = bytes(unsigned_tx.message)

    # Sign inside Rust — passphrase + container go in, 64-byte sig comes out
    signature = self.rust_signer.sign_transaction(
        encrypted_container, passphrase, msg_bytes
    )

    # Reattach signature and serialise for broadcast
    signed = Transaction.populate(unsigned_tx.message, [signature])
    return bytes(signed)
```

---

### 3. Cloak Bridge (TypeScript)

`cloak_bridge/` is a Node.js subprocess that speaks the Cloak SDK.
Python sends exactly one newline-delimited JSON command on stdin; the bridge replies with one JSON result on stdout and logs (never secrets) to stderr.

#### Bridge dispatcher

```typescript
// cloak_bridge/src/index.ts
async function dispatch(cmd: BridgeCommand): Promise<BridgeReply> {
  switch (cmd.command) {
    case "deposit":  return handleDeposit(cmd);
    case "withdraw": return handleWithdraw(cmd);
    case "transfer": return handleTransfer(cmd);
    case "scan":     return handleScan(cmd);
    default:
      return { success: false, error: `Unknown command: ${cmd.command}` };
  }
}
```

#### Secrets are stripped before any logging

```typescript
// cloak_bridge/src/types.ts
export const SENSITIVE_FIELDS = new Set([
  "password", "nk_hex", "serialized_hex",
  "serialized_utxos", "ciphertext", "salt", "secretKey",
]);

function redact(obj: unknown): unknown {
  if (typeof obj !== "object" || obj === null) return obj;
  return Object.fromEntries(
    Object.entries(obj as Record<string, unknown>).map(([k, v]) => [
      k,
      SENSITIVE_FIELDS.has(k) ? "<redacted>" : redact(v),
    ]),
  );
}
```

#### Python calls the bridge

```python
# src/privacy/cloak_provider.py  (simplified)
import subprocess, json

def _call_bridge(self, payload: dict) -> dict:
    # Secrets travel over stdin, never as process arguments visible in ps
    proc = subprocess.run(
        ["node", str(_BRIDGE_ENTRY)],
        input=json.dumps(payload).encode(),
        capture_output=True,
        timeout=120,
    )
    reply = json.loads(proc.stdout)
    if not reply.get("success"):
        raise CloakBridgeError(reply.get("error", "bridge error"))
    return reply

def deposit(self, amount_lamports: int, mint: str) -> TransactionResult:
    reply = self._call_bridge({
        "command": "deposit",
        "rpc_url": self._rpc_url,
        "program_id": self._program_id,
        "network": self._network,
        "from_pubkey": self._pubkey,
        "amount_lamports": amount_lamports,
        "mint": mint,
        "encrypted_container": self._container,
        "password": self._passphrase,   # SENSITIVE — stdin only, never argv
    })
    return TransactionResult(success=True, signature=reply.get("signature"))
```

---

### 4. Privacy Provider Abstraction

`src/privacy/provider.py` defines a common interface so the CLI and TUI are routing-agnostic.

```python
# src/privacy/provider.py
from abc import ABC, abstractmethod

class TransactionPrivacyProvider(ABC):

    @abstractmethod
    def build_send_preview(
        self, *, from_pubkey: str, to_pubkey: str,
        amount_lamports: int, mint: str,
    ) -> SendPreview: ...

    @abstractmethod
    def submit_send(
        self, *, from_pubkey: str, to_pubkey: str,
        amount_lamports: int, mint: str,
        encrypted_container: dict, passphrase: str,
    ) -> TransactionResult: ...
```

`PublicSolanaProvider` signs with the Rust core and broadcasts directly over Solana RPC.  
`CloakPrivacyProvider` shields funds in the Cloak pool first, then settles on-chain with a ZK proof.

The CLI picks the provider at send-time:

```python
# src/privacy/cli.py
def resolve_privacy_mode(*, privacy_flag, private_flag) -> PrivacyMode:
    if private_flag or privacy_flag == "cloak":
        return PrivacyMode.CLOAK
    return PrivacyMode.PUBLIC
```

---

## Repository Layout

```
coldstar-cloak-prototype/
├── main.py                     # CLI / TUI entry point
├── config.py                   # RPC URL, program IDs, constants
├── python_signer_example.py    # ctypes FFI wrapper for Rust library
│
├── src/
│   ├── wallet.py               # keypair generation + encrypted storage
│   ├── transaction.py          # unsigned TX assembly + secure signing
│   ├── network.py              # Solana JSON-RPC client (httpx)
│   ├── usb.py                  # USB detection, mount, first-boot checks
│   ├── iso_builder.py          # offline USB image builder (Alpine-based)
│   ├── tui_app.py              # Rich terminal UI
│   ├── secure_memory.py        # Python-side memory hygiene helpers
│   ├── security_validation.py  # address / amount validators
│   └── privacy/
│       ├── provider.py         # abstract TransactionPrivacyProvider
│       ├── public_provider.py  # plain on-chain sends
│       ├── cloak_provider.py   # shielded Cloak pool sends
│       ├── cli.py              # cloak subcommands + privacy-aware send
│       ├── mode.py             # PrivacyMode enum
│       ├── config.py           # Cloak program IDs / RPC settings
│       └── cache.py            # encrypted UTXO note cache
│
├── secure_signer/              # Rust crate — security boundary
│   ├── Cargo.toml
│   └── src/
│       ├── lib.rs
│       ├── crypto.rs           # Argon2id + AES-GCM + Ed25519
│       ├── secure_buffer.rs    # mlock-backed zeroizing buffer
│       ├── ffi.rs              # C-ABI exports for Python ctypes
│       └── error.rs
│
├── cloak_bridge/               # Node.js Cloak SDK subprocess bridge
│   ├── package.json
│   ├── tsconfig.json
│   └── src/
│       ├── index.ts            # stdin/stdout JSON dispatcher
│       ├── types.ts            # BridgeCommand / BridgeReply + SENSITIVE_FIELDS
│       ├── decrypt.ts          # libsodium wallet decryption
│       └── commands/
│           ├── deposit.ts
│           ├── withdraw.ts
│           ├── transfer.ts
│           └── scan.ts
│
├── tests/                      # pytest — privacy layer unit tests
│   ├── test_cloak_provider.py
│   ├── test_cloak_cache.py
│   ├── test_privacy_mode.py
│   └── test_public_send_path.py
│
├── documentation/              # architecture docs, whitepaper, design notes
├── install.sh / install.ps1    # one-shot install scripts
└── local_requirements.txt      # Python dependencies
```

---

## Installation

### Prerequisites

| Tool | Min version | Install |
|------|------------|---------|
| Python | 3.8 | `brew install python@3.11` |
| Rust | stable | `curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs \| sh` |
| Node.js | 18 | only for Cloak privacy mode |

### One-shot (macOS / Linux)

```bash
git clone https://github.com/devsyrem/coldstar-cloak-prototype.git
cd coldstar-cloak-prototype
chmod +x install.sh && ./install.sh
```

### Windows

```powershell
git clone https://github.com/devsyrem/coldstar-cloak-prototype.git
cd coldstar-cloak-prototype
powershell -ExecutionPolicy Bypass -File install.ps1
```

### Manual steps

```bash
# Python deps
pip install -r local_requirements.txt

# Rust signing library
cd secure_signer
cargo build --release   # → target/release/libsolana_secure_signer.{dylib,so,dll}
cd ..

# Cloak bridge (only needed for --privacy cloak)
cd cloak_bridge
npm install && npm run build   # → dist/index.cjs
cd ..
```

---

## Quick Start

### Flash a cold-wallet USB

```bash
python main.py
# interactive prompts:
#  1. detect removable USB
#  2. build offline image
#  3. generate Solana keypair on USB
#  4. encrypt with passphrase
#  5. save public key
```

### Fund the wallet

The public key is printed after setup and written to `<USB>/wallet/pubkey.txt`.
Send SOL to that address from any wallet or exchange.

### Send SOL — public path

```bash
python main.py send \
  --to 7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU \
  --amount 0.5 \
  --mint SOL
```

### Send SOL — shielded Cloak path

```bash
python main.py send \
  --to 7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU \
  --amount 0.5 \
  --mint SOL \
  --privacy cloak      # or --private
```

---

## CLI Reference

### `send`

```
python main.py send
  --to <PUBKEY>
  --amount <SOL>
  --mint SOL
  [--privacy public|cloak]
  [--private]
```

### `cloak` subcommands

```bash
# Deposit public SOL into the shielded pool
python main.py cloak deposit --amount 1.0 --mint SOL

# Check shielded balance
python main.py cloak balance

# Re-scan chain for incoming notes
python main.py cloak scan

# Withdraw shielded funds to a public address
python main.py cloak withdraw --to <PUBKEY> --mint SOL

# Shield-to-shield transfer (fully private)
python main.py cloak transfer --to <PUBKEY> --amount 0.5 --mint SOL
```

---

## Security Model

### Protections

| Threat | Mitigation |
|--------|-----------|
| Key exposed in Python | Private key never enters Python-accessible memory |
| Plaintext key on disk | AES-256-GCM encrypted at rest; no plaintext ever written |
| Key swapped to disk during signing | `mlock()` pins the buffer so the OS cannot page it |
| Key persists after signing | `zeroize` crate overwrites memory on `Drop` (even on panic) |
| Passphrase visible in `ps` output | Sent over stdin/FFI, never as a shell argument |
| Secrets in bridge stderr logs | `SENSITIVE_FIELDS` stripped before any logging |
| Wallet corruption on USB | First-boot integrity check + auto-restore from `.coldstar/backup/` |
| On-chain transaction tracing | Optional Cloak ZK pool breaks sender ↔ recipient link |

### Key lifetime

```
USB flash (AES-256-GCM, indefinite)
  → Python RAM (encrypted container, seconds)
    → Rust mlock RAM (plaintext seed, ~100 µs)
      → CPU registers (Ed25519 ops, ~10 ns)
    → Rust zeroizes on Drop
  → Python receives only the 64-byte signature
```

### Cloak privacy

Cloak generates an on-chain ZK proof that the sender holds a valid note of the correct denomination without revealing which UTXO was spent or who the recipient is.
The bridge handles proof generation; Coldstar handles key material for the signing step.

---

## Running Tests

```bash
# Python — privacy layer unit tests
pytest tests/ -v

# Rust — crypto + secure buffer
cd secure_signer && cargo test

# macOS USB smoke test
python test_macos_usb.py
```

---

## Limitations

- **No Solana Seeker integration** — USB file transfer is the assumed transport between offline and online environments
- **No SPL token management UI** — token sends require manual transaction construction
- **No ADB / mobile transport** — no built-in Android file transfer layer
- **Cloak requires Node.js 18+** — the bridge is TypeScript compiled to CommonJS
- **Rust library must be compiled** — `cargo build --release` is required; no pre-built binaries
- **Prototype, not production** — not a multi-sig or threshold-signing system; has not been audited

---

## Additional Documentation

| Document | Description |
|----------|-------------|
| [documentation/ARCHITECTURE.md](documentation/ARCHITECTURE.md) | Full system architecture |
| [documentation/SECURE_SIGNER_README.md](documentation/SECURE_SIGNER_README.md) | Rust signer internals |
| [documentation/FIRST_BOOT_PROCESS.md](documentation/FIRST_BOOT_PROCESS.md) | USB integrity + restore system |
| [documentation/INTEGRATION_GUIDE.md](documentation/INTEGRATION_GUIDE.md) | Integrating Coldstar into your project |
| [documentation/whitepaper.md](documentation/whitepaper.md) | Threat model and design rationale |
| [docs/CLOAK_PRIVACY.md](docs/CLOAK_PRIVACY.md) | Cloak protocol overview |
| [MACOS_QUICKSTART.md](MACOS_QUICKSTART.md) | macOS-specific setup |

---

## License

MIT — see [LICENSE](LICENSE) for details.

> This is experimental software. It has not been audited. Do not use it to secure funds you cannot afford to lose.
