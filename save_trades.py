"""Save new CoW Protocol Trade events to Postgres, resuming from the last saved block."""

import os
import sys

import psycopg
import requests
from dotenv import load_dotenv

from fetch_trades import BLOCK_COUNT, connect, get_trades

# Blocks fetched per request, and saved per transaction.
CHUNK_SIZE = 1000

# One %s per Trade field, in the same order. A trade that is already saved is skipped.
INSERT_TRADE = """
INSERT INTO trades (
    block_number, log_index, tx_hash, order_uid, sell_token, buy_token,
    sell_amount, buy_amount, fee_amount, owner
)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (block_number, log_index) DO NOTHING
"""


def connect_database():
    """Connect to the Postgres database named by DATABASE_URL in .env."""
    load_dotenv()
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        sys.exit("DATABASE_URL is missing. Add it to .env")

    # autocommit makes each conn.transaction() below commit as soon as it ends.
    try:
        return psycopg.connect(database_url, autocommit=True, connect_timeout=10)
    except psycopg.OperationalError as error:
        sys.exit(f"Could not connect to Postgres. Is Ubuntu running?\n{error}")


def get_last_saved_block(conn):
    """Return the highest saved block number, or None if the table is empty."""
    return conn.execute("SELECT MAX(block_number) FROM trades").fetchone()[0]


def save_trades(conn, trades):
    """Insert the trades and return how many were new."""
    with conn.cursor() as cur:
        cur.executemany(INSERT_TRADE, trades)
        return cur.rowcount


def save_new_trades(w3, conn):
    """Save every trade after the last saved block, up to the newest finalized block."""
    # Finalized blocks can no longer be replaced, so saved trades stay correct.
    last_block = w3.eth.get_block("finalized")["number"]

    last_saved = get_last_saved_block(conn)
    if last_saved is None:
        first_block = last_block - BLOCK_COUNT + 1
    else:
        first_block = last_saved + 1

    if first_block > last_block:
        print(f"Nothing new: saved up to block {last_saved}, finalized is {last_block}")
        return

    # Oldest chunk first, each one all-or-nothing. If one fails, everything before
    # it is saved and the next run starts again from there, so no gap is left.
    for chunk_first in range(first_block, last_block + 1, CHUNK_SIZE):
        chunk_last = min(chunk_first + CHUNK_SIZE - 1, last_block)
        trades = get_trades(w3, chunk_first, chunk_last)
        with conn.transaction():
            added = save_trades(conn, trades)
        print(f"Blocks {chunk_first} to {chunk_last}: saved {added} trades")


def main():
    w3 = connect()

    with connect_database() as conn:
        try:
            save_new_trades(w3, conn)
        except requests.HTTPError as error:
            if error.response.status_code != 403:
                raise
            sys.exit(
                f"The RPC refused the request: {error.response.text.strip()}\n"
                "If the blocks are too old for it, set this in .env and run again:\n"
                "RPC_URL=https://rpc.mevblocker.io"
            )


if __name__ == "__main__":
    main()
