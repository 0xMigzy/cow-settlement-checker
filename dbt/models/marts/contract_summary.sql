-- One row per contract that transactions were sent to.
-- Shows where the weaker limit_ok results come from.
with by_contract as (
    select
        called_contract,
        count(*) as trades,
        count(distinct tx_hash) as transactions,
        count(*) filter (where status = 'limit_ok') as limit_ok_trades,
        count(*) filter (where status = 'failed') as failed_trades,
        percentile_disc(0.5) within group (order by improvement_bps) as median_improvement_bps,
        percentile_disc(0.9) within group (order by improvement_bps) as p90_improvement_bps
    from {{ ref('fct_trades') }}
    where status <> 'unchecked'
    group by called_contract
)

select
    *,
    round(100.0 * limit_ok_trades / trades, 1) as limit_ok_pct,
    round(100.0 * trades / sum(trades) over (), 1) as share_of_trades_pct,
    rank() over (order by trades desc) as trades_rank
from by_contract
