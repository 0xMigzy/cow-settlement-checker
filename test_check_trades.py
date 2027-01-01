"""Tests for the checks in check_trades.py. No internet, RPC or database needed."""

import json
from pathlib import Path

import pytest
import requests
from eth_abi import encode

import check_trades
from check_trades import (
    API_MAX_ATTEMPTS,
    NO_ADDRESS,
    SETTLE_ARGS_START,
    SETTLE_TYPES,
    Order,
    check_transaction,
    expected_amounts,
    fetch_api_order,
    find_problems,
    hash_order,
    price_improvement,
    read_api_order,
    read_orders,
)
from fetch_trades import SETTLEMENT_CONTRACT, Trade

# Real transactions copied from the chain, with the trades saved for them.
EXAMPLES = json.loads(Path(__file__).with_name("test_transactions.json").read_text(encoding="utf-8"))
ORDER_KINDS = ["sell", "buy", "sell_partial", "buy_partial"]

WRONG_OWNER = "owner differs from the order UID"
WRONG_EXPIRY = "expiry differs from the order UID"
WRONG_TOKENS = "tokens differ from the signed order"
WORSE_THAN_LIMIT = "worse than the signed limit price"
WRONG_AMOUNTS = "amounts don't match the clearing prices"
WRONG_FILL = "filled amount or fee doesn't fit the signed order"

SETTLE_ID = bytes.fromhex("13d79a0b")  # the function ID of settle(), as in the real examples

TOKEN_A = "0x" + "aa" * 20
TOKEN_B = "0x" + "bb" * 20
OWNER = "0x" + "cc" * 20
VALID_TO = 1_800_000_000
UID_END = "cc" * 20 + f"{VALID_TO:08x}"  # the owner and expiry at the end of an order UID


def load_example(name):
    """Return the trades and the transaction of a real example."""
    example = EXAMPLES[name]
    trades = [Trade(**trade) for trade in example["trades"]]
    tx = {"to": example["to"], "input": bytes.fromhex(example["input"][2:])}
    return trades, tx


def unknown_to_api(order_uid):
    """Stands in for the API when it doesn't know the order."""
    return None


def api_not_needed(order_uid):
    """Stands in for the API when the order is in the transaction."""
    raise AssertionError("the API should not be asked")


def check_one(trade, tx, fetch_record=unknown_to_api):
    """Check a single trade and return its result."""
    [check] = check_transaction([trade], tx, fetch_record)
    return check


def load_api_example():
    """Return a real trade, its transaction with the input removed, and the API's record.

    Without the input, the order can only come from the API.
    """
    [trade], tx = load_example("not_in_transaction")
    tx["input"] = b""
    return trade, tx, dict(EXAMPLES["not_in_transaction"]["api_record"])


def make_order(**changes):
    """A made-up order: sell 1000 A for at least 2000 B, filled at exactly that price."""
    order = Order(
        sell_token=TOKEN_A,
        buy_token=TOKEN_B,
        receiver=OWNER,
        sell_amount=1000,
        buy_amount=2000,
        valid_to=VALID_TO,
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
        order_uid="0x" + "00" * 32 + UID_END,
        sell_token=TOKEN_A,
        buy_token=TOKEN_B,
        sell_amount=1000,
        buy_amount=2000,
        fee_amount=0,
        owner=OWNER,
    )
    return trade._replace(**changes)


def make_input(order, flags, executed_amounts):
    """Build a settle() call that fills the same order once per executed amount."""
    trades = [
        (0, 1, order.receiver, order.sell_amount, order.buy_amount, order.valid_to)
        + (order.app_data, order.fee_amount, flags, executed, b"")
        for executed in executed_amounts
    ]
    tokens = [order.sell_token, order.buy_token]
    prices = [order.sell_price, order.buy_price]
    return SETTLE_ID + encode(SETTLE_TYPES, [tokens, prices, trades, [[], [], []]])


# 1. Real trades get the right result


# "not_in_transaction" has the settle() arguments inside its input, without the function ID.
# The "own_function" ones carry them as the first four arguments of another function.
REAL_EXAMPLES = ORDER_KINDS + [
    "two_trades",
    "through_another_contract",
    "not_in_transaction",
    "own_function_fead694d",
    "own_function_c88a0556",
    "own_function_135a2161",
]


@pytest.mark.parametrize("name", REAL_EXAMPLES)
def test_real_trades_are_ok(name):
    trades, tx = load_example(name)
    checks = check_transaction(trades, tx, api_not_needed)
    assert [(check.status, check.problems) for check in checks] == [("ok", "")] * len(trades)
    assert [check.log_index for check in checks] == [trade.log_index for trade in trades]


def test_order_found_nowhere_is_unreadable():
    trade, tx, _ = load_api_example()
    check = check_one(trade, tx, unknown_to_api)
    assert check.status == "unreadable"
    assert check.improvement_bps is None
    assert check.called_contract == tx["to"]


def test_each_trade_is_matched_to_its_own_order():
    trades, tx = load_example("two_trades")
    # Reversed, so the position can't be used.
    checks = check_transaction(trades[::-1], tx, api_not_needed)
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


def test_price_below_the_limit_fails():
    [trade], tx = load_example("sell")
    [[order]] = read_orders(tx["input"]).values()
    check = check_one(trade._replace(buy_amount=order.buy_amount - 1), tx)
    assert check.status == "failed"
    assert WORSE_THAN_LIMIT in check.problems


# The hash part of the UID still matches, so the order is found and then compared.
WRONG_UID_ENDS = [
    (lambda uid: uid[:66] + "11" * 20 + uid[106:], WRONG_OWNER),
    (lambda uid: uid[:106] + "00000001", WRONG_EXPIRY),
]


@pytest.mark.parametrize("alter, problem", WRONG_UID_ENDS, ids=["owner", "expiry"])
def test_wrong_owner_or_expiry_in_the_uid_fails(alter, problem):
    [trade], tx = load_example("sell")
    check = check_one(trade._replace(order_uid=alter(trade.order_uid)), tx)
    assert (check.status, check.problems) == ("failed", problem)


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
    uid = hash_order(order) + UID_END
    first = make_trade(order_uid=uid, sell_amount=100, buy_amount=200)
    second = make_trade(order_uid=uid, sell_amount=300, buy_amount=600)

    checks = check_transaction([first, second, second], tx, unknown_to_api)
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
    [
        b"",
        b"\x01\x02\x03\x04",
        SETTLE_ID + b"\xff" * 400,
        SETTLE_ARGS_START,
        SETTLE_ARGS_START + b"\xff" * 400,
    ],
    ids=["empty", "other call", "settle ID then junk", "start only", "start then junk"],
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
    tx["input"] = SETTLE_ARGS_START + b"\xff" * 400 + tx["input"]
    assert check_one(trade, tx).status == "ok"


@pytest.mark.parametrize(
    "prices, sell, buy",
    [([2, 1], 2, 1), ([2, 1], 0, 2), ([2], 0, 1)],
    ids=["no such sell token", "no such buy token", "no such price"],
)
def test_trade_with_a_token_index_out_of_range_is_skipped(prices, sell, buy):
    # Sells token 0 for token 0, so it is in range in all three cases.
    in_range = (0, 0, OWNER, 1000, 2000, VALID_TO, bytes(32), 0, 0, 0, b"")
    out_of_range = (sell, buy) + in_range[2:]
    trades = [out_of_range, in_range]
    arguments = encode(SETTLE_TYPES, [[TOKEN_A, TOKEN_B], prices, trades, [[], [], []]])
    orders = read_orders(SETTLE_ID + arguments)
    # The trade out of range is left out, and the one after it is still read.
    assert [order.sell_token for [order] in orders.values()] == [TOKEN_A]


def test_length_too_big_to_read_is_skipped():
    trade = (0, 1, OWNER, 1000, 2000, VALID_TO, bytes(32), 0, 0, 0, b"\x07")
    data = SETTLE_ID + encode(SETTLE_TYPES, [[TOKEN_A, TOKEN_B], [2, 1], [trade], [[], [], []]])
    # The signature b"\x07" is stored as its length, 1, then the byte itself.
    length, too_big = (1).to_bytes(32, "big"), (2**255).to_bytes(32, "big")
    assert data.count(length + b"\x07") == 1
    assert len(read_orders(data)) == 1
    assert read_orders(data.replace(length + b"\x07", too_big + b"\x07")) == {}


# 7. Orders from CoW's API


def test_order_from_the_api_is_limit_ok():
    trade, tx, record = load_api_example()
    check = check_one(trade, tx, {trade.order_uid: record}.get)
    assert (check.status, check.problems) == ("limit_ok", "")
    assert check.improvement_bps >= 0


@pytest.mark.parametrize(
    "field, value",
    [
        ("sellAmount", "1"),
        ("buyAmount", "1"),
        ("validTo", 1),
        ("receiver", SETTLEMENT_CONTRACT.lower()),
        ("kind", "buy"),
        ("partiallyFillable", True),
        ("sellTokenBalance", "internal"),
    ],
)
def test_false_api_record_is_unreadable(field, value):
    trade, tx, record = load_api_example()
    assert record[field] != value
    record[field] = value
    assert check_one(trade, tx, lambda order_uid: record).status == "unreadable"


def test_api_order_without_a_receiver_uses_the_zero_address():
    _, _, record = load_api_example()
    record["receiver"] = NO_ADDRESS
    with_zero = make_order(
        sell_token=record["sellToken"],
        buy_token=record["buyToken"],
        receiver=NO_ADDRESS,
        sell_amount=int(record["sellAmount"]),
        buy_amount=int(record["buyAmount"]),
        valid_to=record["validTo"],
        app_data=bytes.fromhex(record["appData"][2:]),
    )
    record["receiver"] = None
    order = read_api_order(record, hash_order(with_zero) + "00" * 24)
    assert order is not None and order.receiver == NO_ADDRESS


def test_bad_trade_with_an_api_order_fails():
    trade, tx, record = load_api_example()
    check = check_one(trade._replace(buy_amount=1), tx, lambda order_uid: record)
    assert (check.status, check.problems) == ("failed", WORSE_THAN_LIMIT)
    assert check.improvement_bps is None


@pytest.mark.parametrize("field", ["sell_token", "buy_token"])
def test_wrong_token_with_an_api_order_fails(field):
    trade, tx, record = load_api_example()
    altered = trade._replace(**{field: SETTLEMENT_CONTRACT})
    check = check_one(altered, tx, lambda order_uid: record)
    assert (check.status, check.problems) == ("failed", WRONG_TOKENS)


@pytest.mark.parametrize("alter, problem", WRONG_UID_ENDS, ids=["owner", "expiry"])
def test_wrong_owner_or_expiry_with_an_api_order_fails(alter, problem):
    trade, tx, record = load_api_example()
    altered = trade._replace(order_uid=alter(trade.order_uid))
    check = check_one(altered, tx, lambda order_uid: record)
    assert (check.status, check.problems) == ("failed", problem)


@pytest.mark.parametrize(
    "order_changes, trade_changes, expected",
    [
        # Sell exactly 1000. Getting more B than the limit is fine.
        ({}, {}, []),
        ({}, {"buy_amount": 2500}, []),
        ({}, {"sell_amount": 999}, [WRONG_FILL]),
        # Buy exactly 2000. Paying less A than the limit is fine.
        ({"is_buy": True}, {"sell_amount": 900}, []),
        ({"is_buy": True}, {"buy_amount": 2001}, [WRONG_FILL]),
        # Partially fillable: any size up to the total.
        ({"partially_fillable": True}, {"sell_amount": 500, "buy_amount": 1000}, []),
        ({"partially_fillable": True}, {"sell_amount": 1001, "buy_amount": 2002}, [WRONG_FILL]),
        # The fee must be the signed one.
        ({"fee_amount": 10}, {"sell_amount": 1010, "fee_amount": 10}, []),
        ({"fee_amount": 10}, {"sell_amount": 1009, "fee_amount": 9}, [WRONG_FILL]),
    ],
)
def test_fill_without_clearing_prices(order_changes, trade_changes, expected):
    order = make_order(executed_amount=None, sell_price=None, buy_price=None, **order_changes)
    assert find_problems(make_trade(**trade_changes), order) == expected


def fake_api(monkeypatch, status_codes):
    """Make the API answer with these status codes in turn. Returns the list of waits."""
    answers = iter(status_codes)

    def get(url, timeout):
        response = requests.Response()
        response.status_code = next(answers)
        response._content = b'{"kind": "sell"}'
        return response

    waits = []
    monkeypatch.setattr(check_trades.API_SESSION, "get", get)
    monkeypatch.setattr(check_trades.time, "sleep", waits.append)
    return waits


def test_api_is_asked_again_after_too_many_requests(monkeypatch):
    waits = fake_api(monkeypatch, [429, 429, 200])
    assert fetch_api_order("0x") == {"kind": "sell"}
    assert waits == [1, 2]


def test_api_without_the_order_returns_none(monkeypatch):
    fake_api(monkeypatch, [404])
    assert fetch_api_order("0x") is None


@pytest.mark.parametrize("status_codes", [[500], [429] * API_MAX_ATTEMPTS])
def test_api_failure_stops_the_check(monkeypatch, status_codes):
    # It must not be saved as unreadable: the order may exist.
    waits = fake_api(monkeypatch, status_codes)
    with pytest.raises(requests.HTTPError):
        fetch_api_order("0x")
    assert len(waits) == len(status_codes) - 1  # no pointless wait after the last try
