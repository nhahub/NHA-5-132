"""Interactive CLI utility to safely set or reset the Owner account password."""

import getpass
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db
from app.auth import hash_password


def main() -> None:
    database = db.SessionLocal()
    try:
        owner = database.query(db.User).filter(db.User.id == 1).first()
        if not owner:
            print("Error: Owner account (id=1) not found.")
            sys.exit(1)

        pw1 = getpass.getpass(f"Enter new password for '{owner.username}' (role={owner.role}): ")
        if len(pw1) < 4:
            print("Error: Password must be at least 4 characters.")
            sys.exit(1)
        pw2 = getpass.getpass("Confirm new password: ")
        if pw1 != pw2:
            print("Error: Passwords do not match.")
            sys.exit(1)

        owner.password_hash = hash_password(pw1)
        owner.role = "owner"
        database.commit()
        print(f"Password updated successfully for '{owner.username}' (id={owner.id}, role={owner.role}).")
    finally:
        database.close()


if __name__ == "__main__":
    main()
