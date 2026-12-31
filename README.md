# CoW settlement checker

Saves CoW Protocol trades from Ethereum mainnet to a Postgres database, then checks each
one against the order its owner signed: did they get at least the price they agreed to?

It only reads from Ethereum. It never sends transactions and needs no wallet or keys.

All commands are for PowerShell on Windows, run from this folder.

## Daily use

1. Start Ubuntu, which runs Postgres. Use a second PowerShell window and leave it open.
   It prints nothing. Press Ctrl+C there when you have finished.

   ```powershell
   wsl -d Ubuntu -- sleep infinity
   ```

2. Wait a few seconds, then save the new trades. This continues from the last saved block.

   ```powershell
   .venv\Scripts\python save_trades.py
   ```

3. Check them. Only trades without a result are checked.

   ```powershell
   .venv\Scripts\python check_trades.py
   ```

Run this at least once a day. The default RPC only keeps recent history (see
[When something goes wrong](#when-something-goes-wrong)).

## Run it automatically

`run_daily.ps1` does all the steps above. This makes Windows run it at 00:00, 06:00, 12:00
and 18:00 while you are logged in. If the PC was off or asleep, it runs soon after.

```powershell
powershell -ExecutionPolicy RemoteSigned -File install_task.ps1
```

Each run is written to `daily.log`. **If something needs attention, the log opens in
Notepad.** Look for lines with `PROBLEM`. While any trade is `failed`, it opens on every run.

| To do this | Run this |
|---|---|
| Run it now | `Start-ScheduledTask "CoW settlement checker"` |
| See the last and next run | `Get-ScheduledTaskInfo "CoW settlement checker"` |
| Read the end of the log | `Get-Content daily.log -Tail 20` |
| Pause it | `Disable-ScheduledTask "CoW settlement checker"` |
| Turn it back on | `Enable-ScheduledTask "CoW settlement checker"` |
| Remove it | `Unregister-ScheduledTask "CoW settlement checker"` |

If you move this folder, run `install_task.ps1` again.

## What the results mean

| Status | Meaning |
|---|---|
| `ok` | Every check passed: signed order, tokens, limit price and clearing prices. |
| `limit_ok` | Passed, but the clearing prices could not be checked. The order was not in the transaction, so it came from CoW's API and was proven genuine by its hash. |
| `failed` | At least one check failed. The reason is printed on every run. |
| `unreadable` | The signed order was not found, so nothing was checked. This is not a pass. |

The settlement contract enforces the limit price itself, so a `failed` trade is more likely
to be a bug in this code than a bad trade. Run the tests first, then look up the
transaction hash on [Etherscan](https://etherscan.io).

The median price improvement compares each trade with its owner's own limit, not with the
market price.

## Setup

You need Python 3.14, and Ubuntu in WSL with Postgres installed.

1. Install the Python packages.

   ```powershell
   py -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt
   ```

2. Start Ubuntu as in [Daily use](#daily-use), then open Postgres as its admin.

   ```powershell
   wsl -d Ubuntu -u postgres --cd / -- psql
   ```

   Enter these one at a time. `\password` asks for a new password without showing it. Use
   only letters and digits, because symbols can break the connection string.

   ```text
   CREATE ROLE cow LOGIN;
   \password cow
   CREATE DATABASE cow_checker OWNER cow;
   \q
   ```

3. Create the tables. Do this once: a second run stops with "already exists".

   ```powershell
   Get-Content schema.sql | wsl -d Ubuntu -u postgres --cd / -- psql -d cow_checker -v ON_ERROR_STOP=1 -c "SET ROLE cow" -f -
   ```

4. Create a file called `.env` with these two lines and your own password. Git ignores this
   file. Never commit it.

   ```text
   RPC_URL=https://ethereum-rpc.publicnode.com
   DATABASE_URL=postgresql://cow:YOUR_PASSWORD@localhost:5432/cow_checker
   ```

5. Run the tests. They need no internet or database.

   ```powershell
   .venv\Scripts\python -m pytest
   ```

The first run of `save_trades.py` saves the last 50 finalized blocks. Later runs continue
from there.

## Files

| File | Purpose |
|---|---|
| `fetch_trades.py` | Reads Trade events from Ethereum. Run directly, it prints the last 50 blocks and saves nothing. |
| `save_trades.py` | Saves new trades from finalized blocks to Postgres. |
| `check_trades.py` | Checks saved trades and stores the results. |
| `run_daily.ps1` | Starts Ubuntu, then runs both scripts above and writes `daily.log`. |
| `install_task.ps1` | Makes Windows run `run_daily.ps1` every 6 hours. |
| `schema.sql` | Defines the `trades` and `trade_checks` tables. |
| `test_check_trades.py` | Tests for the checks. |
| `test_transactions.json` | Real transactions used by the tests. |
| `requirements.txt` | Python packages and their versions. |

Amounts are stored as whole numbers in each token's smallest unit. For example, 1 USDC is
stored as 1000000.

## When something goes wrong

| Message | What to do |
|---|---|
| `Could not connect to Postgres. Is Ubuntu running?` | Do step 1 of Daily use. `wsl -l -v` should show Ubuntu as `Running`. |
| `Archive requests require a personal token` | You are too far behind for the default RPC. In `.env`, set `RPC_URL=https://rpc.mevblocker.io`, run `save_trades.py`, then change it back. |
| Changing `RPC_URL` in `.env` has no effect | A variable set in PowerShell wins over `.env`. Run `Remove-Item Env:RPC_URL`, then try again. |
| A long error ending in `Read timed out` | The RPC was too slow. Run the same script again. It continues where it stopped. |
| `Nothing new` | Normal. New finalized blocks arrive in batches, a few minutes apart. |
| `The RPC or CoW's API didn't answer properly` | Run `check_trades.py` again. It continues where it stopped. |

## Known limits

- Trades from before the first run are not saved.
- The default RPC refused blocks older than about 30 hours.
- `limit_ok` trades have no clearing price check.
- Only the checks have automatic tests, not the fetching or saving.
