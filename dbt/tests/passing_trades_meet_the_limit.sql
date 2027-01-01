-- A trade that passed can't be worse than its signed limit.
select trade_id, status, improvement_bps
from {{ ref('fct_trades') }}
where status in ('ok', 'limit_ok') and improvement_bps < 0
