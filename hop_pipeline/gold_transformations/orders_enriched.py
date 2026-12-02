"""
R15 bundle pipeline: gold.orders_enriched, published into the TARGET catalog.

Same 27 contract columns and same logic as the R4 build in 04_gold, reading
the shared curated hop.silver layer (silver lives only in the hop catalog) and
writing gold into the bundle target's catalog (hop_dev / hop_prod).

Policy-free by contract: no is_late / fault / compensation columns.
"""
from pyspark import pipelines as dp


@dp.materialized_view(
    name="orders_enriched",
    comment="One row per clean order with customer/zone/restaurant enrichment; identical output to hop.gold.orders_enriched.",
)
def orders_enriched():
    return spark.sql(
        """
        WITH placed_platform AS (
          SELECT order_id, MIN(STRUCT(TO_TIMESTAMP(event_ts) AS t, platform)).platform AS platform
          FROM hop.silver.order_events_dedup
          WHERE event_type = 'placed'
          GROUP BY order_id
        )
        SELECT
          o.order_id,
          o.status,
          o.delivery_class,
          o.promised_minutes,
          o.order_value,
          o.customer_id,
          c.city    AS customer_city,
          c.tier    AS customer_tier,
          o.zone_id AS delivery_zone_id,
          z.city    AS zone_city,
          z.zone_type,
          o.restaurant_id,
          r.name    AS restaurant_name,
          r.zone_id AS restaurant_zone_id_at_order,
          r.rating  AS restaurant_rating_at_order,
          o.rider_id,
          p.platform,
          o.placed_ts,
          o.accepted_ts,
          o.picked_up_ts,
          o.delivered_ts,
          o.cancelled_ts,
          o.cancelled_by,
          CAST(o.placed_ts AS DATE) AS placed_date,
          CAST(ROUND((UNIX_TIMESTAMP(o.accepted_ts)  - UNIX_TIMESTAMP(o.placed_ts))   / 60.0, 1) AS DOUBLE) AS placed_to_accepted_minutes,
          CAST(ROUND((UNIX_TIMESTAMP(o.picked_up_ts) - UNIX_TIMESTAMP(o.accepted_ts)) / 60.0, 1) AS DOUBLE) AS prep_minutes,
          CAST(ROUND((UNIX_TIMESTAMP(o.delivered_ts) - UNIX_TIMESTAMP(o.accepted_ts)) / 60.0 - o.promised_minutes, 1) AS DOUBLE) AS actual_minutes_past_promise
        FROM hop.silver.orders o
        LEFT JOIN hop.silver.customers c
          ON o.customer_id = c.customer_id
        LEFT JOIN hop.silver.zones z
          ON o.zone_id = z.zone_id
        LEFT JOIN hop.silver.dim_restaurant_scd2 r
          ON o.restaurant_id = r.restaurant_id
         AND r.__START_AT <= o.placed_ts
         AND (r.__END_AT   >  o.placed_ts OR r.__END_AT IS NULL)
        LEFT JOIN placed_platform p
          ON o.order_id = p.order_id
        """
    )
