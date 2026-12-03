"""Try the asfyn.dk login renewal and data fetch outside Home Assistant.

    python3 tools/try_api.py <customer number>

It asks for a refresh token without echoing it. The login server replaces the
refresh token every time it is used, so this script saves the new one to
tools/refresh_token.txt (readable only by you). Use THAT token when you set up
Home Assistant: the one you pasted no longer works afterwards.

Pass --twice to renew two times in a row, which proves the rotation works.
"""

from __future__ import annotations

import asyncio
import getpass
import importlib.util
import os
import sys
from datetime import date
from pathlib import Path

import aiohttp

HERE = Path(__file__).resolve().parent
TOKEN_FILE = HERE / "refresh_token.txt"

_spec = importlib.util.spec_from_file_location(
    "asfyn_api", HERE.parent / "custom_components" / "asfyn" / "api.py"
)
api = importlib.util.module_from_spec(_spec)
sys.modules["asfyn_api"] = api
_spec.loader.exec_module(api)


def save_token(token: str) -> None:
    fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(token)
    print(f"  new refresh token saved to {TOKEN_FILE}")


async def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 1:
        sys.exit(__doc__)
    customer_id = args[0]
    twice = "--twice" in sys.argv

    if TOKEN_FILE.exists() and input(f"Use the token in {TOKEN_FILE.name}? [Y/n] ").lower() != "n":
        token = TOKEN_FILE.read_text().strip()
    else:
        token = getpass.getpass("Refresh token (hidden): ")

    async with aiohttp.ClientSession() as session:
        client = api.AsFynClient(session, token, on_refresh_token=save_token)

        print("Renewing login...")
        await client.refresh()
        print("  ok, got an access token")
        if twice:
            await client.refresh()
            print("  second renewal ok: rotation works")

        estates = await client.get_estates(customer_id)
        for estate in estates:
            print(f"Estate {estate.id}: {estate.address}{' (primary)' if estate.primary else ''}")
            for product in await client.get_products(customer_id, estate.id):
                print(f"  {product.type:<8} meter {product.meter} installation {product.installation} {product.name}")
                if product.type != "heat":
                    continue
                today = date.today()
                for unit in (api.UNIT_ENERGY, api.UNIT_VOLUME):
                    readings = await client.get_month(
                        customer_id, estate.id, product, unit, today.year, today.month
                    )
                    total = sum(r.value for r in readings)
                    last = readings[-1] if readings else None
                    print(
                        f"    {unit}: {len(readings)} days this month, total {total:.2f}"
                        + (f", latest {last.day} = {last.value}" if last else "")
                    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except api.AsFynAuthError as err:
        sys.exit(f"Login rejected: {err}. Copy a fresh refresh token from the browser.")
