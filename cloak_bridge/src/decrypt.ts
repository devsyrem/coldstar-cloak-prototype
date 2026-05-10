/**
 * Wallet decryption using libsodium (Node.js).
 *
 * Implements the same NaCl argon2i + XSalsa20-Poly1305 scheme used by
 * Coldstar's Python secure_memory.py so that the bridge can sign transactions
 * without the private key ever touching Python memory.
 *
 * Security constraints
 * --------------------
 * - The returned Uint8Array must be zeroized by the caller after use.
 * - Never log, print, or serialize the returned bytes.
 * - Never pass the password as a CLI argument; always read from stdin JSON.
 */

import sodium from "libsodium-wrappers";
import { Keypair } from "@solana/web3.js";
import type { EncryptedContainer } from "./types.js";

/** Zeroize a buffer in-place. */
export function zeroize(buf: Uint8Array): void {
  buf.fill(0);
}

/**
 * Decrypt a Coldstar wallet encrypted container and return a Solana Keypair.
 *
 * @param container  The JSON-serialisable encrypted container from keypair.json.
 * @param password   The user's wallet password. Cleared from memory by caller.
 * @throws Error if decryption fails (wrong password or corrupted data).
 */
export async function decryptWalletKeypair(
  container: EncryptedContainer,
  password: string,
): Promise<Keypair> {
  await sodium.ready;

  if (container.algo !== "argon2i_xsalsa20poly1305") {
    throw new Error(`Unsupported encryption algorithm: ${container.algo}`);
  }

  const saltBytes = hexToBytes(container.salt);
  const nonceBytes = hexToBytes(container.nonce);
  const ciphertextBytes = hexToBytes(container.ciphertext);
  const passwordBytes = new TextEncoder().encode(password);

  // Derive key using argon2i (matches PyNaCl's argon2i.kdf INTERACTIVE params)
  const key = sodium.crypto_pwhash(
    sodium.crypto_secretbox_KEYBYTES,         // 32 bytes
    passwordBytes,
    saltBytes,
    sodium.crypto_pwhash_OPSLIMIT_INTERACTIVE,
    sodium.crypto_pwhash_MEMLIMIT_INTERACTIVE,
    sodium.crypto_pwhash_ALG_ARGON2I13,
  );

  let decrypted: Uint8Array;
  try {
    // XSalsa20-Poly1305: crypto_secretbox_open_easy expects [mac || ciphertext]
    // PyNaCl stores just the raw ciphertext (with MAC prepended internally).
    decrypted = sodium.crypto_secretbox_open_easy(ciphertextBytes, nonceBytes, key);
  } catch {
    throw new Error("Decryption failed – wrong password or corrupted wallet");
  } finally {
    zeroize(key);
    zeroize(passwordBytes);
    zeroize(saltBytes);
  }

  // decrypted is a 64-byte Solana keypair (seed || pubkey or full secret key)
  let keypair: Keypair;
  try {
    keypair = Keypair.fromSecretKey(decrypted);
  } finally {
    zeroize(decrypted);
  }

  return keypair;
}

function hexToBytes(hex: string): Uint8Array {
  if (hex.length % 2 !== 0) throw new Error("Invalid hex string length");
  const out = new Uint8Array(hex.length / 2);
  for (let i = 0; i < hex.length; i += 2) {
    out[i / 2] = parseInt(hex.slice(i, i + 2), 16);
  }
  return out;
}
