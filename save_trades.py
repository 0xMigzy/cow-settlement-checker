"""Save CoW Protocol Trade events from the last 50 finalized blocks to Postgres."""

import os
import sys

import psycopg

from fetch_trades import BLOCK_COUNT, connect, get_trades

# One %s per Trade field, in the same order. A trade that is already saved is skipped.
INSERT_TRADE = """
INSERT INTO trades (
    block_number, log_index, tx_hash, order_uid, sell_token, buy_token,
    sell_amount, buy_amount, fee_amount
)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (block_number, log_index) DO NOTHING
"""


def save_trades(conn, trades):
    """Insert the trades and return how many were new."""
    with conn.cursor() as cur:
        cur.executemany(INSERT_TRADE, trades)
        return cur.rowcount


def main():
    w3 = connect()  # also loads .env, so DATABASE_URL is available below
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        sys.exit("DATABASE_URL is missing. Add it to .env")

    # Finalized blocks can no longer be replaced, so saved trades stay correct.
    last_block = w3.eth.get_block("finalized")["number"]
    first_block = last_block - BLOCK_COUNT + 1
    trades = get_trades(w3, first_block, last_block)

    try:
        conn = psycopg.connect(database_url, connect_timeout=10)
    except psycopg.OperationalError as error:
        sys.exit(f"Could not connect to Postgres. Is Ubuntu running?\n{error}")

    # Leaving this block commits everything, or undoes everything if there was an error.
    with conn:
        added = save_trades(conn, trades)

    print(f"Found {len(trades)} trades in finalized blocks {first_block} to {last_block}")
    print(f"Saved {added} new, skipped {len(trades) - added} already saved")


if __name__ == "__main__":
    main()
