"""
PrivacyMode – enum that controls which transaction path to use.
"""

from enum import Enum


class PrivacyMode(str, Enum):
    """Which privacy path to use for a send operation."""
    PUBLIC = "public"
    CLOAK = "cloak"

    @classmethod
    def from_str(cls, value: str) -> "PrivacyMode":
        """Parse case-insensitively; raise ValueError on unknown value."""
        normalized = value.strip().lower()
        for member in cls:
            if member.value == normalized:
                return member
        raise ValueError(
            f"Unknown privacy mode '{value}'. Valid choices: "
            + ", ".join(m.value for m in cls)
        )

    def __str__(self) -> str:  # noqa: D105
        return self.value
