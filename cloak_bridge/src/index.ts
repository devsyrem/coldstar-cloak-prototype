/**
 * Coldstar Cloak Bridge – main entry point.
 *
 * Protocol
 * --------
 * Reads exactly ONE newline-terminated JSON object from stdin.
 * Writes exactly ONE JSON object to stdout.
 * Logs (never secrets) to stderr.
 * Exits 0 on success, 1 on failure.
 *
 * Security invariants
 * -------------------
 * - SENSITIVE_FIELDS are stripped before any logging.
 * - Unhandled exceptions are caught; only the sanitised message reaches stdout.
 * - process.argv is never used for secrets.
 */

import { isRootNotFoundError, parseError } from "@cloak.dev/sdk";

import type { BridgeCommand, BridgeReply } from "./types.js";
import { SENSITIVE_FIELDS } from "./types.js";
import { handleDeposit } from "./commands/deposit.js";
import { handleWithdraw } from "./commands/withdraw.js";
import { handleTransfer } from "./commands/transfer.js";
import { handleScan } from "./commands/scan.js";

// ── helpers ──────────────────────────────────────────────────────────────────

/** Strip sensitive fields from an object before logging. */
function redact(obj: unknown): unknown {
  if (typeof obj !== "object" || obj === null) return obj;
  if (Array.isArray(obj)) return obj.map(redact);
  return Object.fromEntries(
    Object.entries(obj as Record<string, unknown>).map(([k, v]) => [
      k,
      SENSITIVE_FIELDS.has(k) ? "<redacted>" : redact(v),
    ]),
  );
}

function log(msg: string): void {
  process.stderr.write(`[cloak-bridge] ${msg}\n`);
}

function writeReply(reply: BridgeReply): void {
  process.stdout.write(JSON.stringify(reply) + "\n");
}

// ── dispatcher ────────────────────────────────────────────────────────────────

async function dispatch(cmd: BridgeCommand): Promise<BridgeReply> {
  switch (cmd.command) {
    case "deposit":
      return handleDeposit(cmd);
    case "withdraw":
      return handleWithdraw(cmd);
    case "transfer":
      return handleTransfer(cmd);
    case "scan":
      return handleScan(cmd);
    default: {
      const c = cmd as { command: string };
      return { success: false, error: `Unknown command: ${c.command}` };
    }
  }
}

// ── main ─────────────────────────────────────────────────────────────────────

async function main(): Promise<void> {
  // Read all stdin
  const chunks: Buffer[] = [];
  for await (const chunk of process.stdin) {
    chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
  }
  const raw = Buffer.concat(chunks).toString("utf-8").trim();

  let cmd: BridgeCommand;
  try {
    cmd = JSON.parse(raw) as BridgeCommand;
  } catch {
    writeReply({ success: false, error: "Failed to parse command JSON from stdin" });
    process.exit(1);
  }

  log(`Received command: ${cmd.command} (fields: ${Object.keys(cmd).join(", ")})`);

  try {
    const reply = await dispatch(cmd);
    writeReply(reply);
    process.exit(reply.success ? 0 : 1);
  } catch (err: unknown) {
    // Determine if this is a retryable stale-root error
    const retryable = isRootNotFoundError(err);
    const friendly = parseError(err);
    const message =
      typeof friendly === "string" ? friendly : JSON.stringify(friendly);

    // Never include the raw error stack in production output (may leak context)
    log(`Error: ${message}`);

    writeReply({
      success: false,
      error: message,
      retryable,
    });
    process.exit(1);
  }
}

main().catch((err: unknown) => {
  const msg = err instanceof Error ? err.message : String(err);
  writeReply({ success: false, error: `Unhandled bridge error: ${msg}` });
  process.exit(1);
});
