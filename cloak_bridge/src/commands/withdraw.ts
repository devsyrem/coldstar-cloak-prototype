/**
 * Withdraw command – pull shielded funds to a public address.
 *
 * Supports:
 *   - Full withdrawal (amount_lamports === null): uses fullWithdraw()
 *   - Partial withdrawal: uses partialWithdraw(); remainder stays shielded
 *
 * Flow (Cloak SDK §6.2 / §6.3):
 *   1. Deserialize input UTXOs from hex.
 *   2. Decrypt wallet keypair.
 *   3. Call fullWithdraw or partialWithdraw.
 *   4. Return signature + spent commitments + change UTXO (if partial).
 *
 * Security
 * --------
 * - depositorKeypair is zeroized after signing.
 * - UTXO private keys are never logged or re-serialized except as the
 *   encrypted output returned to Python.
 */

import { Connection, PublicKey } from "@solana/web3.js";
import {
  CLOAK_PROGRAM_ID,
  NATIVE_SOL_MINT,
  deserializeUtxo,
  fullWithdraw,
  partialWithdraw,
  serializeUtxo,
  computeUtxoNullifier,
  isRootNotFoundError,
  parseError,
} from "@cloak.dev/sdk";
import type { Utxo } from "@cloak.dev/sdk";

import { decryptWalletKeypair, zeroize } from "../decrypt.js";
import type { WithdrawCommand, BridgeReply, SerializedUtxo } from "../types.js";

export async function handleWithdraw(cmd: WithdrawCommand): Promise<BridgeReply> {
  const connection = new Connection(cmd.rpc_url, "confirmed");
  const programId = new PublicKey(cmd.program_id);
  const mint =
    cmd.mint === "SOL" || !cmd.mint ? NATIVE_SOL_MINT : new PublicKey(cmd.mint);
  const recipient = new PublicKey(cmd.to_pubkey);

  // 1. Deserialize input UTXOs
  const inputUtxos: Utxo[] = [];
  for (const hexStr of cmd.serialized_utxos) {
    const bytes = Buffer.from(hexStr, "hex");
    inputUtxos.push(await deserializeUtxo(bytes));
  }

  // 2. Decrypt wallet keypair
  const depositorKeypair = await decryptWalletKeypair(
    cmd.encrypted_container,
    cmd.password,
  );

  // Collect committed nullifiers for cache invalidation
  const spentCommitments: string[] = [];
  for (const utxo of inputUtxos) {
    if (utxo.commitment != null) {
      spentCommitments.push(utxo.commitment.toString(16).padStart(64, "0"));
    }
  }

  try {
    const baseOptions = {
      connection,
      programId,
      depositorKeypair,
      walletPublicKey: depositorKeypair.publicKey,
      onProgress: (s: string) => process.stderr.write(`[withdraw] ${s}\n`),
      onProofProgress: (p: number) =>
        process.stderr.write(`[proof] ${p}%\n`),
      relayUrl: cmd.relay_url,
    };

    let signature: string;
    let changeUtxos: SerializedUtxo[] = [];

    if (cmd.amount_lamports === null) {
      // Full withdrawal – spend all spendable UTXOs
      const result = await fullWithdraw(inputUtxos, recipient, baseOptions);
      signature = result.signature;
    } else {
      const withdrawAmount = BigInt(cmd.amount_lamports);
      const result = await partialWithdraw(
        inputUtxos,
        recipient,
        withdrawAmount,
        baseOptions,
      );
      signature = result.signature;

      // result.outputUtxos[0] is the change UTXO (remainder stays shielded)
      const changeUtxo = result.outputUtxos?.[0];
      if (changeUtxo && changeUtxo.amount > 0n) {
        const serializedHex = Buffer.from(serializeUtxo(changeUtxo)).toString("hex");
        changeUtxos = [
          {
            serialized_hex: serializedHex,
            mint: mint.toBase58(),
            amount_lamports: Number(changeUtxo.amount),
            leaf_index: changeUtxo.index ?? null,
            commitment_hex:
              changeUtxo.commitment != null
                ? changeUtxo.commitment.toString(16).padStart(64, "0")
                : null,
            spent: false,
          },
        ];
      }
    }

    return {
      success: true,
      signature,
      spent_commitments: spentCommitments,
      change_utxos: changeUtxos,
    };
  } finally {
    if ((depositorKeypair as any).secretKey instanceof Uint8Array) {
      zeroize((depositorKeypair as any).secretKey);
    }
  }
}
