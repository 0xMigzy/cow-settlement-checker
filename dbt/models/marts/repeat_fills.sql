-- Orders filled more than once, one row per fill, with the gap since the previous fill.
with fills as (
    select
        order_uid,
        trade_id,
        block_number,
        log_index,
        sell_amount,
        row_number() over fill_order as fill_number,
        count(*) over (partition by order_uid) as total_fills,
        block_number - lag(block_number) over fill_order as blocks_since_last_fill,
        sum(sell_amount) over fill_order as sold_so_far
    from {{ ref('fct_trades') }}
    window fill_order as (partition by order_uid order by block_number, log_index)
)

select * from fills where total_fills > 1
