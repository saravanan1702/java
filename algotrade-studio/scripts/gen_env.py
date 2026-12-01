#!/usr/bin/env python3
"""Create or complete the project's `.env` with freshly generated secrets.

Safety rules (they matter - a lost encryption key makes saved API credentials unreadable):
  * An existing non-empty value is NEVER changed.
  * Only missing/empty required secrets are generated.
  * Secret values are never printed.
  * On POSIX the file is created with mode 600.

Run with the backend virtualenv's Python (needs `cryptography`):
    python scripts/gen_env.py
"""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / ".env.example"
TARGET = ROOT / ".env"

GENERATORS = {
    "ALGO_JWT_SECRET": lambda: secrets.token_urlsafe(48),
    "ALGO_ENCRYPTION_KEY": lambda: Fernet.generate_key().decode(),
    "POSTGRES_PASSWORD": lambda: secrets.token_urlsafe(24),
}
# Used only to detect the placeholder from .env.example (so docker compose never runs with it).
PLACEHOLDERS = {"POSTGRES_PASSWORD": {"change-me-locally"}}


def parse(lines: list[str]) -> dict[str, int]:
    """key -> line index of its assignment"""
    found: dict[str, int] = {}
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            found[stripped.split("=", 1)[0].strip()] = i
    return found


def value_of(line: str) -> str:
    return line.split("=", 1)[1].split(" #", 1)[0].strip()


def main() -> int:
    if not EXAMPLE.exists():
        print(f"error: {EXAMPLE} not found", file=sys.stderr)
        return 1
    created = not TARGET.exists()
    source = EXAMPLE if created else TARGET
    lines = source.read_text(encoding="utf-8").splitlines()
    index = parse(lines)
    generated: list[str] = []

    for key, make in GENERATORS.items():
        current = value_of(lines[index[key]]) if key in index else ""
        if current and current not in PLACEHOLDERS.get(key, set()):
            continue  # keep whatever is already there
        new_line = f"{key}={make()}"
        if key in index:
            lines[index[key]] = new_line
        else:
            lines.append(new_line)
        generated.append(key)

    if created or generated:
        TARGET.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if os.name == "posix":
            TARGET.chmod(0o600)

    print(f".env {'created' if created else 'already existed'}")
    print("generated: " + (", ".join(generated) if generated else "nothing (all secrets already set)"))
    if generated:
        print("Back up .env: ALGO_ENCRYPTION_KEY is required to read your saved API credentials.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
