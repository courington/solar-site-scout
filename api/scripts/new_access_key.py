"""Mint an access key: store its SHA-256 in access_keys and print the key once. It isn't stored anywhere else.

    cd api && set -a && . ../.env && set +a && uv run python -m scripts.new_access_key --label "friend" [--days 30]

Needs SUPABASE_URL and SUPABASE_SECRET_KEY, and the tables from supabase/migrations/. To revoke a key, set its
expires_at in Supabase.
"""

import argparse
import asyncio
import os
from datetime import UTC, datetime, timedelta

from sitescout.limits import SupabaseUsage, hash_key, new_key


async def mint(label: str, days: int | None) -> None:
    usage = SupabaseUsage(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SECRET_KEY"])
    token = new_key()
    expires = datetime.now(UTC) + timedelta(days=days) if days else None
    key_id = await usage.add_key(hash_key(token), label, expires)
    print(f"id:      {key_id}\nlabel:   {label}\nexpires: {expires.isoformat() if expires else 'never'}")
    print(f"key:     {token}\n(shown once; send it as the X-Access-Key header, or paste it into the page)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--label", required=True, help="who or what the key is for")
    parser.add_argument("--days", type=int, help="expire after this many days (default: never)")
    args = parser.parse_args()
    asyncio.run(mint(args.label, args.days))


if __name__ == "__main__":
    main()
