#!/usr/bin/env python3
"""Generate a strong MASTER_SECRET for backend/.env.

Usage
-----
    python backend/generate_master_secret.py            # 512-bit URL-safe secret
    python backend/generate_master_secret.py --bytes 32 # 256-bit secret
    python backend/generate_master_secret.py --hex      # hex instead of base64

The default is 64 random bytes (512 bits) of output from the operating
system's CSPRNG via `secrets`, URL-safe base64-encoded (chars are
[A-Za-z0-9_-], no padding). That is plenty — deliberately more than the
128 bits of entropy a good secret needs, to stay safe for years.

A MASTER_SECRET is random, so there is nothing to "encrypt" — it IS the
seed the backend salts into every per-user key. Generate it here, put it on
the `MASTER_SECRET=` line in backend/.env, and never commit or paste it
anywhere in the repo.

Run, then copy only the LAST line into .env:

    MASTER_SECRET=<the generated value>

Rotating: generate fresh, replace the value, restart the backend, and ask
any users with saved keys to re-save them (the new secret re-derives
different per-user keys, so old blobs no longer decrypt).
"""

import argparse
import secrets


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a MASTER_SECRET.")
    parser.add_argument(
        "--bytes",
        type=int,
        default=64,
        help="bytes of entropy (default 64 = 512 bits)",
    )
    parser.add_argument(
        "--hex",
        action="store_true",
        help="print hex instead of URL-safe base64",
    )
    args = parser.parse_args()

    if args.bytes < 16:
        parser.error("--bytes must be at least 16 (128 bits of entropy)")

    raw = secrets.token_bytes(args.bytes)

    secret = raw.hex() if args.hex else secrets.token_urlsafe(args.bytes)

    commented = "\n".join(
        f"# {line}" if line else "#"
        for line in (
            f"{len(raw) * 8}-bit MASTER_SECRET (generated with secrets, never commit or share)",
            "Copy the line below into backend/.env:",
            "",
        )
    )
    print(commented)
    print(secret)


if __name__ == "__main__":
    main()