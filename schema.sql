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
    PRIMARY KEY (block_number, log_index)
);
