# dbt models for cow-settlement-checker

Put this folder in the repo as `dbt/`. It reads the `trades` and `trade_checks`
tables and writes to a separate `analytics` schema, so your own tables are not changed.

## Set up (Windows PowerShell, from the repo folder)

dbt gets its own virtual environment so its packages can't clash with the checker's.

    py -m venv .venv-dbt
    .venv-dbt\Scripts\python -m pip install dbt-core==1.12.8 dbt-postgres==1.11.0

Add `.venv-dbt/` to the repo's `.gitignore`.

## Run

Start Ubuntu first, as for the checker. Use the password you chose for the `cow` login.

    $env:COW_DB_PASSWORD = "your password"
    cd dbt
    ..\.venv-dbt\Scripts\dbt build --profiles-dir .

`dbt build` creates the models and runs the tests in one go.

## Models

| Model | One row per | Answers |
|---|---|---|
| `stg_trades`, `stg_trade_checks` | trade | Cleaned-up copies of your two tables |
| `fct_trades` | trade | Each trade with its check result |
| `contract_summary` | contract called | Which contracts the `limit_ok` results come from |
| `pair_summary` | token pair | How far above the signed limit each pair was filled |
| `repeat_fills` | fill of an order filled more than once | How partial orders fill over time |

`every_trade_is_checked` only warns, because new trades can be saved before they are checked.
