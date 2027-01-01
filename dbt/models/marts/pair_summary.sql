-- One row per token pair: how far above the signed limit its trades were filled.
select
    sell_token,
    buy_token,
    count(*) as trades,
    count(distinct owner) as owners,
    percentile_disc(0.5) within group (order by improvement_bps) as median_improvement_bps,
    percentile_disc(0.9) within group (order by improvement_bps) as p90_improvement_bps
from {{ ref('fct_trades') }}
where status in ('ok', 'limit_ok')
group by sell_token, buy_token
