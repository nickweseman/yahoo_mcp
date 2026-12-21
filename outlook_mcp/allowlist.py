"""Fail-closed mailbox allowlist loader (git-ignored local config)."""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_ALLOWLIST_PATH = Path(__file__).resolve().parent.parent / "data" / "allowed_accounts.txt"


def load_allowlist(path: str | Path | None = None) -> frozenset[str]:
    """Load allowed Yahoo email addresses from a local file.

    Fails closed (raises ValueError) if the file is missing, unreadable, contains
    malformed lines, or has zero valid email addresses.
    """
    resolved = Path(path) if path is not None else Path(
        os.environ.get("YAHOO_MCP_ALLOWLIST_FILE", str(DEFAULT_ALLOWLIST_PATH))
    )
    if not resolved.is_file():
        raise ValueError(
            f"Fail-closed: mailbox allowlist file not found at '{resolved}'. "
            "Create it with one Yahoo email address per line."
        )

    accounts: set[str] = set()
    for lineno, raw_line in enumerate(resolved.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "@" not in line or " " in line or line.startswith("@") or line.endswith("@"):
            raise ValueError(f"Malformed email address in allowlist at line {lineno}.")
        accounts.add(line.lower())

    if not accounts:
        raise ValueError(
            f"Fail-closed: mailbox allowlist '{resolved}' contains no email addresses."
        )

    return frozenset(accounts)
