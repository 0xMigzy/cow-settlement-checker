"""Print CoW Protocol Trade events from the last 50 Ethereum mainnet blocks."""

import os
import sys
import time
from typing import NamedTuple

from dotenv import load_dotenv
from eth_abi import decode
from web3 import Web3
from web3.exceptions import Web3RPCError

SETTLEMENT_CONTRACT = "0x9008D19f58AAbD9eD0D60971565AA8510560ab41"
BLOCK_COUNT = 50

# Types only: no parameter names, no spaces, no "indexed".
TRADE_SIGNATURE = "Trade(address,address,address,uint256,uint256,uint256,bytes)"
TRADE_EVENT_ID = Web3.to_hex(Web3.keccak(text=TRADE_SIGNATURE))

# The values stored in a log's data, in order. owner is indexed, so it is in topics instead.
# sellToken, buyToken, sellAmount, buyAmount, feeAmount, orderUid
TRADE_DATA_TYPES = ["address", "address", "uint256", "uint256", "uint256", "bytes"]

# The public RPC uses several servers. One can be slightly behind the server that
# told us the latest block, and refuses the range until it catches up.
SERVER_BEHIND_ERROR = "block range extends beyond current head block"
MAX_ATTEMPTS = 5


class Trade(NamedTuple):
    """One Trade event. Same names and order as the columns in schema.sql."""

    block_number: int
    log_index: int
    tx_hash: str
    order_uid: str
    sell_token: str
    buy_token: str
    sell_amount: int
    buy_amount: int
    fee_amount: int
    owner: str


def connect():
    """Connect to the Ethereum node named by RPC_URL in .env."""
    load_dotenv()
    rpc_url = os.environ.get("RPC_URL")
    if not rpc_url:
        sys.exit("RPC_URL is missing. Add it to .env")
    return Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 20}))


def get_logs(w3, first_block, last_block):
    """Return the raw Trade logs, retrying only if the server is behind."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return w3.eth.get_logs(
                {
                    "address": SETTLEMENT_CONTRACT,
                    "topics": [TRADE_EVENT_ID],
                    "fromBlock": first_block,
                    "toBlock": last_block,
                }
            )
        except Web3RPCError as error:
            if SERVER_BEHIND_ERROR not in str(error) or attempt == MAX_ATTEMPTS:
                raise
            time.sleep(1)


def decode_trade(log):
    """Turn one raw log into a Trade."""
    sell_token, buy_token, sell_amount, buy_amount, fee_amount, order_uid = decode(
        TRADE_DATA_TYPES, log["data"]
    )
    return Trade(
        block_number=log["blockNumber"],
        log_index=log["logIndex"],
        tx_hash=Web3.to_hex(log["transactionHash"]),
        order_uid=Web3.to_hex(order_uid),
        sell_token=Web3.to_checksum_address(sell_token),
        buy_token=Web3.to_checksum_address(buy_token),
        sell_amount=sell_amount,
        buy_amount=buy_amount,
        fee_amount=fee_amount,
        # topics[0] is the event ID, topics[1] the owner: an address is the last 20 of 32 bytes.
        owner=Web3.to_checksum_address(log["topics"][1][-20:]),
    )


def get_trades(w3, first_block, last_block):
    """Return every Trade from first_block to last_block, both included."""
    return [decode_trade(log) for log in get_logs(w3, first_block, last_block)]


def main():
    w3 = connect()

    # Both ends of the range are included, so 50 blocks means latest - 49 to latest.
    latest_block = w3.eth.block_number
    first_block = latest_block - BLOCK_COUNT + 1
    trades = get_trades(w3, first_block, latest_block)

    for trade in trades:
        print("block:      ", trade.block_number)
        print("tx hash:    ", trade.tx_hash)
        print("log index:  ", trade.log_index)
        print("order UID:  ", trade.order_uid)
        print("sell token: ", trade.sell_token)
        print("buy token:  ", trade.buy_token)
        print("sell amount:", trade.sell_amount)
        print("buy amount: ", trade.buy_amount)
        print("fee:        ", trade.fee_amount)
        print()

    print(f"Found {len(trades)} trades in blocks {first_block} to {latest_block}")


if __name__ == "__main__":
    main()
