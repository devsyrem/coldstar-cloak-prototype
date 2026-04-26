# Coldstar

> Experimental software. Coldstar is a proof-of-concept Solana cold-wallet workflow built around a disposable USB drive, an offline signing environment, and a Rust signing core that keeps private keys out of Python memory.

## What Coldstar Is

Coldstar turns a normal USB drive into an offline Solana signing workspace. The USB is used for:

- storing the encrypted wallet container
- carrying unsigned transactions into the offline environment
- carrying signed transactions back out
- optionally booting a minimal offline Alpine-based environment on x86_64 hardware

Coldstar is designed around one core constraint: the private key should only exist in volatile memory, only for the time needed to sign, and should be zeroized immediately after use.

## What This Repository Contains

- a Python CLI and TUI for wallet setup, device detection, transaction preparation, and broadcasting
- a Rust secure signer in `secure_signer/` for encrypted container handling and secure Ed25519 signing
- USB-flashing and offline image build logic in `src/iso_builder.py`
- platform-specific installation helpers for Windows, macOS, and Linux
- implementation docs for first boot, USB handling, and backend architecture

## Current Status

Coldstar is useful for development, security review, and prototype cold-storage workflows. It is not polished consumer software and it is not a substitute for a mature audited hardware wallet product.

### What Works in This Codebase

- USB detection on Windows, macOS, and Linux
- wallet generation on USB
- encrypted wallet storage
- secure signing through the Rust FFI layer
- SOL transfer transaction creation and submission
- offline image creation for a minimal signing environment
- first-boot integrity checks and backup restoration for wallet files on USB

### Important Limitations

- no native Solana Seeker integration is implemented in this repo
- no direct ADB or mobile transport layer is implemented
- no SPL token management flow is fully documented in the main CLI path
- this workflow assumes a technically capable operator who can verify device paths and offline handling steps

## High-Level Workflow

Coldstar is easiest to understand as two connected environments.

### 1. Online Environment

The online machine is responsible for:

- checking balances over Solana RPC
- fetching blockhashes
- creating unsigned transactions
- broadcasting signed transactions

### 2. Offline Environment

The offline machine or booted USB environment is responsible for:

- holding the encrypted wallet container
- prompting for the wallet passphrase
- decrypting only inside the Rust secure signer
- producing a signature and signed transaction

### 3. Transfer Medium

The USB drive carries:

- `wallet/keypair.json` as the encrypted key container
- `wallet/pubkey.txt` as the public address
- unsigned payloads in `inbox/`
- signed payloads in `outbox/`

## Architecture

At runtime, the system is split into a Python orchestration layer and a Rust signing layer.

### Python Layer

- `main.py`: entrypoint and menu flow
- `src/usb.py`: USB detection, mounting, unmounting, and first-boot integrity checks
- `src/iso_builder.py`: builds the offline image and prepares USB structure
- `src/wallet.py`: wallet generation, encrypted wallet loading, and signer bootstrap
- `src/transaction.py`: unsigned transaction creation and secure signing orchestration
- `src/network.py`: Solana JSON-RPC communication over `httpx`
- `src/tui_app.py` and `tui_wallet.py`: terminal UI layer

### Rust Layer

The Rust crate in `secure_signer/` is the security-critical component.

It is responsible for:

- deriving an encryption key from the passphrase
- decrypting the wallet container
- locking sensitive memory where supported with `mlock` or the platform equivalent
- signing the transaction message with Ed25519
- zeroizing sensitive buffers on completion

The Python code delegates the sensitive operation through `python_signer_example.py`, which loads the compiled Rust shared library by FFI.

## Security Model

Coldstar aims to minimize private-key exposure rather than eliminate all operational risk.

### Storage

- wallet secrets are stored as encrypted JSON, not plaintext keypairs
- the public key is stored separately in `wallet/pubkey.txt`
- backup copies are kept in `.coldstar/backup/` on the same USB for resilience, not for stronger secrecy

### Signing

- the unsigned transaction is assembled in Python
- the encrypted wallet container is passed to Rust
- Rust decrypts and signs in its own memory space
- the private key is not intended to enter Python memory during secure signing
- buffers are zeroized after use

### First-Boot Integrity Protection

Whenever the USB is mounted, Coldstar checks that critical wallet files exist and are not empty. If the wallet files are missing or corrupted, it attempts restoration from `.coldstar/backup/`.

This is implemented in the USB manager and runs automatically during mount operations.

## Requirements

### Host Requirements

- Python 3.8+
- Rust toolchain with Cargo
- around 2 GB free disk space for dependencies and build artifacts
- one spare USB drive for testing and flashing

### Platform Notes

- Windows: PowerShell scripts are included
- macOS: USB handling uses `diskutil`
- Linux: USB handling uses tools such as `lsblk`, `mount`, `umount`, and filesystem utilities

## Installation

### Clone the Repository

```bash
git clone https://github.com/devsyrem/coldstar.git
cd coldstar
```

### Fast Install

#### macOS and Linux

```bash
chmod +x install.sh
./install.sh
```

#### Windows PowerShell

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1
```

The install scripts are intended to:

- verify Python
- verify Rust
- install Python dependencies
- build the Rust signing components
- leave the repo ready to run

### Manual Install

#### 1. Install Python

macOS:

```bash
brew install python@3.11
```

Linux example:

```bash
sudo apt update
sudo apt install python3 python3-pip
```

Windows example:

```powershell
winget install Python.Python.3.11
```

#### 2. Install Rust

```bash
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh
```

#### 3. Install Python Dependencies

```bash
pip install -r local_requirements.txt
```

#### 4. Build the Rust Signer

```bash
cd secure_signer
cargo build --release
cd ..
```

If you want the shared library used by FFI, build the signer in the standard release target so `python_signer_example.py` can discover it under `secure_signer/target/release/`.

## Running Coldstar

### CLI Entry Point

```bash
python main.py
```

On startup, Coldstar:

- initializes the wallet, USB, network, transaction, and image-builder managers
- checks Solana RPC connectivity
- scans for removable USB devices
- shows one of three states:
    - no USB detected
    - USB detected and not yet mounted as a wallet
    - mounted wallet, which hands off to the TUI flow

## Creating a Cold Wallet USB

The guided flow exposed by `main.py` is:

1. Detect the removable USB device.
2. Confirm destructive flashing.
3. Build the offline image through `ISOBuilder.build_complete_iso()`.
4. Flash or prepare the USB with wallet directories.
5. Generate a Solana keypair on the USB.
6. Encrypt the wallet container with a user passphrase.
7. Save the public key for funding and transaction creation.

### The 7-Step Build and Flash Flow

The builder logic is centered in `src/iso_builder.py`.

1. Download Alpine minirootfs on Unix-like systems.
2. Extract the filesystem.
3. Configure the offline OS and blacklist networking modules.
4. Prepare the Python environment for first boot.
5. Create the bootable image payload.
6. Flash or prepare the USB filesystem.
7. Generate the wallet directly on the USB.

### USB Layout After Setup

```text
USB_ROOT/
├── wallet/
│   ├── keypair.json
│   └── pubkey.txt
├── inbox/
├── outbox/
└── .coldstar/
        ├── last_boot_id
        └── backup/
                ├── keypair.json
                └── pubkey.txt
```

### What `keypair.json` Contains

Depending on the path used, the encrypted wallet container contains fields such as:

- `salt`
- `nonce`
- `ciphertext`
- encryption metadata

The plaintext private key should never be written to disk as part of the intended secure flow.

## Offline Signing Flow

The operational model is:

1. Fund the address from `wallet/pubkey.txt`.
2. On the online machine, create an unsigned transaction using the public key and recent blockhash.
3. Move the unsigned payload to the offline Coldstar USB or offline environment.
4. Unlock the wallet with the passphrase.
5. Sign through the Rust secure signer.
6. Move the signed payload back to the online machine.
7. Broadcast through Solana RPC.

### Backend Call Flow

The key backend path is:

1. `main.py` orchestrates the user action.
2. `src/transaction.py` creates the unsigned transaction bytes with `solders`.
3. `TransactionManager.sign_transaction_secure()` serializes the transaction message.
4. `python_signer_example.py` calls into the Rust shared library.
5. Rust decrypts the container, signs, zeroizes, and returns only public signing output.
6. Python reassembles the signed transaction and can submit it through `src/network.py`.

## Using Coldstar With a Solana Seeker Over a Debug Cable

This repository does not contain native Seeker support, ADB commands, or a mobile integration layer. If you want to use a Solana Seeker as the online companion device, treat that workflow as manual and experimental.

### What Is Realistically Supported Today

Coldstar supports file-based transaction transfer. That means the supported primitive is:

- create unsigned payload
- move file into offline signing environment
- retrieve signed payload
- broadcast signed transaction from an online environment

If your Seeker developer workflow exposes storage or file transfer over a debug cable, you can use that cable as a transport mechanism. Coldstar itself does not know or care whether the file arrived by laptop, Android file transfer, ADB, or removable storage sync.

### Practical Seeker Workflow

1. Use Coldstar on a desktop or laptop to create and manage the cold-wallet USB.
2. Use the Seeker only as the online companion that prepares or submits transactions.
3. Transfer unsigned transaction data between the Seeker-connected machine and the Coldstar USB using your debug-cable workflow.
4. Sign offline inside Coldstar.
5. Return the signed payload to the Seeker-connected machine for submission.

### Important Caveat

Because there is no built-in Seeker transport implementation in this repo, any debug-cable workflow should be documented by you as an operational procedure, not assumed to be an application feature.

## How the Backend Works

### `main.py`

This is the application coordinator. It wires together:

- `WalletManager`
- `USBManager`
- `SolanaNetwork`
- `TransactionManager`
- `ISOBuilder`

It also decides which menu is shown based on detected devices and whether the current mount contains a wallet.

### `src/usb.py`

This module handles:

- Windows USB enumeration through PowerShell and WMIC fallback
- macOS USB enumeration through `diskutil`
- Linux USB enumeration through block-device inspection
- device path validation
- mount and unmount operations
- first-boot integrity checks and automatic restoration of wallet files

### `src/iso_builder.py`

This is the offline-environment builder. It:

- prepares the filesystem tree
- disables networking on the offline image
- creates first-boot setup scripts
- copies signing helpers into the image
- writes or extracts the payload onto USB
- generates the wallet on the mounted USB

### `src/wallet.py`

This module is responsible for:

- generating new Solana keypairs
- encrypting wallets
- loading encrypted wallet containers
- initializing the Rust signer as a required dependency

The code currently treats the Rust signer as mandatory for the intended secure path.

### `src/transaction.py`

This module:

- validates sender, recipient, and amount
- creates transfer instructions with `solders`
- assembles unsigned transactions
- calls the Rust signer for secure signing
- reconstructs a signed transaction for broadcast

### `src/network.py`

This is a thin JSON-RPC client over `httpx`. It handles:

- health checks
- balance lookups
- latest blockhash retrieval
- rent-exemption queries
- transaction submission
- signature confirmation
- airdrop requests for development flows

### `secure_signer/`

This crate is the backend security boundary. It uses Rust to reduce the risk of accidental key exposure in the Python layer.

At a high level, the signer:

- loads the encrypted container
- derives a key from the passphrase
- decrypts the secret material
- stores it in a secure buffer
- signs the message
- zeroizes memory and returns the signature output

## macOS USB Notes

Coldstar has explicit macOS support.

- USB detection uses `diskutil list -plist external`
- mount operations use `diskutil mount`
- unmount operations use `diskutil unmount`
- flashing paths use `/dev/rdisk*` for faster writes where appropriate

See `MACOS_QUICKSTART.md` and `MACOS_USB_SUPPORT.md` for platform-specific details.

## Development and Debugging

### Useful Commands

Run the app:

```bash
python main.py
```

Run the macOS USB smoke test:

```bash
python test_macos_usb.py
```

Build the Rust signer directly:

```bash
cd secure_signer
cargo build --release
```

Run Rust tests:

```bash
cd secure_signer
cargo test
```

### Where to Debug by Concern

- USB detection and mount issues: `src/usb.py`
- image-build or flash issues: `src/iso_builder.py`
- wallet encryption or load issues: `src/wallet.py`
- secure signing issues: `src/transaction.py`, `python_signer_example.py`, and `secure_signer/src/`
- RPC and broadcast issues: `src/network.py`

## Troubleshooting

### Rust signer not found

Build it:

```bash
cd secure_signer
cargo build --release
```

### macOS USB not detected

- run `diskutil list`
- verify the device is external
- retry with a known-good removable drive

### Linux or macOS permission failures during flashing

Use elevated privileges only for the flashing step when required.

### Wallet file appears missing or empty

Mount the USB normally and let the first-boot integrity check run. Coldstar may restore the wallet files from `.coldstar/backup/` automatically.

## Repository Guide

- `main.py`: CLI entrypoint
- `src/`: Python application code
- `secure_signer/`: Rust secure signer crate and FFI library
- `documentation/`: supporting design and implementation docs
- `output/`: generated images and artifacts

## Additional Documentation

- `documentation/ARCHITECTURE.md`
- `documentation/INSTALL.md`
- `documentation/FIRST_BOOT_PROCESS.md`
- `documentation/INTEGRATION_GUIDE.md`
- `MACOS_USB_SUPPORT.md`
- `MACOS_QUICKSTART.md`
- `STEP7_VISUAL_GUIDE.md`

## Operational Reminder

Coldstar reduces risk when used correctly, but it does not remove the need for disciplined operator behavior. The main failure modes are still procedural:

- flashing the wrong disk
- leaking the wallet passphrase
- moving unsigned or signed payloads through an unsafe process
- misunderstanding what is and is not actually offline

Treat the USB as sensitive, verify addresses before funding, and verify the exact transaction you are signing before broadcasting.
│  │ ⚠️ NO PLAINTEXT KEY IN PYTHON MEMORY     │                  │
│  └──────────────────────────────────────────┘                  │
└─────────────────────────────────────────────────────────────────┘
              ↓ (FFI call: Python → Rust)
┌─────────────────────────────────────────────────────────────────┐
│ HARDWARE: System RAM - Rust Memory Space (Isolated)             │
├─────────────────────────────────────────────────────────────────┤
│  Step 2: Passphrase Entry                                      │
│  ┌──────────────────────────────────────────┐                  │
│  │ User types passphrase                    │                  │
│  │ → Passed to Rust via FFI                 │                  │
│  │ → Copied into Rust String                │                  │
│  └──────────────────────────────────────────┘                  │
│              ↓                                                  │
│  Step 3: Key Re-Derivation (Argon2id)                          │
│  ┌──────────────────────────────────────────┐                  │
│  │ Rust Secure Buffer (mlock'd):            │                  │
│  │                                           │                  │
│  │ Argon2id(passphrase, salt) →             │                  │
│  │   32-byte AES-256 key                    │ ← PLAINTEXT HERE │
│  │                                           │                  │
│  │ • mlock() called - RAM locked            │                  │
│  │ • Cannot be swapped to disk              │                  │
│  │ • Python CANNOT access this memory       │                  │
│  └──────────────────────────────────────────┘                  │
│              ↓                                                  │
│  Step 4: AES-256-GCM Decryption                                │
│  ┌──────────────────────────────────────────┐                  │
│  │ CPU decrypts in Rust mlock'd buffer:     │                  │
│  │                                           │                  │
│  │ Ciphertext (48 bytes) →                  │                  │
│  │   AES-GCM-Decrypt(key, nonce) →          │                  │
│  │     32-byte Ed25519 seed                 │ ← PLAINTEXT HERE │
│  │                                           │                  │
│  │ • Plaintext key ONLY in locked RAM       │                  │
│  │ • NEVER copied to Python                 │                  │
│  │ • NEVER written to disk                  │                  │
│  │ • NEVER in swap file                     │                  │
│  └──────────────────────────────────────────┘                  │
│              ↓                                                  │
│  Step 5: Ed25519 Signature Generation                          │
│  ┌──────────────────────────────────────────┐                  │
│  │ CPU executes Ed25519 signing:            │                  │
│  │                                           │                  │
│  │ Private Key (32 bytes) +                 │ ← PLAINTEXT HERE │
│  │ Transaction Message (N bytes) →          │                  │
│  │   CPU Ed25519 ops →                      │                  │
│  │     64-byte signature                    │                  │
│  │                                           │                  │
│  │ • Signing in CPU registers + L1 cache    │                  │
│  │ • Private key in mlock'd RAM             │                  │
│  │ • Duration: ~100 microseconds            │                  │
│  └──────────────────────────────────────────┘                  │
│              ↓                                                  │
│  Step 6: Immediate Zeroization                                 │
│  ┌──────────────────────────────────────────┐                  │
│  │ Rust Drop trait executes:                │                  │
│  │                                           │                  │
│  │ Private key buffer → 0x00000000000000    │                  │
│  │ Derived AES key → 0x00000000000000       │                  │
│  │ Passphrase → 0x00000000000000            │                  │
│  │                                           │                  │
│  │ • Guaranteed even on panic               │                  │
│  │ • munlock() called - RAM unlocked        │                  │
│  │ • Memory returned to OS                  │                  │
│  └──────────────────────────────────────────┘                  │
│              ↓ (only signature returned)                        │
└─────────────────────────────────────────────────────────────────┘
              ↓ (FFI return: Rust → Python)
┌─────────────────────────────────────────────────────────────────┐
│ HARDWARE: System RAM - Python Memory Space                      │
├─────────────────────────────────────────────────────────────────┤
│  ┌──────────────────────────────────────────┐                  │
│  │ Python receives:                         │                  │
│  │ • 64-byte signature (PUBLIC)             │ ✓ SAFE           │
│  │ • Transaction with signature attached    │ ✓ SAFE           │
│  │                                          │                  │
│  │ ⚠️ Private key NEVER entered Python      │                  │
│  └──────────────────────────────────────────┘                  │
└─────────────────────────────────────────────────────────────────┘
```

### Memory Protection Mechanisms

#### **mlock() - Preventing Swap to Disk**

```
Normal RAM page:                   mlock'd RAM page:
┌──────────────┐                  ┌──────────────┐
│ RAM (active) │                  │ RAM (locked) │
└──────┬───────┘                  └──────────────┘
       │ OS may swap                     ↑
       ↓                                  │
┌──────────────┐                   Cannot be moved
│ Swap file on │                   to disk by OS
│ disk/SSD     │
└──────────────┘

Private keys ONLY in mlock'd pages → Never touch persistent storage
```

#### **Memory Zeroization**

```
Before Zeroization:         After Zeroization:
RAM Address: 0x7F3A8000     RAM Address: 0x7F3A8000
┌──────────────────────┐    ┌──────────────────────┐
│ 0x42 (private key)   │    │ 0x00 (zeroed)        │
│ 0x8F                 │    │ 0x00                 │
│ 0xA7                 │    │ 0x00                 │
│ ...  (32 bytes)      │    │ ...  (32 bytes)      │
└──────────────────────┘    └──────────────────────┘

• Overwrites with zeros before deallocation
• Prevents recovery from heap analysis
• Protects against cold boot attacks (partially)
```

#### **Process Memory Isolation**

```
┌────────────────────────────────────────────────────┐
│ Operating System (Kernel Space)                    │
├────────────────────────────────────────────────────┤
│                                                    │
│  ┌─────────────────┐      ┌──────────────────┐    │
│  │ Python Process  │      │ Other Processes  │    │
│  │ PID: 1234       │      │ PID: 5678, ...   │    │
│  ├─────────────────┤      └──────────────────┘    │
│  │ Python heap     │             ↑                 │
│  │ (encrypted data)│             │                 │
│  └────────┬────────┘             │                 │
│           │ FFI call             │                 │
│           ↓                      │                 │
│  ┌─────────────────┐             │                 │
│  │ Rust library    │             │                 │
│  │ (same process)  │             │                 │
│  ├─────────────────┤             │                 │
│  │ mlock'd buffer  │      ← OS blocks access       │
│  │ (plaintext key) │             │                 │
│  └─────────────────┘             │                 │
│                                  │                 │
│  • Rust memory isolated from Python by design     │
│  • mlock'd pages protected by OS kernel            │
│  • Other processes cannot access this memory       │
└────────────────────────────────────────────────────┘
```

### Data States Across Hardware

| Location | Data State | Duration | Hardware |
|----------|-----------|----------|----------|
| **USB NAND Flash** | Encrypted | Permanent (until deleted) | Non-volatile flash memory |
| **USB → Computer** | Encrypted | Microseconds (transfer) | USB bus, PCIe controller |
| **Python RAM** | Encrypted | Seconds (during signing) | DRAM (swappable) |
| **Rust mlock'd RAM** | **PLAINTEXT** | **~100 microseconds** | **DRAM (locked, non-swappable)** |
| **CPU Registers/Cache** | **PLAINTEXT** | **~10 nanoseconds** | **L1/L2 cache, registers** |
| **Network transmission** | Signature only | N/A | Never contains private key |

### Security Guarantees

✅ **What is protected:**
- Private key never stored in plaintext on any persistent storage
- Private key never exists in Python-accessible memory
- Private key automatically erased after signing (even on crash/panic)
- Private key cannot be swapped to disk during signing
- Encrypted container can be safely copied, backed up, or transmitted

⚠️ **What is NOT protected against:**
- Memory dumps while private key is in RAM (requires root access + precise timing)
- Compromised operating system with kernel-level access
- Hardware keyloggers capturing passphrase
- Cold boot attacks (if RAM is physically extracted within seconds)
- Physical tampering with CPU/RAM hardware

📖 **See [SECURE_SIGNER_README.md](documentation/SECURE_SIGNER_README.md) for detailed information on the Rust-based secure signer implementation.**

### Key Differences from Hardware Wallets

| Aspect | Hardware Wallet | Coldstar |
|--------|----------------|----------|
| **Persistent key storage** | Yes (secure element) | No (RAM only during signing) |
| **Physical attack surface** | Permanent device | Disposable USB + computer RAM |
| **Decryption location** | Inside secure chip | System RAM (mlock'd) |
| **Key lifetime** | Years | Microseconds |
| **Supply chain risk** | High (proprietary hardware) | Low (commodity USB + open source) |
| **OS compromise impact** | Protected by hardware | Vulnerable |

---

## Supported Use Cases

Coldstar is asset-agnostic and designed to support modern on-chain workflows, including:

* Native Solana transactions
* SPL tokens
* Stablecoins
* Tokenized commodities (e.g. PAXG)
* Tokenized equities (xStocks)
* Custom program instructions
* Solana staking and delegation

All assets are handled under the same cold-signing security model.

---

## Why Coldstar Exists

Hardware wallets improved security, but introduced new problems:

* Permanent key storage
* Vendor trust assumptions
* Firmware and supply-chain risk
* Poor automation support
* Manual, GUI-driven workflows

Coldstar removes the concept of a permanent trusted device entirely.

Any USB drive can be:

* Rotated
* Destroyed
* Replaced
* Treated as disposable

There are no serial numbers, proprietary chips, or vendor lock-in.

📖 **See [whitepaper.md](documentation/whitepaper.md) for the complete technical whitepaper and theoretical foundations.**

---

## Threat Model and Assumptions

Coldstar is explicit about its security boundaries.

It protects against:

* Long-lived key exposure
* Firmware backdoors
* Hardware supply-chain manipulation
* Persistent device compromise
* Seizure or fingerprinting of signing hardware

It assumes:

* The user controls their operating system
* The runtime environment is not fully compromised
* Users are capable of auditing and understanding CLI-based tooling

Coldstar does not attempt to hide these assumptions behind hardware abstractions.

---

## First Instance Boot Process

**New Feature:** Automatic file integrity and restoration system.

Every time you plug your USB cold wallet into a machine, Coldstar automatically:

* ✅ Detects if this is the first time on this machine/session
* ✅ Verifies all critical wallet files (keypair.json, pubkey.txt)
* ✅ Restores missing or corrupted files from backup (if needed)
* ✅ Creates/updates backups of valid files
* ✅ Updates boot instance markers

**This is not a restoration function** - it's an intelligent boot detection mechanism that ensures wallet integrity across different machines and reboots.

### How It Works

1. **Boot Detection:** Generates unique boot instance ID from machine hostname + process + timestamp
2. **File Verification:** Checks critical files for existence and corruption (0-byte detection)
3. **Smart Restoration:** Only restores files if actually missing or corrupted
4. **Automatic Backups:** Creates backups in `.coldstar/backup/` directory on USB

### Storage Structure

```
USB Drive
├── wallet/
│   ├── keypair.json          # Encrypted private key
│   └── pubkey.txt             # Public address
├── inbox/                     # Unsigned transactions
├── outbox/                    # Signed transactions  
└── .coldstar/                 # Hidden system directory
    ├── last_boot_id           # Boot instance tracker
    └── backup/                # Automatic backups
        ├── keypair.json
        └── pubkey.txt
```

### Benefits

* **Zero User Intervention** - Everything happens automatically
* **Cross-Machine Compatibility** - USB works seamlessly on any machine
* **Corruption Detection** - Catches file system errors immediately
* **Protection Against Accidents** - Files can be recovered from backup
* **Performance Optimized** - Only runs when needed

📖 **Documentation:**
- [FIRST_BOOT_PROCESS.md](documentation/FIRST_BOOT_PROCESS.md) - Detailed technical specification
- [FIRST_BOOT_IMPLEMENTATION.md](documentation/FIRST_BOOT_IMPLEMENTATION.md) - Implementation details and code walkthrough
- [FIRST_BOOT_QUICKSTART.md](documentation/FIRST_BOOT_QUICKSTART.md) - Quick start guide for users
- [STEP7_VISUAL_GUIDE.md](STEP7_VISUAL_GUIDE.md) - Visual guide to the 7-step USB flash process with automatic wallet generation
- [STEP7_QUICK_REFERENCE.md](STEP7_QUICK_REFERENCE.md) - Quick reference for Step 7 implementation

---

## Comparison

Coldstar compared to traditional hardware wallets:

* No permanent signing device
* No secure element
* No firmware approval process
* No vendor trust anchor
* Full automation support
* Deterministic and scriptable workflows

Compared to open-source hardware wallets, Coldstar removes the final dependency: the device itself.

---

## CLI-First by Design

Coldstar is built for:

* Headless environments
* CI/CD pipelines
* Automated trading systems
* Air-gapped workflows
* Deterministic scripting

This is not a consumer wallet and does not aim to be one.

There is no GUI dependency, browser extension, or background daemon.

---

## Intended Audience

Coldstar is built for:

* Developers signing complex transactions
* Traders managing significant on-chain value
* Operators who require explicit control
* Security-conscious users who understand their environment

It is not intended for beginners or retail-first UX.

---

## Open Source and Verifiability

Coldstar is designed to be:

* Fully inspectable
* Deterministically buildable
* Auditable by design

Security claims are meant to be verifiable, not trusted.

📖 **Integration Documentation:**
- [INTEGRATION_GUIDE.md](documentation/INTEGRATION_GUIDE.md) - Guide for integrating Coldstar into your projects
- [INTEGRATION_STATUS.md](documentation/INTEGRATION_STATUS.md) - Current integration status and compatibility
- [RUST_INTEGRATION_COMPLETE.md](documentation/RUST_INTEGRATION_COMPLETE.md) - Rust signer integration details

📖 **Project Status:**
- [PROJECT_COMPLETE.md](documentation/PROJECT_COMPLETE.md) - Project completion status and milestones
- [DELIVERABLES.md](documentation/DELIVERABLES.md) - Project deliverables and roadmap

---

## Repository Structure (example)

```
cli/        Core command-line interface
crypto/     Key generation, encryption, memory handling
signing/    Transaction signing logic
docs/       Architecture, threat model, design notes
scripts/    Automation and example workflows
```

---

## Development and Testing

For development and testing:
- [test_first_boot.py](test_first_boot.py) - First boot functionality tests
- [test_transaction.py](test_transaction.py) - Transaction signing tests

**Legacy Setup Scripts:**
- **Windows:** [quickstart.ps1](quickstart.ps1) - PowerShell setup script (requires Rust/Python pre-installed)
- **Linux/Mac:** [quickstart.sh](quickstart.sh) - Bash setup script (requires Rust/Python pre-installed)

---

## Disclaimer

Users are responsible for understanding the risks, verifying the code, and operating within the documented security assumptions.

---

## License

Open-source. See the LICENSE file for details.

---


#
#
