-- The contract totals must add up to the number of checked trades.
select summary.trades as in_summary, facts.trades as in_facts
from (select coalesce(sum(trades), 0) as trades from {{ ref('contract_summary') }}) as summary
cross join (select count(*) as trades from {{ ref('fct_trades') }} where status <> 'unchecked') as facts
where summary.trades <> facts.trades
