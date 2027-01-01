# CoW settlement checker

When you trade on CoW Protocol, you sign the worst price you'll accept. My tool checks that real trades stuck to that. I ran it on 10,000+ trades. 600+ couldn't be fully checked at first, so I worked out why and fixed it.

Built with Python, PostgreSQL and dbt.

![Bar chart of trades fully checked. Before the fix: 94% of the 10,475 trades. After the fix: 100% of the same trades.](docs/before-after.svg)

## Results

| Result | Before | Now | Meaning |
|---|---:|---:|---|
| `ok` | 9,846 | 10,475 | Passed every check |
| `limit_ok` | 629 | 0 | Passed, but the exact amounts could not be recalculated |
| `failed` | 0 | 0 | Broke at least one check |
| `unreadable` | 0 | 0 | Signed order not found, so not checked |
| **Total** | **10,475** | **10,475** | |

- **Trades from:** 30 December 2026, 18:40 UTC to 31 December 2026, 14:33 UTC (blocks 26744961 to 26750885)
- **Last run:** 1 January 2027, 04:18 UTC
- **Before and Now** are the same trades. "Before" is the first version of this tool. The next section explains what changed.

## What `limit_ok` means

A full check needs two things: the order the owner signed, and the prices the settlement used. Both are normally in the transaction's input data.

If the tool can't find them there, it gets the order from CoW's API instead. It does not trust the API: the order's hash must match the order ID recorded on Ethereum.

The API order does not include the settlement prices. So the tool can confirm the tokens, the signed limit price and the size of the trade, but it cannot recalculate the exact amounts. That result is `limit_ok`.

**Before: 629 trades were `limit_ok`**

The first version looked for the 4-byte ID of the `settle()` function in the input data. These 629 trades went through three other contracts, and that ID is not in their input.

**What we assumed**

The input still holds `settle()`'s four arguments, only without the function ID. Arguments sent on their own begin with the number 128, so the tool could search for that number instead.

**What we found**

That theory explained one contract only.

| Contract called | Trades | Where the arguments are |
|---|---:|---|
| `0xE41698520E4817B55C1841859a36847d50F0c82F` | 200 | Inside the input, beginning with the number 128. This is the first theory. |
| `0x4F00ac7E6eb4492594504cBb5f397449c85A9eFE` | 379 | At byte 4, straight after the contract's own function ID |
| `0xA9D635EF85bc37EB9Ff9d6165481eA230ed32392` | 50 | At byte 4, in the same way |

The other two contracts call a function of their own. Its first four arguments are `settle()`'s four, and more arguments follow. Those extra arguments move the data further along, so the first number is 192, 224 or 544 and not 128.

The tool now looks in both places. All 629 trades pass the full check: the order's hash matches the order ID, and the recalculated amounts equal the amounts in the `Trade` event.

A wrong guess about where the arguments are can't give a false `ok`. Whatever the tool reads must hash to the order ID, which is on Ethereum.

**What we still don't know**

- Why these contracts send the data without the `settle()` function ID.
- What the extra arguments of the other two contracts mean. The tool ignores them.
- Whether each contract passes exactly these arguments on to `settle()`. The tool reads a transaction's input, not the calls made while it runs. The matching hash and amounts are strong evidence, but not proof. Earlier, for 74 of these trades, outside tracing services showed a normal `settle()` call inside the transaction. That was a one-off test and is not part of this code.
- Whether other contracts arrange the data in a way the tool has not seen. Their trades would be `limit_ok`.

## How it works

![Flow diagram in five steps. Real CoW trades on Ethereum are saved in PostgreSQL. The tool finds each trade's signed order, whose hash must match the order ID. It checks the trade's tokens, price and amounts against that order. dbt then tests the results and builds summary tables. The step that finds the signed order is highlighted as the one that was fixed.](docs/how-it-works.svg)

- `fetch_trades.py` reads `Trade` events from the settlement contract.
- `save_trades.py` stores them in PostgreSQL, continuing from the last saved block.
- `check_trades.py` finds each signed order, compares the trade with it and saves the result.

For each trade, the checks ask:

1. **Is this the real order?** Its hash, owner and expiry must match the order ID.
2. **Are the tokens right?**
3. **Was the price at least as good as the signed limit?**
4. **Are the amounts right?** They are recalculated from the settlement prices. For `limit_ok` trades, only the trade size and fee are checked.

Amounts are kept as exact whole numbers, in each token's smallest unit. Only finalized blocks are saved.

## One real trade

The owner signed an order to sell 3,000 USDC for at least 1.810995 WETH. On 31 December 2026 it was filled for 1.822888 WETH, about 0.65% more than the minimum. Result: `ok`.

- [See the transaction on Etherscan](https://etherscan.io/tx/0xa0cf859f8c0e48e27d734a34f83dced012a30112f8f33461ca99b2dad50eb04d#eventlog) (the `Trade` event is log 424)
- [See the order on CoW Explorer](https://explorer.cow.fi/orders/0x79cbafbdceb21744cee3737082eb7a89d3b44324a41835be0c196d4aca41fde1715f280d07b7d98b00f7eef9e4ca62e9c5dff9996b35ec52)

## Run the tests

You need Python 3.14. The tests use saved real transactions and small made-up ones, so they need no internet or database.

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m pytest
```

They cover the checks, including trades altered on purpose. Fetching and saving have no automatic tests.

## Run the checker

These steps are for Windows PowerShell, with PostgreSQL installed in Ubuntu on WSL. Install the Python packages as above first. No wallet or private key is needed.

1. **Start Ubuntu** in a second window and leave it open.

   ```powershell
   wsl -d Ubuntu -- sleep infinity
   ```

2. **Create the database** (first time only). Open PostgreSQL:

   ```powershell
   wsl -d Ubuntu -u postgres --cd / -- psql
   ```

   Enter these one at a time. Use only letters and digits in the password.

   ```text
   CREATE ROLE cow LOGIN;
   \password cow
   CREATE DATABASE cow_checker OWNER cow;
   \q
   ```

   Then create the tables:

   ```powershell
   Get-Content schema.sql | wsl -d Ubuntu -u postgres --cd / -- psql -d cow_checker -v ON_ERROR_STOP=1 -c "SET ROLE cow" -f -
   ```

3. **Add your settings** (first time only). Copy the example file, then fill in both values in `.env`. Git ignores that file.

   ```powershell
   Copy-Item .env.example .env
   notepad .env
   ```

4. **Save and check trades.**

   ```powershell
   .venv\Scripts\python save_trades.py
   .venv\Scripts\python check_trades.py
   ```

The first run saves the last 50 finalized blocks. Later runs continue from there.

<details>
<summary>Run it every 6 hours, and fix common problems</summary>

This makes Windows run everything every 6 hours while you are logged in. It writes to `daily.log`, and opens that log if a step fails, or if any trade is `failed` or `unreadable`. Unreadable trades are tried again on every run.

```powershell
powershell -ExecutionPolicy RemoteSigned -File install_task.ps1
```

To remove it: `Unregister-ScheduledTask "CoW settlement checker"`

| Message | What to do |
|---|---|
| `Could not connect to Postgres` | Start Ubuntu (step 1). |
| `Postgres did not answer` | Ubuntu may be frozen, often because the PC is low on memory. Run `wsl --shutdown`. If that hangs, restart the PC. |
| `Archive requests require a personal token` | You are too far behind for the default RPC. Set `RPC_URL=https://rpc.mevblocker.io` in `.env`, run `save_trades.py`, then change it back. |
| Changing `RPC_URL` has no effect | Run `Remove-Item Env:RPC_URL`, then try again. |
| `Read timed out` | Run the same script again. It continues where it stopped. |
| `Nothing new` | Normal. New finalized blocks arrive every few minutes. |

</details>

## dbt models

The `dbt/` folder holds a small [dbt](https://www.getdbt.com/) project. It reads the two tables and builds summary tables in a separate `analytics` schema. It does not change `trades` or `trade_checks`.

- `fct_trades`: each trade with its check result.
- `contract_summary`: the trades and results for each contract called.
- `pair_summary`: how far above the signed limit each token pair was filled.
- `repeat_fills`: every fill of an order that was filled more than once.

dbt gets its own virtual environment, so its packages can't clash with the checker's. Start Ubuntu first, and use the password of the `cow` login.

```powershell
py -m venv .venv-dbt
.venv-dbt\Scripts\python -m pip install dbt-core==1.12.8 dbt-postgres==1.11.0
$env:COW_DB_PASSWORD = "your password"
cd dbt
..\.venv-dbt\Scripts\dbt build --profiles-dir .
```

This builds 6 models and runs 16 tests. One test, `every_trade_is_checked`, only warns, because new trades can be saved before they are checked. There is more in `dbt/README.md`.

## Limits

- **Zero failures is expected.** The settlement contract already enforces limit prices. This is an independent check that the result holds, not a search for a known fault.
- **It is a small sample:** about 20 hours of trades.
- **`limit_ok` can come back.** No saved trade is `limit_ok` now, down from 629. But a contract that arranges its data in a new way would be `limit_ok` again. That is a weaker check: if the owner received slightly less than they should have, but still more than their minimum, it would not be noticed.
- **It reads each transaction's input, not the calls made inside it.** 3,185 of the 10,475 trades went through another contract first. The tool takes the `settle()` arguments it finds in the input to be the ones the settlement contract received.
- **It relies on the contract for some rules.** It does not check signatures, whether an order had expired, who received the tokens, or whether an order was overfilled across several transactions.
- **It does not judge the market price.** It compares each trade only with the owner's own limit.
- **It trusts a public Ethereum node** to report trades correctly.

## Credits

An AI coding assistant helped write the code and tests.

This project is not affiliated with CoW DAO.
