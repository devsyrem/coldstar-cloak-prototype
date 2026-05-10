/**
 * Transfer command – shield-to-shield private transfer (externalAmount === 0).
 *
 * Flow (Cloak SDK §6.4):
 *   1. Deserialize input UTXOs from hex.
 *   2. Decrypt wallet keypair (fee-payer for on-chain overhead).
 *   3. Derive recipient's UTXO public key from their Solana address via
 *      pubkeyToFieldElement() – a deterministic mapping so the recipient
 *      can discover the UTXO by scanning chain notes with their viewing key.
 *   4. Call SDK transfer() – generates ZK proof, encrypts chain note for
 *      recipient, and handles change automatically.
 *   5. Return signature + change UTXO (outputUtxos[1]) + spent commitments.
 */

import { Connection, PublicKey } from "@solana/web3.js";
import {
  NATIVE_SOL_MINT,
  deserializeUtxo,
  transfer,
  pubkeyToFieldElement,
  selectUtxos,
  serializeUtxo,
  isRootNotFoundError,
  parseError,
} from "@cloak.dev/sdk";
import type { Utxo } from "@cloak.dev/sdk";

import { decryptWalletKeypair, zeroize } from "../decrypt.js";
import type { TransferCommand, BridgeReply, SerializedUtxo } from "../types.js";

export async function handleTransfer(cmd: TransferCommand): Promise<BridgeReply> {
  const connection = new Connection(cmd.rpc_url, "confirmed");
  const programId = new PublicKey(cmd.program_id);
  const mint =
    cmd.mint === "SOL" || !cmd.mint ? NATIVE_SOL_MINT : new PublicKey(cmd.mint);

  const transferAmount = BigInt(cmd.amount_lamports);

  // 1. Deserialize input UTXOs from hex
  const availableUtxos: Utxo[] = [];
  for (const hexStr of cmd.serialized_utxos) {
    const bytes = Buffer.from(hexStr, "hex");
    availableUtxos.push(await deserializeUtxo(bytes));
  }

  // Select the minimum UTXOs needed to cover the transfer amount
  const selected = selectUtxos(availableUtxos, transferAmount);
  if (!selected) {
    return {
      success: false,
      error: `Insufficient shielded balance to transfer ${transferAmount} lamports`,
    };
  }

  // 2. Decrypt wallet keypair (fee payer)
  const depositorKeypair = await decryptWalletKeypair(
    cmd.encrypted_container,
    cmd.password,
  );

  try {
    // 3. Derive recipient's UTXO public key from their Solana address.
    //    pubkeyToFieldElement converts a base-58 Solana public key to the
    //    field-element bigint used inside the shielded pool.  The recipient
    //    can spend the resulting UTXO using their derived Cloak spend key,
    //    and can discover it by scanning chain notes with their viewing key.
    const recipientPubkey = pubkeyToFieldElement(new PublicKey(cmd.to_pubkey));

    // Collect spent commitments for cache invalidation
    const spentCommitments: string[] = selected
      .map((u) =>
        u.commitment != null
          ? u.commitment.toString(16).padStart(64, "0")
          : null,
      )
      .filter((c): c is string => c !== null);

    // 4. Submit shield-to-shield transfer via the SDK.
    //    transfer() generates the ZK proof, creates a chain note encrypted
    //    for the recipient's viewing key, and submits via the relay.
    //    outputUtxos[0] = recipient UTXO, outputUtxos[1] = sender change UTXO.
    const result = await transfer(
      selected,
      recipientPubkey,
      transferAmount,
      {
        connection,
        programId,
        depositorKeypair,
        walletPublicKey: depositorKeypair.publicKey,
        relayUrl: cmd.relay_url,
        onProgress: (s: string) => process.stderr.write(`[transfer] ${s}\n`),
        onProofProgress: (p: number) =>
          process.stderr.write(`[proof] ${p}%\n`),
      },
    );

    // 5. Build change UTXO record for Python cache (sender's remainder).
    const changeUtxos: SerializedUtxo[] = [];
    const changeOut = result.outputUtxos[1];
    if (changeOut && changeOut.amount > 0n) {
      changeUtxos.push({
        serialized_hex: Buffer.from(serializeUtxo(changeOut)).toString("hex"),
        mint: mint.toBase58(),
        amount_lamports: Number(changeOut.amount),
        leaf_index: changeOut.index ?? null,
        commitment_hex:
          changeOut.commitment != null
            ? changeOut.commitment.toString(16).padStart(64, "0")
            : null,
        spent: false,
      });
    }

    return {
      success: true,
      signature: result.signature,
      spent_commitments: spentCommitments,
      change_utxos: changeUtxos,
    };
  } finally {
    if ((depositorKeypair as any).secretKey instanceof Uint8Array) {
      zeroize((depositorKeypair as any).secretKey);
    }
  }
}
