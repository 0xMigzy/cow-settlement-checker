-- One row per CoW Protocol Trade event.
CREATE TABLE trades (
    block_number BIGINT        NOT NULL,
    log_index    INTEGER       NOT NULL,  -- position of the event within its block
    tx_hash      TEXT          NOT NULL,
    order_uid    TEXT          NOT NULL,
    sell_token   TEXT          NOT NULL,
    buy_token    TEXT          NOT NULL,
    -- Raw token units. 78 digits, 0 decimals: exactly fits the largest uint256.
    sell_amount  NUMERIC(78,0) NOT NULL,
    buy_amount   NUMERIC(78,0) NOT NULL,
    fee_amount   NUMERIC(78,0) NOT NULL,
    owner        TEXT          NOT NULL,  -- who signed the order, from the Trade event
    PRIMARY KEY (block_number, log_index)
);

-- One row per checked trade: the result of check_trades.py.
CREATE TABLE trade_checks (
    block_number    BIGINT  NOT NULL,
    log_index       INTEGER NOT NULL,
    status          TEXT    NOT NULL CHECK (status IN ('ok', 'limit_ok', 'failed', 'unreadable')),
    problems        TEXT    NOT NULL,  -- what went wrong; empty unless failed
    improvement_bps NUMERIC,           -- 100 = 1% better than the limit; NULL if not known
    called_contract TEXT    NOT NULL,  -- the contract the transaction was sent to
    PRIMARY KEY (block_number, log_index),
    FOREIGN KEY (block_number, log_index) REFERENCES trades
);
