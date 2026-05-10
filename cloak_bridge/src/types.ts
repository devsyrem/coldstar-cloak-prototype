/**
 * Cloak Bridge – shared TypeScript types for all bridge commands.
 *
 * Security notes
 * --------------
 * - Fields marked SENSITIVE must never appear in console.error / process.stderr.
 * - The bridge must call process.exit(0) on success, process.exit(1) on failure.
 * - All amounts are bigint throughout; convert only at the JSON boundary.
 */

/** Fields that must never be logged. */
export const SENSITIVE_FIELDS = new Set([
  "password",
  "nk_hex",
  "serialized_hex",
  "serialized_utxos",
  "ciphertext",
  "salt",
  "secretKey",
]);

// ── inbound command ──────────────────────────────────────────────────────────

export interface BaseCommand {
  command:
    | "deposit"
    | "withdraw"
    | "transfer"
    | "scan"
    | "export_viewing_key";
  rpc_url: string;
  program_id: string;
  relay_url?: string;
  network: "mainnet" | "devnet" | "testnet" | "localnet";
}

export interface EncryptedContainer {
  version: number;
  algo: string;
  salt: string;     // hex
  nonce: string;    // hex
  ciphertext: string; // hex
}

// Deposit: externalAmount > 0 (send public SOL into shielded pool)
export interface DepositCommand extends BaseCommand {
  command: "deposit";
  from_pubkey: string;
  amount_lamports: number; // parsed to bigint in handler
  mint: string;
  encrypted_container: EncryptedContainer;
  password: string; // SENSITIVE
}

// Withdraw: externalAmount < 0 (pull shielded funds to public address)
export interface WithdrawCommand extends BaseCommand {
  command: "withdraw";
  from_pubkey: string;
  to_pubkey: string;
  amount_lamports: number | null; // null = full withdrawal
  mint: string;
  nk_hex: string; // SENSITIVE
  serialized_utxos: string[]; // SENSITIVE
  utxo_mints: string[];
  encrypted_container: EncryptedContainer;
  password: string; // SENSITIVE
}

// Transfer: externalAmount === 0 (shield-to-shield)
export interface TransferCommand extends BaseCommand {
  command: "transfer";
  from_pubkey: string;
  to_pubkey: string;
  amount_lamports: number;
  mint: string;
  nk_hex: string; // SENSITIVE
  serialized_utxos: string[]; // SENSITIVE
  utxo_mints: string[];
  encrypted_container: EncryptedContainer;
  password: string; // SENSITIVE
}

// Scan: decrypt chain notes with viewing key
export interface ScanCommand extends BaseCommand {
  command: "scan";
  wallet_pubkey: string;
  nk_hex: string; // SENSITIVE
  until_signature?: string | null;
}

export type BridgeCommand =
  | DepositCommand
  | WithdrawCommand
  | TransferCommand
  | ScanCommand;

// ── outbound reply ───────────────────────────────────────────────────────────

export interface SerializedUtxo {
  serialized_hex: string; // SENSITIVE – 128 bytes as hex
  mint: string;
  amount_lamports: number; // lamports as plain number for JSON
  leaf_index: number | null;
  commitment_hex: string | null;
  spent: false;
}

export interface BridgeSuccess {
  success: true;
  signature?: string;
  nk_hex?: string;         // SENSITIVE – returned only on first deposit
  output_utxos?: SerializedUtxo[];
  change_utxos?: SerializedUtxo[];
  spent_commitments?: string[];
  leaf_index?: number;
  summary?: Record<string, unknown>;
  last_signature?: string;
  last_ts_ms?: number;
  new_utxos?: SerializedUtxo[];
}

export interface BridgeFailure {
  success: false;
  error: string;
  retryable?: boolean;
}

export type BridgeReply = BridgeSuccess | BridgeFailure;
