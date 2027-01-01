-- One row per checked trade.
select
    block_number || '-' || log_index as trade_id,
    status,
    nullif(problems, '') as problems,
    improvement_bps,
    lower(called_contract) as called_contract
from {{ source('checker', 'trade_checks') }}
