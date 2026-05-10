/**
 * Deposit command – shield public SOL/SPL into the Cloak pool.
 *
 * Flow (Cloak SDK §6.1):
 *   1. Decrypt wallet keypair via libsodium.
 *   2. Generate a fresh UTXO keypair.
 *   3. Derive the viewing-key nullifier key (nk) from the UTXO private key.
 *   4. Call transact() with externalAmount > 0 (deposit).
 *   5. Serialize output UTXO and return with nk so Python can cache them encrypted.
 *
 * Security
 * --------
 * - wallet keypair is zeroized after signing.
 * - nk is returned to Python for encrypted storage; never logged here.
 * - UTXO private key is not returned raw; only the serialized Utxo is returned.
 */

import { Connection, PublicKey } from "@solana/web3.js";
import {
  CLOAK_PROGRAM_ID,
  NATIVE_SOL_MINT,
  createUtxo,
  createZeroUtxo,
  generateUtxoKeypair,
  getNkFromUtxoPrivateKey,
  serializeUtxo,
  transact,
  isRootNotFoundError,
  parseError,
} from "@cloak.dev/sdk";

import { decryptWalletKeypair, zeroize } from "../decrypt.js";
import type { DepositCommand, BridgeReply, SerializedUtxo } from "../types.js";

export async function handleDeposit(cmd: DepositCommand): Promise<BridgeReply> {
  const connection = new Connection(cmd.rpc_url, "confirmed");
  const programId = new PublicKey(cmd.program_id);
  const mint =
    cmd.mint === "SOL" || !cmd.mint ? NATIVE_SOL_MINT : new PublicKey(cmd.mint);

  const amountLamports = BigInt(cmd.amount_lamports);

  // 1. Decrypt wallet keypair (zeroized in decryptWalletKeypair)
  const depositorKeypair = await decryptWalletKeypair(
    cmd.encrypted_container,
    cmd.password,
  );

  try {
    // 2 + 3. Generate UTXO keypair and derive nk
    const utxoKeypair = await generateUtxoKeypair();
    const nk = getNkFromUtxoPrivateKey(utxoKeypair.privateKey);
    const nkHex = Buffer.from(nk).toString("hex");

    // 4. Build input/output UTXOs for deposit (externalAmount > 0)
    const depositOutput = await createUtxo(amountLamports, utxoKeypair, mint);
    const paddingInput = await createZeroUtxo(mint);

    // 5. Submit via Cloak SDK (handles stale-root retries internally)
    const result = await transact(
      {
        inputUtxos: [paddingInput],
        outputUtxos: [depositOutput],
        externalAmount: amountLamports,
        depositor: depositorKeypair.publicKey,
      },
      {
        connection,
        programId,
        depositorKeypair,
        walletPublicKey: depositorKeypair.publicKey,
        relayUrl: cmd.relay_url,
        onProgress: (s: string) => process.stderr.write(`[deposit] ${s}\n`),
        onProofProgress: (p: number) =>
          process.stderr.write(`[proof] ${p}%\n`),
      },
    );

    // Serialize output UTXO (128 bytes) for encrypted storage in Python
    const outputUtxo = result.outputUtxos[0];
    const serializedHex = Buffer.from(serializeUtxo(outputUtxo)).toString("hex");

    const utxoRecord: SerializedUtxo = {
      serialized_hex: serializedHex,
      mint: mint.toBase58(),
      amount_lamports: Number(amountLamports),
      leaf_index: outputUtxo.index ?? null,
      commitment_hex: outputUtxo.commitment != null
        ? outputUtxo.commitment.toString(16).padStart(64, "0")
        : null,
      spent: false,
    };

    return {
      success: true,
      signature: result.signature,
      nk_hex: nkHex,       // Python will encrypt and store this
      output_utxos: [utxoRecord],
      leaf_index: outputUtxo.index ?? undefined,
    };
  } finally {
    // Zeroize the keypair secret key bytes (best-effort in JS)
    if ((depositorKeypair as any).secretKey instanceof Uint8Array) {
      zeroize((depositorKeypair as any).secretKey);
    }
  }
}
