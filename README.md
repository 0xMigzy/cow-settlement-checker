# CoW settlement checker

This Python tool saves real CoW Protocol trades from Ethereum into PostgreSQL and checks each one against the order its owner signed.

## Results

| Result | Trades | Share | Meaning |
|---|---:|---:|---|
| `ok` | 9,846 | 94.0% | Passed every check |
| `limit_ok` | 629 | 6.0% | Passed, but the exact amounts could not be recalculated |
| `failed` | 0 | 0% | Broke at least one check |
| `unreadable` | 0 | 0% | Signed order not found, so not checked |
| **Total** | **10,475** | | |

- **Trades from:** 30 December 2026, 18:40 UTC to 31 December 2026, 14:33 UTC (blocks 26744961 to 26750885)
- **Last run:** 31 December 2026, 14:50 UTC

## What `limit_ok` means

A full check needs two things: the order the owner signed, and the prices the settlement used. Both are normally in the transaction's input data.

For these 629 trades, the normal `settle()` call is not in that data. The tool gets the order from CoW's API instead. It does not trust the API: the order's hash must match the order ID recorded on Ethereum.

The API order does not include the settlement prices. So the tool can confirm the tokens, the signed limit price and the size of the trade, but it cannot recalculate the exact amounts.

**What we know**

- All 629 went through one of three other contracts, and none has the normal call in its input data.
- For 74 of them, we used outside tracing services to see the calls made while the transaction ran. Each one made a normal `settle()` call, and each trade passed the full check. This was a one-off test and is not part of this code.

**What we don't know**

- We have not looked inside the other 555.
- We don't know why these contracts send their data this way.

## How it works

```text
Ethereum
   |   fetch_trades.py   reads Trade events from the settlement contract
   v
PostgreSQL
   |   save_trades.py    stores them, continuing from the last saved block
   v
Checks
       check_trades.py   finds each signed order, compares it, saves the result
```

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

## Limits

- **Zero failures is expected.** The settlement contract already enforces limit prices. This is an independent check that the result holds, not a search for a known fault.
- **It is a small sample:** about 20 hours of trades.
- **`limit_ok` is a weaker check.** If the owner received slightly less than they should have, but still more than their minimum, it would not be noticed.
- **It relies on the contract for some rules.** It does not check signatures, expiry times, who received the tokens, or whether an order was overfilled across several transactions.
- **It does not judge the market price.** It compares each trade only with the owner's own limit.
- **It trusts a public Ethereum node** to report trades correctly.

## Credits

An AI coding assistant helped write the code and tests.

This project is not affiliated with CoW DAO.
