"""CLI utility to generate a PBKDF2-SHA256 password hash or a 64-hex-char JWT secret."""

import argparse
import getpass
import os
import secrets
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.auth import hash_password

MIN_PASSWORD_LENGTH = 12


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate AWSP password hashes or JWT secrets.")
    parser.add_argument(
        "--gen-jwt",
        action="store_true",
        help="Generate and print a 64-character hex JWT secret.",
    )
    args = parser.parse_args()

    if args.gen_jwt:
        print(secrets.token_hex(32))
        return

    if not sys.stdin.isatty():
        print("Error: Interactive TTY required for password prompt.", file=sys.stderr)
        sys.exit(1)

    pw1 = getpass.getpass("Enter password (min 12 chars): ")
    if len(pw1) < MIN_PASSWORD_LENGTH:
        print(f"Error: Password must be at least {MIN_PASSWORD_LENGTH} characters.", file=sys.stderr)
        sys.exit(1)

    pw2 = getpass.getpass("Confirm password: ")
    if pw1 != pw2:
        print("Error: Passwords do not match.", file=sys.stderr)
        sys.exit(1)

    print(hash_password(pw1))


if __name__ == "__main__":
    main()
