-- Fails if any trade broke a check.
select trade_id, tx_hash, problems
from {{ ref('fct_trades') }}
where status = 'failed'
