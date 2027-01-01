-- One row per Trade event. A trade is identified by its block and log index.
select
    block_number || '-' || log_index as trade_id,
    block_number,
    log_index,
    tx_hash,
    order_uid,
    -- An order UID is 32 bytes of hash, 20 bytes of owner, then 4 bytes of expiry.
    '0x' || substr(order_uid, 67, 40) as owner,
    lower(sell_token) as sell_token,
    lower(buy_token) as buy_token,
    sell_amount,
    buy_amount,
    fee_amount
from {{ source('checker', 'trades') }}
