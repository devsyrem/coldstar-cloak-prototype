# Cloak Privacy Mode

Coldstar supports optional **Cloak** privacy for every send transaction.  
When enabled, funds travel through the [Cloak shielded pool](https://cloak.ag) using ZK proofs instead of plain on-chain transfers.

---

## Quick reference

```bash
# Send publicly (default)
coldstar send --to <PUBKEY> --amount 1.0 --mint SOL --privacy public

# Send privately through Cloak
coldstar send --to <PUBKEY> --amount 1.0 --mint SOL --privacy cloak

# Short flag
coldstar send --to <PUBKEY> --amount 0.5 --mint SOL --private

# If you omit --privacy / --private, Coldstar prompts:
#   Send publicly or privately with Cloak? [public/cloak]
```

```bash
# Deposit public SOL into shielded pool
coldstar cloak deposit --amount 1.0 --mint SOL

# Check shielded balance (reads encrypted local cache)
coldstar cloak balance

# Scan chain for new notes (updates local cache)
coldstar cloak scan

# Withdraw from shielded pool to a public address
coldstar cloak withdraw --to <PUBKEY> --amount 0.5 --mint SOL
coldstar cloak withdraw --to <PUBKEY> --mint SOL          # full withdrawal

# Export your viewing key (shows once — store safely)
coldstar cloak export-viewing-key

# Import a viewing key (e.g. to restore from backup)
coldstar cloak import-viewing-key

# Wipe local cache and perform a full rescan
coldstar cloak clear-cache-rescan
```

---

## How it works

### 1. Deposit

```
Your wallet  ──[public tx]──▶  Cloak pool contract
                                  ╰── issues encrypted UTXO note
```

- Coldstar calls `coldstar cloak deposit --amount X --mint MINT`.
- A regular on-chain transaction shields your funds into the Cloak program.
- The bridge returns an encrypted UTXO note and a **viewing key** (nk).
- Both are stored in an **argon2i + XSalsa20-Poly1305** encrypted local cache (`~/.coldstar/cloak_cache.enc`), using the same password as your wallet.

### 2. Private send (shield-to-shield transfer)

```
Your shielded notes  ──[ZK proof via relay]──▶  Recipient shielded notes
```

- Coldstar selects UTXOs from the encrypted cache.
- The TypeScript bridge constructs a ZK proof and sends it through the Cloak relay.
- `externalAmount = 0n` — no public on-chain debit/credit, only a shielded state change.
- Spent UTXOs are marked in the cache; a change UTXO is stored if applicable.

### 3. Withdraw

```
Your shielded notes  ──[ZK proof via relay]──▶  Public address
```

- For a **partial** withdrawal, the relay splits your note into the withdrawn amount and a change UTXO that stays shielded.
- For a **full** withdrawal, all spendable notes are consumed.

### 4. Scan

- `coldstar cloak scan` calls the Cloak indexer with your viewing key.
- New notes sent to you (by others, or as change) appear in your local cache.
- Run after any deposit or receive operation to see an up-to-date balance.

---

## Viewing keys

A **viewing key** (nk) lets you read (but not spend) your shielded notes.

| Action | Command |
|---|---|
| Back up | `coldstar cloak export-viewing-key` |
| Restore | `coldstar cloak import-viewing-key` |

**Keep your viewing key secret.** Anyone who holds it can see your shielded balance and transaction history — they cannot spend funds.

---

## Security model

| Threat | Cloak | Public (no Cloak) |
|---|---|---|
| On-chain amount visible | No (shielded) | Yes |
| Sender/receiver linkable on-chain | Reduced | Yes |
| Relay can see transaction graph | Yes | N/A |
| Coldstar node can see amounts | Yes (via viewing key) | Yes |
| Theft without private key | Not possible | Not possible |

**Important limitations:**

- Privacy reduces — but does not eliminate — linkability. Timing analysis, deposit/withdrawal amounts, and relay-side metadata can still leak information.
- The Cloak relay is a trusted third party for transaction routing. Use a relay you trust.
- The default relay is `https://api.cloak.ag`. You can override `CLOAK_RELAY_URL` in `config.py`.
- ZK proof generation can take up to 60 seconds on slower machines.

---

## Configuration (`config.py`)

| Constant | Default | Description |
|---|---|---|
| `CLOAK_ENABLED` | `True` | Enable/disable Cloak feature |
| `CLOAK_NETWORK` | `"mainnet"` | `mainnet`, `devnet`, `testnet`, `localnet` |
| `CLOAK_PROGRAM_ID` | `zh1eL…` | Cloak program address |
| `CLOAK_RELAY_URL` | `https://api.cloak.ag` | Relay endpoint |
| `CLOAK_DEFAULT_PRIVACY_MODE` | `"public"` | Default if user does not specify |
| `CLOAK_LOCAL_CACHE_PATH` | `~/.coldstar/cloak_cache.enc` | Encrypted UTXO cache location |

---

## Architecture

```
main.py  (CLI argparse)
  │
  ├── src/privacy/cli.py          resolve_privacy_mode(), cmd_send(), cmd_cloak_*()
  │
  ├── src/privacy/public_provider.py   PublicSolanaProvider  (existing on-chain path)
  │
  └── src/privacy/cloak_provider.py   CloakPrivacyProvider
        │  stdin JSON ──▶ subprocess ──▶ stdout JSON
        └── cloak_bridge/            (Node.js TypeScript bridge)
              src/commands/deposit.ts
              src/commands/withdraw.ts
              src/commands/transfer.ts
              src/commands/scan.ts

Local encrypted cache:  ~/.coldstar/cloak_cache.enc
  argon2i + XSalsa20-Poly1305 — same primitive as wallet keypair storage
```

The TypeScript bridge is called as a subprocess. All sensitive data (wallet ciphertext, password) is passed through **stdin only** — never via command-line arguments.

---

## Building the TypeScript bridge

```bash
cd cloak_bridge
npm install
npm run build          # emits dist/index.cjs
```

The Python provider falls back to `tsx src/index.ts` if the compiled bundle does not exist (development mode).

---

## Running tests

```bash
python3 -m pytest tests/test_privacy_mode.py \
                  tests/test_cloak_config.py \
                  tests/test_cloak_cache.py \
                  tests/test_privacy_logging.py \
                  tests/test_public_send_path.py \
                  tests/test_cloak_provider.py -v
```
