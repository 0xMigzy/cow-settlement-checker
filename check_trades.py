"""Check every saved trade against the order its owner signed. Reads only, saves nothing."""

from collections import Counter, defaultdict
from statistics import median_low
from typing import NamedTuple

from eth_abi import decode, encode
from eth_abi.exceptions import DecodingError
from web3 import Web3

from fetch_trades import SETTLEMENT_CONTRACT, Trade, connect
from save_trades import connect_database

# Transactions fetched per request.
BATCH_SIZE = 50

# The input of settle(): tokens, clearing prices, trades, interactions.
SETTLE_TYPES = [
    "address[]",
    "uint256[]",
    "(uint256,uint256,address,uint256,uint256,uint32,bytes32,uint256,uint256,uint256,bytes)[]",
    "(address,uint256,bytes)[][3]",
]
# A function call starts with the first 4 bytes of its signature's hash.
SETTLE_ID = bytes(Web3.keccak(text=f"settle({','.join(SETTLE_TYPES)})")[:4])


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
    # Not signed: chosen by the settlement.
    executed_amount: int
    sell_price: int
    buy_price: int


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
    """Return {order hash: [orders]} for every settle() call found in a transaction's input.

    Some settlements go through another contract, which carries the settle() call inside
    its own input, so we look for it anywhere and not only at the start.
    """
    orders = defaultdict(list)
    position = tx_input.find(SETTLE_ID)
    while position != -1:
        try:
            tokens, prices, trades, _ = decode(SETTLE_TYPES, tx_input[position + 4 :], strict=False)
        except DecodingError:
            trades = []  # these 4 bytes were there by chance, not a settle() call
        for trade in trades:
            sell, buy, receiver, sell_amount, buy_amount, valid_to, app_data, fee, flags, filled, _ = trade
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
        position = tx_input.find(SETTLE_ID, position + 1)
    return orders


def expected_amounts(order):
    """Recalculate (sell amount, buy amount, fee) the way the settlement contract does."""
    if order.is_buy:
        bought = order.executed_amount if order.partially_fillable else order.buy_amount
        sold = bought * order.buy_price // order.sell_price
        filled, total = bought, order.buy_amount
    else:
        sold = order.executed_amount if order.partially_fillable else order.sell_amount
        bought = -(-sold * order.sell_price // order.buy_price)  # rounds up
        filled, total = sold, order.sell_amount
    fee = order.fee_amount
    if order.partially_fillable:
        fee = fee * filled // total
    return sold + fee, bought, fee


def find_problems(trade, order):
    """Return a list of everything wrong with a trade. Empty means it is ok."""
    problems = []
    if (trade.sell_token.lower(), trade.buy_token.lower()) != (order.sell_token, order.buy_token):
        problems.append("tokens differ from the signed order")

    # bought / sold must be at least buy_amount / sell_amount. Multiplying both
    # sides gives the same answer without dividing, so nothing is rounded.
    sold = trade.sell_amount - trade.fee_amount
    if trade.buy_amount * order.sell_amount < sold * order.buy_amount:
        problems.append("worse than the signed limit price")

    if (trade.sell_amount, trade.buy_amount, trade.fee_amount) != expected_amounts(order):
        problems.append("amounts don't match the clearing prices")
    return problems


def price_improvement(trade, order):
    """Return how much better than the limit the price was, in basis points (100 = 1%)."""
    limit = (trade.sell_amount - trade.fee_amount) * order.buy_amount
    return (trade.buy_amount * order.sell_amount - limit) * 10_000 // limit


def load_trades(conn):
    """Return every saved trade, grouped by transaction hash."""
    rows = conn.execute(
        "SELECT block_number, log_index, tx_hash, order_uid, sell_token, buy_token,"
        " sell_amount, buy_amount, fee_amount FROM trades ORDER BY block_number, log_index"
    )
    trades = defaultdict(list)
    for row in rows:
        # Postgres returns NUMERIC as Decimal, so turn the amounts back into int.
        trade = Trade(*row[:6], *map(int, row[6:]))
        trades[trade.tx_hash].append(trade)
    return trades


def fetch_transactions(w3, tx_hashes):
    """Return the transactions in the same order, using one request for all of them."""
    with w3.batch_requests() as batch:
        for tx_hash in tx_hashes:
            batch.add(w3.eth.get_transaction(tx_hash))
        return batch.execute()


def check_transaction(trades, tx_input):
    """Yield (trade, status, problems, order) for each trade in one transaction.

    unreadable means the signed order wasn't found in the input, so nothing was checked.
    """
    orders = read_orders(tx_input)
    for trade in trades:
        matches = orders[trade.order_uid[:66]]  # "0x" + 64 hex digits = 32 bytes
        if not matches:
            yield trade, "unreadable", [], None
            continue
        order = matches.pop(0)  # if an order was filled twice, use its fills in turn
        problems = find_problems(trade, order)
        yield trade, "failed" if problems else "ok", problems, order


def main():
    w3 = connect()
    with connect_database() as conn:
        trades_by_tx = load_trades(conn)

    totals = Counter()
    unreadable_contracts = Counter()
    improvements = []
    tx_hashes = list(trades_by_tx)
    for start in range(0, len(tx_hashes), BATCH_SIZE):
        batch = tx_hashes[start : start + BATCH_SIZE]
        for tx_hash, tx in zip(batch, fetch_transactions(w3, batch)):
            results = check_transaction(trades_by_tx[tx_hash], bytes(tx["input"]))
            for trade, status, problems, order in results:
                totals[status] += 1
                if status == "failed":
                    print(f"FAILED block {trade.block_number}, log {trade.log_index}, {tx_hash}")
                    print(f"  {'; '.join(problems)}")
                elif status == "unreadable":
                    unreadable_contracts[tx["to"]] += 1
                elif order.buy_amount > 0:  # a limit of 0 accepts any price
                    improvements.append(price_improvement(trade, order))

    print(f"Read {totals.total()} trades in {len(tx_hashes)} transactions")
    for status in ("ok", "failed", "unreadable"):
        print(f"{status}: {totals[status]}")
    for contract, count in unreadable_contracts.most_common():
        print(f"  {count} sent through {contract}")
    if improvements:
        print(f"Median price improvement over the limit: {median_low(improvements)} basis points (100 = 1%)")


if __name__ == "__main__":
    main()
