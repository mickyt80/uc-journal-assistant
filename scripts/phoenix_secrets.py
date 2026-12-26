"""Adds the Phoenix settings to .env, if they are missing. Never prints a secret.

    python scripts/phoenix_secrets.py            # the three secrets Compose needs
    python scripts/phoenix_secrets.py --local    # also trace runs outside containers (localhost:6006)

Keys added (existing values are kept, so running it again changes nothing):
    PHOENIX_SECRET                          signs Phoenix's logins (32+ characters)
    PHOENIX_ADMIN_SECRET                    the key the app sends traces with (different from the above)
    PHOENIX_DEFAULT_ADMIN_INITIAL_PASSWORD  the first password of admin@localhost in the Phoenix UI
    PHOENIX_COLLECTOR_ENDPOINT              --local only: http://localhost:6006/v1/traces

.env is git-ignored and kept out of the image (.dockerignore).
"""

from __future__ import annotations

import argparse
import re
import secrets
import string
from pathlib import Path

ENV = Path(__file__).resolve().parent.parent / ".env"
LOCAL_ENDPOINT = "http://localhost:6006/v1/traces"


def _secret(prefix: str) -> str:
    """At least 32 characters with a digit and a lower-case letter (Phoenix's rule)."""
    while True:
        s = prefix + secrets.token_hex(24)
        if re.search(r"\d", s) and re.search(r"[a-z]", s):
            return s


def _password() -> str:
    alphabet = string.ascii_letters + string.digits
    while True:
        p = "".join(secrets.choice(alphabet) for _ in range(20))
        if any(c.isdigit() for c in p) and any(c.islower() for c in p) and any(c.isupper() for c in p):
            return p


def existing_keys(text: str) -> set[str]:
    return {m.group(1) for m in re.finditer(r"^\s*([A-Z0-9_]+)\s*=", text, re.M)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--local", action="store_true", help="also set PHOENIX_COLLECTOR_ENDPOINT for local runs")
    ap.add_argument("--env", type=Path, default=ENV, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    text = args.env.read_text() if args.env.exists() else ""
    have = existing_keys(text)
    wanted = {"PHOENIX_SECRET": lambda: _secret("ps"),
              "PHOENIX_ADMIN_SECRET": lambda: _secret("pa"),
              "PHOENIX_DEFAULT_ADMIN_INITIAL_PASSWORD": _password}
    if args.local:
        wanted["PHOENIX_COLLECTOR_ENDPOINT"] = lambda: LOCAL_ENDPOINT
    add = {k: make() for k, make in wanted.items() if k not in have}
    if not add:
        print(f"{args.env.name}: Phoenix settings already there, nothing changed")
        return 0
    block = "\n# Arize Phoenix (scripts/phoenix_secrets.py, docs/phoenix-notes.md)\n"
    block += "".join(f"{k}={v}\n" for k, v in add.items())
    with args.env.open("a") as f:
        if text and not text.endswith("\n"):
            f.write("\n")
        f.write(block)
    for k in add:
        print(f"{args.env.name}: added {k}")
    if "PHOENIX_DEFAULT_ADMIN_INITIAL_PASSWORD" in add:
        print("Phoenix UI login: admin@localhost, password = PHOENIX_DEFAULT_ADMIN_INITIAL_PASSWORD in .env")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
