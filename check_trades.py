"""Check saved trades against the orders their owners signed, and save the results.

ok:         every check passed.
limit_ok:   the order came from CoW's API, so there were no clearing prices to check.
            Everything else passed.
failed:     at least one check failed.
unreadable: the signed order wasn't found, so nothing was checked. Each run tries again.
"""

import sys
import time
from collections import defaultdict
from typing import NamedTuple

import requests
from eth_abi import decode, encode
from eth_abi.exceptions import DecodingError
from web3 import Web3

from fetch_trades import SETTLEMENT_CONTRACT, Trade, connect
from save_trades import connect_database

# Transactions fetched per request, and saved per database transaction.
BATCH_SIZE = 50

ORDER_API_URL = "https://api.cow.fi/mainnet/api/v1/orders/"
API_MAX_ATTEMPTS = 6
API_SESSION = requests.Session()  # keeps the connection open between requests

NO_ADDRESS = "0x" + "00" * 20

# One %s per Check field, in the same order. Only an unreadable result can be replaced.
INSERT_CHECK = """
INSERT INTO trade_checks (
    block_number, log_index, status, problems, improvement_bps, called_contract
)
VALUES (%s, %s, %s, %s, %s, %s)
ON CONFLICT (block_number, log_index) DO UPDATE
SET status = EXCLUDED.status,
    problems = EXCLUDED.problems,
    improvement_bps = EXCLUDED.improvement_bps,
    called_contract = EXCLUDED.called_contract
WHERE trade_checks.status = 'unreadable'
"""

# The input of settle(): tokens, clearing prices, trades, interactions.
SETTLE_TYPES = [
    "address[]",
    "uint256[]",
    "(uint256,uint256,address,uint256,uint256,uint32,bytes32,uint256,uint256,uint256,bytes)[]",
    "(address,uint256,bytes)[][3]",
]
# Each of the four is stored further on in the data, so the arguments begin with four
# 32-byte numbers saying where. With no other arguments, the first says 128 (0x80):
# right after those four.
SETTLE_ARGS_START = (0x80).to_bytes(32, "big")


def hash_text(text):
    return bytes(Web3.keccak(text=text))


# Orders are signed using the EIP-712 standard. The domain ties a signature to this
# contract on this chain, so it can't be reused anywhere else.
DOMAIN_HASH = bytes(
    Web3.keccak(
        encode(
            ["bytes32", "bytes32", "bytes32", "uint256", "address"],
            [
                hash_text(
                    "EIP712Domain(string name,string version,"
                    "uint256 chainId,address verifyingContract)"
                ),
                hash_text("Gnosis Protocol"),
                hash_text("v2"),
                1,
                SETTLEMENT_CONTRACT,
            ],
        )
    )
)
ORDER_TYPE_HASH = hash_text(
    "Order(address sellToken,address buyToken,address receiver,uint256 sellAmount,"
    "uint256 buyAmount,uint32 validTo,bytes32 appData,uint256 feeAmount,string kind,"
    "bool partiallyFillable,string sellTokenBalance,string buyTokenBalance)"
)


class Order(NamedTuple):
    """The signed terms of an order, plus how the settlement filled it."""

    sell_token: str
    buy_token: str
    receiver: str
    sell_amount: int
    buy_amount: int
    valid_to: int
    app_data: bytes
    fee_amount: int
    is_buy: bool
    partially_fillable: bool
    sell_balance: str
    buy_balance: str
    # Not signed: chosen by the settlement. None if the order came from the API.
    executed_amount: int | None
    sell_price: int | None
    buy_price: int | None


class Check(NamedTuple):
    """The result for one trade. Same names and order as the columns in schema.sql."""

    block_number: int
    log_index: int
    status: str
    problems: str
    improvement_bps: int | None
    called_contract: str


def hash_order(order):
    """Return the hash the owner signed. It is also the first 32 bytes of the order UID."""
    order_hash = Web3.keccak(
        encode(
            ["bytes32", "address", "address", "address", "uint256", "uint256", "uint32"]
            + ["bytes32", "uint256", "bytes32", "bool", "bytes32", "bytes32"],
            [
                ORDER_TYPE_HASH,
                order.sell_token,
                order.buy_token,
                order.receiver,
                order.sell_amount,
                order.buy_amount,
                order.valid_to,
                order.app_data,
                order.fee_amount,
                hash_text("buy" if order.is_buy else "sell"),
                order.partially_fillable,
                hash_text(order.sell_balance),
                hash_text(order.buy_balance),
            ],
        )
    )
    return Web3.to_hex(Web3.keccak(b"\x19\x01" + DOMAIN_HASH + order_hash))


def read_orders(tx_input):
    """Return {order hash: [orders]} for all settle() arguments found in a transaction's input.

    An input is a 4-byte function ID, then that function's arguments. Some settlements go
    through another contract, which carries settle()'s four arguments in one of two ways:
    - as the first four arguments of its own function, so they start at byte 4;
    - somewhere inside its input, where they start with the number 128 (0x80).
    A direct settle() call fits both. So we try byte 4, then every later place that says 128.
    """
    orders = defaultdict(list)
    position = 4
    while position != -1:
        try:
            tokens, prices, trades, _ = decode(SETTLE_TYPES, tx_input[position:], strict=False)
        except (DecodingError, OverflowError):
            # Not settle() arguments: another function's, or 32 bytes that said 128 by chance.
            # OverflowError means a length too big to read.
            trades = []
        for trade in trades:
            sell, buy, receiver, sell_amount, buy_amount, valid_to, app_data, fee, flags, filled, _ = trade
            if max(sell, buy) >= min(len(tokens), len(prices)):
                continue  # no such token or price, so these weren't real arguments
            # flags packs the yes/no options into the bits of one number.
            order = Order(
                sell_token=tokens[sell],
                buy_token=tokens[buy],
                receiver=receiver,
                sell_amount=sell_amount,
                buy_amount=buy_amount,
                valid_to=valid_to,
                app_data=app_data,
                fee_amount=fee,
                is_buy=bool(flags & 1),
                partially_fillable=bool(flags & 2),
                sell_balance=("erc20", "erc20", "external", "internal")[flags >> 2 & 3],
                buy_balance="internal" if flags & 16 else "erc20",
                executed_amount=filled,
                sell_price=prices[sell],
                buy_price=prices[buy],
            )
            orders[hash_order(order)].append(order)
        position = tx_input.find(SETTLE_ARGS_START, position + 1)
    return orders


def fetch_api_order(order_uid):
    """Return CoW's API record of an order, or None if the API doesn't know it."""
    for attempt in range(1, API_MAX_ATTEMPTS + 1):
        response = API_SESSION.get(ORDER_API_URL + order_uid, timeout=20)
        # 429 means too many requests, so wait 1, 2, 4... seconds and ask again.
        if response.status_code != 429 or attempt == API_MAX_ATTEMPTS:
            break
        time.sleep(2 ** (attempt - 1))
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json()


def read_api_order(record, order_uid):
    """Turn an API record into an Order, or None if it isn't what the owner signed.

    The API is not trusted: the terms must hash to the order UID, which is on the chain.
    """
    order = Order(
        sell_token=record["sellToken"],
        buy_token=record["buyToken"],
        receiver=record["receiver"] or NO_ADDRESS,
        sell_amount=int(record["sellAmount"]),
        buy_amount=int(record["buyAmount"]),
        valid_to=record["validTo"],
        app_data=bytes.fromhex(record["appData"][2:]),
        fee_amount=int(record["feeAmount"]),
        is_buy=record["kind"] == "buy",
        partially_fillable=record["partiallyFillable"],
        sell_balance=record["sellTokenBalance"],
        buy_balance=record["buyTokenBalance"],
        executed_amount=None,
        sell_price=None,
        buy_price=None,
    )
    return order if hash_order(order) == order_uid[:66] else None


def expected_fee(order, filled):
    """Return the fee for a fill. A partial fill pays its share, rounded down."""
    if not order.partially_fillable:
        return order.fee_amount
    return order.fee_amount * filled // (order.buy_amount if order.is_buy else order.sell_amount)


def expected_amounts(order):
    """Recalculate (sell amount, buy amount, fee) the way the settlement contract does."""
    if order.is_buy:
        bought = order.executed_amount if order.partially_fillable else order.buy_amount
        sold = bought * order.buy_price // order.sell_price
        fee = expected_fee(order, bought)
    else:
        sold = order.executed_amount if order.partially_fillable else order.sell_amount
        bought = -(-sold * order.sell_price // order.buy_price)  # rounds up
        fee = expected_fee(order, sold)
    return sold + fee, bought, fee


def fill_fits_order(trade, order):
    """Without clearing prices, check only the side the order fixed, and the fee."""
    if order.is_buy:
        filled, total = trade.buy_amount, order.buy_amount
    else:
        filled, total = trade.sell_amount - trade.fee_amount, order.sell_amount
    size_fits = filled <= total if order.partially_fillable else filled == total
    return size_fits and trade.fee_amount == expected_fee(order, filled)


def find_problems(trade, order):
    """Return a list of everything wrong with a trade. Empty means it is ok."""
    problems = []

    # An order UID is the order hash (32 bytes), the owner (20) and the expiry (4), in hex
    # after "0x". The hash was already matched when the order was found.
    if trade.order_uid[66:106] != trade.owner[2:].lower():
        problems.append("owner differs from the order UID")
    if trade.order_uid[106:] != f"{order.valid_to:08x}":
        problems.append("expiry differs from the order UID")
    if (trade.sell_token.lower(), trade.buy_token.lower()) != (order.sell_token, order.buy_token):
        problems.append("tokens differ from the signed order")

    # bought / sold must be at least buy_amount / sell_amount. Multiplying both
    # sides gives the same answer without dividing, so nothing is rounded.
    sold = trade.sell_amount - trade.fee_amount
    if trade.buy_amount * order.sell_amount < sold * order.buy_amount:
        problems.append("worse than the signed limit price")

    if order.sell_price is None:
        if not fill_fits_order(trade, order):
            problems.append("filled amount or fee doesn't fit the signed order")
    elif (trade.sell_amount, trade.buy_amount, trade.fee_amount) != expected_amounts(order):
        problems.append("amounts don't match the clearing prices")
    return problems


def price_improvement(trade, order):
    """Return how much better than the limit the price was, in basis points (100 = 1%)."""
    limit = (trade.sell_amount - trade.fee_amount) * order.buy_amount
    if limit == 0:
        return None  # a limit of 0 accepts any price, so there is nothing to compare
    return (trade.buy_amount * order.sell_amount - limit) * 10_000 // limit


def load_unchecked_trades(conn):
    """Return every trade that is new or was unreadable, grouped by transaction hash."""
    rows = conn.execute(
        """
        SELECT block_number, log_index, tx_hash, order_uid, sell_token, buy_token,
               sell_amount, buy_amount, fee_amount, owner
        FROM trades
        WHERE NOT EXISTS (
            SELECT 1 FROM trade_checks
            WHERE trade_checks.block_number = trades.block_number
              AND trade_checks.log_index = trades.log_index
              AND trade_checks.status <> 'unreadable'
        )
        ORDER BY block_number, log_index
        """
    )
    trades = defaultdict(list)
    for row in rows:
        # Postgres returns NUMERIC as Decimal, so turn the amounts back into int.
        trade = Trade(*row[:6], *map(int, row[6:9]), row[9])
        trades[trade.tx_hash].append(trade)
    return trades


def fetch_transactions(w3, tx_hashes):
    """Return the transactions in the same order, using one request for all of them."""
    with w3.batch_requests() as batch:
        for tx_hash in tx_hashes:
            batch.add(w3.eth.get_transaction(tx_hash))
        return batch.execute()


def find_order(trade, orders, fetch_record):
    """Return the trade's signed order from the transaction, else from the API, else None."""
    matches = orders[trade.order_uid[:66]]  # "0x" + 64 hex digits = 32 bytes
    if matches:
        return matches.pop(0)  # if an order was filled twice, use its fills in turn
    record = fetch_record(trade.order_uid)
    return read_api_order(record, trade.order_uid) if record else None


def check_transaction(trades, tx, fetch_record):
    """Return a Check for each trade in one transaction.

    fetch_record is called with an order UID when the order isn't in the transaction.
    """
    orders = read_orders(bytes(tx["input"]))
    checks = []
    for trade in trades:
        order = find_order(trade, orders, fetch_record)
        problems = find_problems(trade, order) if order else []
        if order is None:
            status = "unreadable"
        elif problems:
            status = "failed"
        elif order.sell_price is None:
            status = "limit_ok"
        else:
            status = "ok"
        passed = status in ("ok", "limit_ok")
        checks.append(
            Check(
                block_number=trade.block_number,
                log_index=trade.log_index,
                status=status,
                problems="; ".join(problems),
                improvement_bps=price_improvement(trade, order) if passed else None,
                called_contract=tx["to"],
            )
        )
    return checks


def check_new_trades(w3, conn):
    """Check every unchecked trade, saving the results one batch at a time."""
    trades_by_tx = load_unchecked_trades(conn)
    tx_hashes = list(trades_by_tx)
    print(f"Checking new or unreadable trades in {len(tx_hashes)} transactions")

    # Each batch is all-or-nothing. If one fails, the batches before it stay saved
    # and the next run checks only what is left.
    for start in range(0, len(tx_hashes), BATCH_SIZE):
        batch = tx_hashes[start : start + BATCH_SIZE]
        checks = []
        for tx_hash, tx in zip(batch, fetch_transactions(w3, batch)):
            checks.extend(check_transaction(trades_by_tx[tx_hash], tx, fetch_api_order))
        with conn.transaction(), conn.cursor() as cur:
            cur.executemany(INSERT_CHECK, checks)


def print_summary(conn):
    """Print the totals for every result saved so far. Return how many need attention."""
    totals = dict(conn.execute("SELECT status, COUNT(*) FROM trade_checks GROUP BY status"))
    print(f"Results saved for {sum(totals.values())} trades")
    for status in ("ok", "limit_ok", "failed", "unreadable"):
        print(f"{status}: {totals.get(status, 0)}")

    for status, block_number, log_index, tx_hash, problems in conn.execute(
        "SELECT status, block_number, log_index, tx_hash, problems"
        " FROM trade_checks JOIN trades USING (block_number, log_index)"
        " WHERE status IN ('failed', 'unreadable') ORDER BY block_number, log_index"
    ):
        reason = problems or "signed order not found"
        print(f"{status.upper()} block {block_number}, log {log_index}, {tx_hash}: {reason}")

    # percentile_disc(0.5) is the median: the middle value when they are sorted.
    median = conn.execute(
        "SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY improvement_bps) FROM trade_checks"
    ).fetchone()[0]
    if median is not None:
        print(f"Median price improvement over the limit: {median} basis points (100 = 1%)")
    return totals.get("failed", 0) + totals.get("unreadable", 0)


def main():
    w3 = connect()
    with connect_database() as conn:
        try:
            check_new_trades(w3, conn)
        except requests.RequestException as error:
            sys.exit(
                f"The RPC or CoW's API didn't answer properly: {error}\n"
                "Finished batches are saved. Run this again to check the rest."
            )
        need_attention = print_summary(conn)
    if need_attention:
        sys.exit(2)  # lets run_daily.ps1 tell a trade to look at (2) from an error (1)


if __name__ == "__main__":
    main()
