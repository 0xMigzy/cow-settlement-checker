"""Print CoW Protocol Trade events from the last 50 Ethereum mainnet blocks."""

import os
import sys

from dotenv import load_dotenv
from eth_abi import decode
from web3 import Web3

SETTLEMENT_CONTRACT = "0x9008D19f58AAbD9eD0D60971565AA8510560ab41"
BLOCK_COUNT = 50

# Types only: no parameter names, no spaces, no "indexed".
TRADE_SIGNATURE = "Trade(address,address,address,uint256,uint256,uint256,bytes)"

# The values stored in a log's data, in order. owner is indexed, so it is in topics instead.
# sellToken, buyToken, sellAmount, buyAmount, feeAmount, orderUid
TRADE_DATA_TYPES = ["address", "address", "uint256", "uint256", "uint256", "bytes"]

load_dotenv()
rpc_url = os.environ.get("RPC_URL")
if not rpc_url:
    sys.exit("RPC_URL is missing. Add it to .env")

w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 20}))

trade_event_id = Web3.to_hex(Web3.keccak(text=TRADE_SIGNATURE))

# Both ends of the range are included, so 50 blocks means latest - 49 to latest.
latest_block = w3.eth.block_number
first_block = latest_block - BLOCK_COUNT + 1

logs = w3.eth.get_logs(
    {
        "address": SETTLEMENT_CONTRACT,
        "topics": [trade_event_id],
        "fromBlock": first_block,
        "toBlock": latest_block,
    }
)

for log in logs:
    sell_token, buy_token, sell_amount, buy_amount, fee, order_uid = decode(
        TRADE_DATA_TYPES, log["data"]
    )
    print("block:      ", log["blockNumber"])
    print("tx hash:    ", Web3.to_hex(log["transactionHash"]))
    print("log index:  ", log["logIndex"])
    print("order UID:  ", Web3.to_hex(order_uid))
    print("sell token: ", Web3.to_checksum_address(sell_token))
    print("buy token:  ", Web3.to_checksum_address(buy_token))
    print("sell amount:", sell_amount)
    print("buy amount: ", buy_amount)
    print("fee:        ", fee)
    print()

print(f"Found {len(logs)} trades in blocks {first_block} to {latest_block}")
