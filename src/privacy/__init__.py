"""
Coldstar Privacy Layer
======================
Provides a clean abstraction over public Solana transactions and Cloak
shielded transactions so call sites can switch modes without knowing which
path is active.

Exports
-------
PrivacyMode           – public / cloak enum
CloakConfig           – runtime configuration
TransactionPrivacyProvider (ABC)
PublicSolanaProvider  – wraps the existing Coldstar signing path
CloakPrivacyProvider  – drives the TypeScript Cloak bridge
"""

from src.privacy.mode import PrivacyMode
from src.privacy.config import CloakConfig
from src.privacy.provider import TransactionPrivacyProvider
from src.privacy.public_provider import PublicSolanaProvider
from src.privacy.cloak_provider import CloakPrivacyProvider

__all__ = [
    "PrivacyMode",
    "CloakConfig",
    "TransactionPrivacyProvider",
    "PublicSolanaProvider",
    "CloakPrivacyProvider",
]
