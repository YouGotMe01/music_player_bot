"""Interactive Pyrofork helper to generate TELEGRAM_SESSION_STRING securely."""

import asyncio
import getpass
import os

from pyrogram import Client


async def main() -> None:
    print("Telegram User Session Generator (Pyrofork)")
    print("Obtain API_ID and API_HASH from https://my.telegram.org/apps\n")

    raw_api_id = os.environ.get("API_ID") or input("API_ID: ").strip()
    api_hash = os.environ.get("API_HASH") or getpass.getpass("API_HASH: ").strip()

    try:
        api_id = int(raw_api_id)
    except ValueError as exc:
        raise SystemExit("API_ID must be an integer.") from exc

    if not api_hash:
        raise SystemExit("API_HASH cannot be empty.")

    async with Client(
        name="session_generator",
        api_id=api_id,
        api_hash=api_hash,
        in_memory=True,
    ) as client:
        session_str = await client.export_session_string()
        me = await client.get_me()
        print(f"\nAuthenticated as: {me.first_name} (@{me.username or 'no_username'})")
        print("\nAdd this line to your .env file (keep it secret, never commit to Git!):")
        print(f"TELEGRAM_SESSION_STRING={session_str}")


if __name__ == "__main__":
    asyncio.run(main())
