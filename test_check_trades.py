"""Tests for the checks in check_trades.py. No internet, RPC or database needed."""

import json
from pathlib import Path

import pytest
from eth_abi import encode

from check_trades import (
    SETTLE_ID,
    SETTLE_TYPES,
    Order,
    check_transaction,
    expected_amounts,
    find_problems,
    hash_order,
    price_improvement,
    read_orders,
)
from fetch_trades import SETTLEMENT_CONTRACT, Trade

# Real transactions copied from the chain, with the trades saved for them.
EXAMPLES = json.loads(Path(__file__).with_name("test_transactions.json").read_text(encoding="utf-8"))
ORDER_KINDS = ["sell", "buy", "sell_partial", "buy_partial"]

WRONG_TOKENS = "tokens differ from the signed order"
WORSE_THAN_LIMIT = "worse than the signed limit price"
WRONG_AMOUNTS = "amounts don't match the clearing prices"

TOKEN_A = "0x" + "aa" * 20
TOKEN_B = "0x" + "bb" * 20
OWNER = "0x" + "cc" * 20


def load_example(name):
    """Return the trades and the transaction of a real example."""
    example = EXAMPLES[name]
    trades = [Trade(**trade) for trade in example["trades"]]
    tx = {"to": example["to"], "input": bytes.fromhex(example["input"][2:])}
    return trades, tx


def check_one(trade, tx):
    """Check a single trade and return its result."""
    [check] = check_transaction([trade], tx)
    return check


def make_order(**changes):
    """A made-up order: sell 1000 A for at least 2000 B, filled at exactly that price."""
    order = Order(
        sell_token=TOKEN_A,
        buy_token=TOKEN_B,
        receiver=OWNER,
        sell_amount=1000,
        buy_amount=2000,
        valid_to=1_800_000_000,
        app_data=bytes(32),
        fee_amount=0,
        is_buy=False,
        partially_fillable=False,
        sell_balance="erc20",
        buy_balance="erc20",
        executed_amount=0,
        sell_price=2,
        buy_price=1,
    )
    return order._replace(**changes)


def make_trade(**changes):
    """A made-up trade that fills make_order() exactly."""
    trade = Trade(
        block_number=1,
        log_index=1,
        tx_hash="0x" + "11" * 32,
        order_uid="0x" + "00" * 56,
        sell_token=TOKEN_A,
        buy_token=TOKEN_B,
        sell_amount=1000,
        buy_amount=2000,
        fee_amount=0,
    )
    return trade._replace(**changes)


def make_input(order, flags, executed_amounts):
    """Build settle() input that fills the same order once per executed amount."""
    trades = [
        (0, 1, order.receiver, order.sell_amount, order.buy_amount, order.valid_to)
        + (order.app_data, order.fee_amount, flags, executed, b"")
        for executed in executed_amounts
    ]
    tokens = [order.sell_token, order.buy_token]
    prices = [order.sell_price, order.buy_price]
    return SETTLE_ID + encode(SETTLE_TYPES, [tokens, prices, trades, [[], [], []]])


# 1. Real trades get the right result


@pytest.mark.parametrize("name", ORDER_KINDS + ["two_trades", "through_another_contract"])
def test_real_trades_are_ok(name):
    trades, tx = load_example(name)
    checks = check_transaction(trades, tx)
    assert [(check.status, check.problems) for check in checks] == [("ok", "")] * len(trades)
    assert [check.log_index for check in checks] == [trade.log_index for trade in trades]


def test_unknown_input_format_is_unreadable():
    [trade], tx = load_example("unreadable")
    check = check_one(trade, tx)
    assert check.status == "unreadable"
    assert check.improvement_bps is None
    assert check.called_contract == tx["to"]


def test_each_trade_is_matched_to_its_own_order():
    trades, tx = load_example("two_trades")
    checks = check_transaction(trades[::-1], tx)  # reversed, so position can't be used
    assert [check.status for check in checks] == ["ok", "ok"]


# 2. Altered trades are caught


@pytest.mark.parametrize("name", ORDER_KINDS)
@pytest.mark.parametrize("field, change", [("buy_amount", -1), ("sell_amount", 1), ("fee_amount", 1)])
def test_amount_off_by_one_fails(name, field, change):
    [trade], tx = load_example(name)
    altered = trade._replace(**{field: getattr(trade, field) + change})
    check = check_one(altered, tx)
    assert check.status == "failed"
    assert WRONG_AMOUNTS in check.problems
    assert check.improvement_bps is None


@pytest.mark.parametrize("field", ["sell_token", "buy_token"])
def test_wrong_token_fails(field):
    [trade], tx = load_example("sell")
    check = check_one(trade._replace(**{field: SETTLEMENT_CONTRACT}), tx)
    assert (check.status, check.problems) == ("failed", WRONG_TOKENS)


def test_altered_order_uid_is_unreadable():
    [trade], tx = load_example("sell")
    altered = trade._replace(order_uid="0x" + "00" * 56)
    assert check_one(altered, tx).status == "unreadable"


def test_altered_signed_terms_are_unreadable():
    [trade], tx = load_example("sell")
    signed = trade.sell_amount.to_bytes(32, "big")
    altered = (trade.sell_amount + 1).to_bytes(32, "big")
    assert signed in tx["input"]
    tx["input"] = tx["input"].replace(signed, altered)
    assert check_one(trade, tx).status == "unreadable"


# 3. Edges of the limit price


def test_exactly_at_the_limit_is_ok():
    assert find_problems(make_trade(), make_order()) == []


@pytest.mark.parametrize("change", [{"buy_amount": 1999}, {"sell_amount": 1001}])
def test_one_unit_worse_than_the_limit_fails(change):
    assert WORSE_THAN_LIMIT in find_problems(make_trade(**change), make_order())


def test_better_than_the_limit_is_ok():
    order = make_order(sell_price=3)
    assert find_problems(make_trade(buy_amount=3000), order) == []


def test_fee_does_not_count_against_the_limit():
    order = make_order(fee_amount=10)
    assert find_problems(make_trade(sell_amount=1010, fee_amount=10), order) == []


# 4. Rounding, fees and price improvement, with numbers you can check by hand


@pytest.mark.parametrize(
    "changes, expected",
    [
        # Sell 10 at 1/3: 3.33 rounds up to 4, in the owner's favour.
        ({"sell_amount": 10, "sell_price": 1, "buy_price": 3}, (10, 4, 0)),
        # Buy 10 at 1/3: 3.33 rounds down to 3, in the owner's favour.
        ({"is_buy": True, "buy_amount": 10, "sell_price": 3, "buy_price": 1}, (3, 10, 0)),
        # Not partially fillable: the whole fee is charged, on top of the amount sold.
        ({"fee_amount": 7}, (1007, 2000, 7)),
        # Half filled: half the amounts, and half of the fee of 7 rounded down to 3.
        ({"partially_fillable": True, "executed_amount": 500, "fee_amount": 7}, (503, 1000, 3)),
        (
            {"is_buy": True, "partially_fillable": True, "executed_amount": 1000, "fee_amount": 7},
            (503, 1000, 3),
        ),
    ],
)
def test_expected_amounts(changes, expected):
    assert expected_amounts(make_order(**changes)) == expected


@pytest.mark.parametrize(
    "trade_changes, expected",
    [
        ({}, 0),
        ({"buy_amount": 2020}, 100),  # 20 more than 2000 is 1%
        ({"buy_amount": 4000}, 10_000),  # twice as much is 100%
        ({"sell_amount": 1010, "fee_amount": 10, "buy_amount": 2020}, 100),  # fee ignored
    ],
)
def test_price_improvement(trade_changes, expected):
    assert price_improvement(make_trade(**trade_changes), make_order()) == expected


def test_price_improvement_is_unknown_without_a_limit():
    assert price_improvement(make_trade(), make_order(buy_amount=0)) is None


# 5. Cases no saved trade contains


def test_order_filled_twice_uses_each_fill_once():
    order = make_order(partially_fillable=True)
    tx = {"to": SETTLEMENT_CONTRACT, "input": make_input(order, flags=2, executed_amounts=[100, 300])}
    uid = hash_order(order) + "00" * 24
    first = make_trade(order_uid=uid, sell_amount=100, buy_amount=200)
    second = make_trade(order_uid=uid, sell_amount=300, buy_amount=600)

    checks = check_transaction([first, second, second], tx)
    # There were only two fills, so a third trade has nothing left to match.
    assert [check.status for check in checks] == ["ok", "ok", "unreadable"]


@pytest.mark.parametrize(
    "flags, expected",
    [
        (0b00000, (False, False, "erc20", "erc20")),
        (0b00001, (True, False, "erc20", "erc20")),
        (0b00010, (False, True, "erc20", "erc20")),
        (0b00100, (False, False, "erc20", "erc20")),
        (0b01000, (False, False, "external", "erc20")),
        (0b01100, (False, False, "internal", "erc20")),
        (0b10000, (False, False, "erc20", "internal")),
    ],
)
def test_flags_are_unpacked(flags, expected):
    orders = read_orders(make_input(make_order(), flags, executed_amounts=[0]))
    [[order]] = orders.values()
    assert (order.is_buy, order.partially_fillable, order.sell_balance, order.buy_balance) == expected


# 6. Bad input


@pytest.mark.parametrize(
    "tx_input",
    [b"", b"\x01\x02\x03\x04", SETTLE_ID, SETTLE_ID + b"\xff" * 400],
    ids=["empty", "other call", "settle ID only", "settle ID then junk"],
)
def test_bad_input_is_unreadable(tx_input):
    [trade], tx = load_example("sell")
    assert check_one(trade, {"to": tx["to"], "input": tx_input}).status == "unreadable"


def test_cut_off_input_is_unreadable():
    [trade], tx = load_example("sell")
    tx["input"] = tx["input"][: len(tx["input"]) // 2]
    assert check_one(trade, tx).status == "unreadable"


def test_real_call_is_found_after_a_chance_match():
    [trade], tx = load_example("sell")
    tx["input"] = SETTLE_ID + b"\xff" * 400 + tx["input"]
    assert check_one(trade, tx).status == "ok"
