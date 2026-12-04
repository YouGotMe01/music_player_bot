"""Generate a scrypt password hash for APP_PASSWORD_HASH in .env."""

import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.security import hash_password


def main() -> None:
    password = getpass.getpass("Enter password for APP_USERNAME: ")
    confirm = getpass.getpass("Confirm password: ")
    if not password:
        print("Error: password cannot be empty.", file=sys.stderr)
        sys.exit(1)
    if password != confirm:
        print("Error: passwords do not match.", file=sys.stderr)
        sys.exit(1)
    print("\nAdd this to your .env file:")
    print(f"APP_PASSWORD_HASH={hash_password(password)}")


if __name__ == "__main__":
    main()
