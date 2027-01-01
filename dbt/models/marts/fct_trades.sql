-- One row per trade with its check result. A trade with no check yet is 'unchecked'.
select
    trades.*,
    coalesce(checks.status, 'unchecked') as status,
    checks.problems,
    checks.improvement_bps,
    checks.called_contract,
    checks.called_contract = '0x9008d19f58aabd9ed0d60971565aa8510560ab41' as called_settlement_directly
from {{ ref('stg_trades') }} as trades
left join {{ ref('stg_trade_checks') }} as checks using (trade_id)
