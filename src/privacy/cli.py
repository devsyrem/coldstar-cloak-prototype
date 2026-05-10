"""
Cloak CLI commands – entry points for the 'coldstar cloak *' subcommands
and the privacy-aware 'coldstar send' command.

Functions are pure CLI orchestration: they gather user input, display
previews, require confirmation, and delegate to the privacy providers.
They NEVER print raw keys, nk values, UTXO bytes, or passwords.
"""

from __future__ import annotations

import gc
import json
import sys
from pathlib import Path
from typing import Optional

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from config import SOLANA_RPC_URL, LAMPORTS_PER_SOL
from src.privacy.mode import PrivacyMode
from src.privacy.config import CloakConfig
from src.privacy.cloak_provider import CloakPrivacyProvider
from src.privacy.public_provider import PublicSolanaProvider
from src.privacy.provider import TransactionPrivacyProvider
from src.ui import (
    print_success, print_error, print_info, print_warning,
    get_password_input, console,
)

_SOL_MINT = "So11111111111111111111111111111111111111112"


# ── helpers ────────────────────────────────────────────────────────────────────

def _load_wallet(wallet_dir: Path) -> Optional[dict]:
    """Load the encrypted keypair JSON from *wallet_dir*, or None."""
    keypair_path = wallet_dir / "keypair.json"
    if not keypair_path.exists():
        print_error(f"Keypair not found at {keypair_path}")
        return None
    try:
        with open(keypair_path, "r") as fh:
            return json.load(fh)
    except Exception as exc:
        print_error(f"Failed to load wallet: {exc}")
        return None


def _mint_display(mint: str) -> str:
    if mint in (_SOL_MINT, "SOL", ""):
        return "SOL"
    return f"{mint[:8]}…{mint[-8:]}"


def _confirm_action(prompt: str = "Proceed? [y/N]") -> bool:
    try:
        answer = console.input(f"[bold yellow]{prompt}[/bold yellow] ").strip().lower()
        return answer in ("y", "yes")
    except (KeyboardInterrupt, EOFError):
        return False


def _show_preview(preview_lines: list[str], title: str = "Transaction Preview") -> None:
    text = "\n".join(preview_lines)
    console.print(Panel(text, title=f"[bold cyan]{title}[/bold cyan]", border_style="cyan"))


# ── privacy mode resolution ────────────────────────────────────────────────────

def resolve_privacy_mode(
    *,
    privacy_flag: Optional[str],
    private_flag: bool,
    yes_flag: bool = False,
) -> PrivacyMode:
    """
    Determine the PrivacyMode for a send operation.

    Priority:
    1. --private shortcut → CLOAK
    2. --privacy <value> → parsed
    3. Neither given and --yes → use config default (public unless changed)
    4. Neither given → ask the user interactively
    """
    if private_flag:
        return PrivacyMode.CLOAK

    if privacy_flag is not None:
        try:
            return PrivacyMode.from_str(privacy_flag)
        except ValueError as exc:
            print_error(str(exc))
            sys.exit(1)

    cfg = CloakConfig()
    default = cfg.default_mode

    if yes_flag:
        return default

    # Interactive prompt
    console.print()
    console.print("[bold]Send publicly or privately with Cloak?[/bold]")
    console.print(f"  [cyan]public[/cyan]  – standard Solana transaction (default)")
    console.print(f"  [magenta]cloak[/magenta]   – shielded via Cloak (ZK proof, ~60 s)")
    console.print()
    try:
        answer = console.input(
            "[bold]Choose[/bold] [dim][public/cloak][/dim]: "
        ).strip().lower()
    except (KeyboardInterrupt, EOFError):
        print_info("\nCancelled.")
        sys.exit(0)

    if answer == "":
        return default
    try:
        return PrivacyMode.from_str(answer)
    except ValueError:
        print_warning(f"Unrecognised choice '{answer}'. Using default: {default}")
        return default


# ── send command ───────────────────────────────────────────────────────────────

def cmd_send(
    *,
    wallet_dir: Path,
    from_pubkey: str,
    to_pubkey: str,
    amount_lamports: int,
    mint: str,
    privacy_mode: PrivacyMode,
    yes: bool = False,
    json_output: bool = False,
) -> int:
    """
    Execute a send operation via the selected privacy route.

    Returns 0 on success, 1 on failure.
    """
    encrypted_container = _load_wallet(wallet_dir)
    if encrypted_container is None:
        return 1

    cfg = CloakConfig()
    password: Optional[str] = None

    if privacy_mode == PrivacyMode.CLOAK:
        provider: TransactionPrivacyProvider = CloakPrivacyProvider(
            cfg, cache_password=""   # filled in after password prompt below
        )
    else:
        provider = PublicSolanaProvider(SOLANA_RPC_URL)

    # Build preview BEFORE asking for password
    preview = provider.build_send_preview(
        from_pubkey=from_pubkey,
        to_pubkey=to_pubkey,
        amount_lamports=amount_lamports,
        mint=mint,
    )

    _show_preview(preview.format_lines())
    console.print()

    if not yes and not _confirm_action("Confirm and sign? [y/N]"):
        print_info("Cancelled.")
        return 0

    # Prompt for password
    password = get_password_input("Enter wallet password to sign:")
    if not password:
        print_error("Password required.")
        return 1

    # Re-create Cloak provider with the actual password for cache access
    if privacy_mode == PrivacyMode.CLOAK:
        provider = CloakPrivacyProvider(cfg, cache_password=password)

    try:
        result = provider.sign_and_submit_send(
            from_pubkey=from_pubkey,
            to_pubkey=to_pubkey,
            amount_lamports=amount_lamports,
            mint=mint,
            encrypted_container=encrypted_container,
            password=password,
        )
    finally:
        del password
        gc.collect()

    if json_output:
        out = {
            "success": result.success,
            "signature": result.signature,
            "error": result.error,
        }
        console.print(json.dumps(out))
        return 0 if result.success else 1

    if result.success:
        print_success(f"Transaction sent!")
        if result.signature:
            print_info(f"Signature: {result.signature}")
        return 0
    else:
        print_error(f"Send failed: {result.error}")
        return 1


# ── cloak deposit ─────────────────────────────────────────────────────────────

def cmd_cloak_deposit(
    *,
    wallet_dir: Path,
    from_pubkey: str,
    amount_lamports: int,
    mint: str,
    yes: bool = False,
    json_output: bool = False,
) -> int:
    encrypted_container = _load_wallet(wallet_dir)
    if encrypted_container is None:
        return 1

    console.print()
    console.print(Panel(
        f"Recipient : [bold magenta]Cloak shielded pool[/bold magenta]\n"
        f"Amount    : [bold cyan]{amount_lamports / LAMPORTS_PER_SOL:.9f} SOL[/bold cyan]\n"
        f"Mint      : [dim]{_mint_display(mint)}[/dim]\n"
        f"Route     : Cloak shielded deposit (ZK proof)\n"
        f"Fee       : 0 protocol fee on deposit path\n\n"
        f"[bold yellow]After deposit, funds are shielded. Run 'coldstar cloak scan' to update balance.[/bold yellow]",
        title="[bold magenta]Cloak Deposit Preview[/bold magenta]",
        border_style="magenta",
    ))
    console.print()

    if not yes and not _confirm_action("Deposit into Cloak shielded pool? [y/N]"):
        print_info("Cancelled.")
        return 0

    password = get_password_input("Enter wallet password:")
    if not password:
        print_error("Password required.")
        return 1

    cfg = CloakConfig()
    provider = CloakPrivacyProvider(cfg, cache_password=password)

    try:
        result = provider.deposit(
            from_pubkey=from_pubkey,
            amount_lamports=amount_lamports,
            mint=mint or _SOL_MINT,
            encrypted_container=encrypted_container,
            password=password,
        )
    finally:
        del password
        gc.collect()

    if json_output:
        out = {
            "success": result.success,
            "signature": result.signature,
            "error": result.error,
            "metadata": {
                k: v for k, v in result.metadata.items()
                if k not in ("estimated_balance",)   # keep JSON-safe fields only
            },
        }
        console.print(json.dumps(out))
        return 0 if result.success else 1

    if result.success:
        print_success("Deposit complete!")
        if result.signature:
            print_info(f"Signature: {result.signature}")
        leaf = result.metadata.get("leaf_index")
        if leaf is not None:
            print_info(f"Leaf index: {leaf}")
        print_info("Run 'coldstar cloak balance' to see your shielded balance.")
        return 0
    else:
        print_error(f"Deposit failed: {result.error}")
        return 1


# ── cloak withdraw ────────────────────────────────────────────────────────────

def cmd_cloak_withdraw(
    *,
    wallet_dir: Path,
    from_pubkey: str,
    to_pubkey: str,
    amount_lamports: Optional[int],   # None → full withdrawal
    mint: str,
    yes: bool = False,
    json_output: bool = False,
) -> int:
    encrypted_container = _load_wallet(wallet_dir)
    if encrypted_container is None:
        return 1

    amount_desc = (
        "ALL (full withdrawal)"
        if amount_lamports is None
        else f"{amount_lamports / LAMPORTS_PER_SOL:.9f} SOL"
    )

    console.print()
    console.print(Panel(
        f"To        : [cyan]{to_pubkey}[/cyan]\n"
        f"Amount    : [bold cyan]{amount_desc}[/bold cyan]\n"
        f"Mint      : [dim]{_mint_display(mint)}[/dim]\n"
        f"Route     : Cloak shielded withdrawal (ZK proof)\n"
        f"Fee       : 0.005 SOL fixed + 0.3% variable\n\n"
        f"[yellow]Protocol fees are deducted from the gross amount.[/yellow]",
        title="[bold magenta]Cloak Withdrawal Preview[/bold magenta]",
        border_style="magenta",
    ))
    console.print()

    if not yes and not _confirm_action("Withdraw from Cloak shielded pool? [y/N]"):
        print_info("Cancelled.")
        return 0

    password = get_password_input("Enter wallet password:")
    if not password:
        print_error("Password required.")
        return 1

    cfg = CloakConfig()
    provider = CloakPrivacyProvider(cfg, cache_password=password)

    try:
        result = provider.withdraw(
            to_pubkey=to_pubkey,
            amount_lamports=amount_lamports,
            mint=mint or _SOL_MINT,
            encrypted_container=encrypted_container,
            password=password,
            from_pubkey=from_pubkey,
        )
    finally:
        del password
        gc.collect()

    if json_output:
        out = {"success": result.success, "signature": result.signature, "error": result.error}
        console.print(json.dumps(out))
        return 0 if result.success else 1

    if result.success:
        print_success("Withdrawal complete!")
        if result.signature:
            print_info(f"Signature: {result.signature}")
        return 0
    else:
        print_error(f"Withdrawal failed: {result.error}")
        return 1


# ── cloak balance ─────────────────────────────────────────────────────────────

def cmd_cloak_balance(
    *,
    from_pubkey: str,
    json_output: bool = False,
) -> int:
    password = get_password_input("Enter wallet password (for cache):")
    if not password:
        print_error("Password required.")
        return 1

    cfg = CloakConfig()
    provider = CloakPrivacyProvider(cfg, cache_password=password)
    try:
        info = provider.get_balance(from_pubkey)
    finally:
        del password
        gc.collect()

    if info is None:
        print_error("Could not read shielded balance.")
        return 1

    shielded = info.get("shielded", {})

    if json_output:
        console.print(json.dumps({"shielded": {k: str(v) for k, v in shielded.items()}}))
        return 0

    console.print()
    if not shielded:
        print_info("No shielded balance found. Deposit funds or run 'coldstar cloak scan'.")
    else:
        table = Table(title="Shielded Balance", show_header=True)
        table.add_column("Mint", style="cyan")
        table.add_column("Balance (lamports)", justify="right", style="green")
        table.add_column("Balance (SOL)", justify="right", style="bold green")
        for mint, lamps in shielded.items():
            sol_str = f"{lamps / LAMPORTS_PER_SOL:.9f}"
            table.add_row(_mint_display(mint), str(lamps), sol_str)
        console.print(table)
    return 0


# ── cloak scan ────────────────────────────────────────────────────────────────

def cmd_cloak_scan(
    *,
    from_pubkey: str,
    json_output: bool = False,
) -> int:
    password = get_password_input("Enter wallet password (for cache):")
    if not password:
        print_error("Password required.")
        return 1

    cfg = CloakConfig()
    provider = CloakPrivacyProvider(cfg, cache_password=password)

    print_info("Scanning chain notes… (this may take a minute)")
    try:
        summary = provider.scan(from_pubkey)
    finally:
        del password
        gc.collect()

    if summary is None:
        print_error("Scan failed or no viewing key available.")
        return 1

    if json_output:
        console.print(json.dumps(summary, default=str))
        return 0

    print_success("Scan complete.")
    if isinstance(summary, dict):
        for k, v in summary.items():
            print_info(f"  {k}: {v}")
    return 0


# ── cloak export-viewing-key ──────────────────────────────────────────────────

def cmd_cloak_export_viewing_key(*, json_output: bool = False) -> int:
    console.print()
    console.print(Panel(
        "[bold red]WARNING[/bold red]: Your viewing key (nk) lets anyone read your full\n"
        "private transaction history.  Only export it if you need to\n"
        "import it on another device or share it for compliance purposes.\n\n"
        "The key will be displayed ONCE.  Treat it like a private key.",
        title="Viewing Key Export Warning",
        border_style="red",
    ))
    console.print()

    if not _confirm_action("I understand the risk. Export viewing key? [y/N]"):
        print_info("Export cancelled.")
        return 0

    password = get_password_input("Enter wallet password (for cache):")
    if not password:
        print_error("Password required.")
        return 1

    cfg = CloakConfig()
    provider = CloakPrivacyProvider(cfg, cache_password=password)
    try:
        nk = provider.export_viewing_key()
    finally:
        del password
        gc.collect()

    if not nk:
        print_error("No viewing key found. Run 'coldstar cloak deposit' first.")
        return 1

    if json_output:
        console.print(json.dumps({"viewing_key_nk": nk}))
    else:
        console.print()
        console.print("[bold red]Viewing key (nk):[/bold red]")
        console.print(f"[yellow]{nk}[/yellow]")
        console.print()
        console.print("[dim]Store this securely. Do not share with untrusted parties.[/dim]")

    return 0


# ── cloak import-viewing-key ─────────────────────────────────────────────────

def cmd_cloak_import_viewing_key(*, json_output: bool = False) -> int:
    console.print()
    print_info("Import a Cloak viewing key (nk) from another device.")
    console.print()

    try:
        nk_hex = console.input("[bold]Paste viewing key (hex):[/bold] ").strip()
    except (KeyboardInterrupt, EOFError):
        print_info("\nCancelled.")
        return 0

    if not nk_hex:
        print_error("No key provided.")
        return 1

    password = get_password_input("Enter wallet password (for cache):")
    if not password:
        print_error("Password required.")
        return 1

    cfg = CloakConfig()
    provider = CloakPrivacyProvider(cfg, cache_password=password)
    try:
        ok = provider.import_viewing_key(nk_hex)
    finally:
        del password
        del nk_hex
        gc.collect()

    if ok:
        print_success("Viewing key imported. Run 'coldstar cloak scan' to rebuild balance.")
        if json_output:
            console.print(json.dumps({"success": True}))
        return 0
    else:
        print_error("Invalid viewing key format. Must be a 64-character hex string.")
        if json_output:
            console.print(json.dumps({"success": False, "error": "invalid format"}))
        return 1


# ── cloak clear-cache-rescan ──────────────────────────────────────────────────

def cmd_cloak_clear_cache_rescan(
    *,
    from_pubkey: str,
    yes: bool = False,
    json_output: bool = False,
) -> int:
    if not yes and not _confirm_action(
        "This will delete the local shielded cache and rescan from genesis. Continue? [y/N]"
    ):
        print_info("Cancelled.")
        return 0

    password = get_password_input("Enter wallet password (for cache):")
    if not password:
        print_error("Password required.")
        return 1

    cfg = CloakConfig()
    provider = CloakPrivacyProvider(cfg, cache_password=password)

    print_info("Clearing cache and rescanning…")
    try:
        summary = provider.clear_cache_and_rescan(from_pubkey)
    finally:
        del password
        gc.collect()

    if json_output:
        console.print(json.dumps(summary or {}, default=str))
        return 0

    if summary is not None:
        print_success("Cache cleared and rescan complete.")
    else:
        print_warning("Rescan completed but no viewing key found. Import a key first.")
    return 0
