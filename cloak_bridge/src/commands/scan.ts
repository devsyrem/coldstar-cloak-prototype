/**
 * Scan command – decrypt chain notes with the viewing key to rebuild
 * the local UTXO/balance state.
 *
 * Flow (Cloak SDK §6.7):
 *   scanTransactions() iterates over all on-chain notes encrypted under
 *   the program and tries to decrypt each one using the provided nk.
 *   Successfully decrypted notes represent UTXOs belonging to the user.
 *
 * Security
 * --------
 * - nk (viewing key nullifier key) is never logged or echoed.
 * - Only the summary (totals, tx count) is written to stdout.
 * - Raw note payloads are not forwarded to Python; only the resulting
 *   serialized UTXO records are returned for encrypted storage.
 */

import { Connection, PublicKey } from "@solana/web3.js";
import {
  CLOAK_PROGRAM_ID,
  NATIVE_SOL_MINT,
  scanTransactions,
  toComplianceReport,
  serializeUtxo,
} from "@cloak.dev/sdk";

import type { ScanCommand, BridgeReply, SerializedUtxo } from "../types.js";

export async function handleScan(cmd: ScanCommand): Promise<BridgeReply> {
  const connection = new Connection(cmd.rpc_url, "confirmed");
  const programId = new PublicKey(cmd.program_id);
  const nkBytes = Buffer.from(cmd.nk_hex, "hex");

  const scanResult = await scanTransactions({
    connection,
    programId,
    viewingKeyNk: nkBytes,
    walletPublicKey: cmd.wallet_pubkey,
    untilSignature: cmd.until_signature ?? undefined,
    batchSize: 50,
    onStatus: (s: string) => process.stderr.write(`[scan] ${s}\n`),
    onProgress: (done: number, total: number) =>
      process.stderr.write(`[scan] ${done}/${total}\n`),
  });

  const report = toComplianceReport(scanResult);

  // Build JSON-safe summary (no secrets)
  const summary: Record<string, unknown> = {
    total_deposits: scanResult.summary.totalDeposits.toString(),
    total_withdrawals: scanResult.summary.totalWithdrawals.toString(),
    total_fees: scanResult.summary.totalFees.toString(),
    net_change: scanResult.summary.netChange.toString(),
    transaction_count: scanResult.summary.transactionCount,
    final_balance: scanResult.summary.finalBalance.toString(),
  };

  // NOTE: scanTransactions returns historical records but not live UTXOs
  // directly.  The balance is reconstructed from deposit/withdrawal history.
  // We return the summary and last cursor; Python updates its cache accordingly.
  // For a full UTXO set, a deposit creates a UTXO record that Python stores
  // encrypted after the deposit command.

  return {
    success: true,
    summary,
    last_signature: scanResult.lastSignature,
    last_ts_ms: Date.now(),
    new_utxos: [],   // UTXOs are managed via deposit/withdraw returns
  };
}
