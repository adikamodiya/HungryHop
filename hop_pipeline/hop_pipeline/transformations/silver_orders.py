"""
R2 silver step 2: rebuild ONE row per order from order events, and quarantine
broken orders.

- `orders`: one row per order_id that passes every rule; quarantined orders can
  never appear here.
- `orders_quarantine`: every order that breaks at least one rule, with
  failed_rules ARRAY<STRING> listing ALL rules it breaks.

Rules (HungryHop Q-rules):
  Q-A: unknown reference - customer / restaurant / zone / rider not present in
       the hop.silver cleaned reference tables (built by 03_clean_reference)
  Q-B: wrong terminal state - no delivered AND no cancelled event, or both
  Q-C: clock runs backwards - accepted < placed, picked_up < accepted,
       delivered < picked_up (checked only when both timestamps exist)
  Q-D: bad values - order_value <= 0, delivery_class not in (instant, standard),
       instant must promise 10 minutes, standard must promise 30/35/40/45

Rebuild semantics: one row per order_id; each stage timestamp is the EARLIEST
event_ts of that event type; order attributes (customer, restaurant, zone,
delivery_class, promised_minutes, order_value) come from the earliest placed
event; rider from the earliest picked_up/delivered event; cancelled_by from
the earliest cancelled event.
"""
from pyspark import pipelines as dp
from pyspark.sql import functions as F


@dp.temporary_view()
def order_rebuild():
    e = spark.read.table("order_events_dedup")
    ts = F.to_timestamp(F.col("event_ts"))

    # Earliest event of each type (min over a struct ordered by ts first).
    placed = F.min(
        F.when(
            F.col("event_type") == "placed",
            F.struct(
                ts.alias("t"),
                F.col("customer_id").alias("customer_id"),
                F.col("restaurant_id").alias("restaurant_id"),
                F.col("zone_id").alias("zone_id"),
                F.col("delivery_class").alias("delivery_class"),
                F.col("promised_minutes").alias("promised_minutes"),
                F.col("order_value").alias("order_value"),
            ),
        )
    )
    carried = F.min(
        F.when(
            F.col("event_type").isin("picked_up", "delivered"),
            F.struct(ts.alias("t"), F.col("rider_id").alias("rider_id")),
        )
    )
    cancelled = F.min(
        F.when(
            F.col("event_type") == "cancelled",
            F.struct(ts.alias("t"), F.col("cancelled_by").alias("cancelled_by")),
        )
    )

    def stage_min(event_type):
        return F.min(F.when(F.col("event_type") == event_type, ts))

    return (
        e.groupBy("order_id")
        .agg(
            placed.alias("placed"),
            carried.alias("carried"),
            cancelled.alias("cancelled"),
            stage_min("placed").alias("placed_ts"),
            stage_min("accepted").alias("accepted_ts"),
            stage_min("picked_up").alias("picked_up_ts"),
            stage_min("delivered").alias("delivered_ts"),
            stage_min("cancelled").alias("cancelled_ts"),
        )
        .select(
            F.col("order_id"),
            F.col("placed.customer_id").alias("customer_id"),
            F.col("placed.restaurant_id").alias("restaurant_id"),
            F.col("placed.zone_id").alias("zone_id"),
            F.col("carried.rider_id").alias("rider_id"),
            F.col("placed.delivery_class").alias("delivery_class"),
            F.col("placed.promised_minutes").cast("int").alias("promised_minutes"),
            F.col("placed.order_value").cast("double").alias("order_value"),
            F.col("placed_ts"),
            F.col("accepted_ts"),
            F.col("picked_up_ts"),
            F.col("delivered_ts"),
            F.col("cancelled_ts"),
            F.col("cancelled.cancelled_by").alias("cancelled_by"),
        )
    )


@dp.temporary_view()
def order_checked():
    r = spark.read.table("order_rebuild")

    # Q-A: references must exist in the CLEANED silver reference tables
    # (03_clean_reference): silver.customers/riders/zones are deduped by key,
    # restaurants_current = open versions of dim_restaurant_scd2. No .distinct()
    # needed - the cleaned layer guarantees one row per key.
    r = (
        r.join(
            spark.read.table("hop.silver.customers").select(
                F.col("customer_id").alias("_c")
            ),
            on=F.col("customer_id") == F.col("_c"),
            how="left",
        )
        .join(
            spark.read.table("hop.silver.restaurants_current").select(
                F.col("restaurant_id").alias("_r")
            ),
            on=F.col("restaurant_id") == F.col("_r"),
            how="left",
        )
        .join(
            spark.read.table("hop.silver.zones").select(
                F.col("zone_id").alias("_z")
            ),
            on=F.col("zone_id") == F.col("_z"),
            how="left",
        )
        .join(
            spark.read.table("hop.silver.riders").select(
                F.col("rider_id").alias("_rd")
            ),
            on=F.col("rider_id") == F.col("_rd"),
            how="left",
        )
    )
    qa = (
        F.col("_c").isNull()
        | F.col("_r").isNull()
        | F.col("_z").isNull()
        | (F.col("rider_id").isNotNull() & F.col("_rd").isNull())
    )

    # Q-B: exactly one terminal state must exist (delivered XOR cancelled)
    qb = (
        F.col("delivered_ts").isNull() & F.col("cancelled_ts").isNull()
    ) | (
        F.col("delivered_ts").isNotNull() & F.col("cancelled_ts").isNotNull()
    )

    # Q-C: timestamps must move forward through the lifecycle
    qc = (
        (
            F.col("accepted_ts").isNotNull()
            & F.col("placed_ts").isNotNull()
            & (F.col("accepted_ts") < F.col("placed_ts"))
        )
        | (
            F.col("picked_up_ts").isNotNull()
            & F.col("accepted_ts").isNotNull()
            & (F.col("picked_up_ts") < F.col("accepted_ts"))
        )
        | (
            F.col("delivered_ts").isNotNull()
            & F.col("picked_up_ts").isNotNull()
            & (F.col("delivered_ts") < F.col("picked_up_ts"))
        )
    )

    # Q-D: values must be sane for the delivery class
    qd = (
        (F.col("order_value") <= 0)
        | (~F.col("delivery_class").isin("instant", "standard"))
        | (
            (F.col("delivery_class") == "instant")
            & (F.col("promised_minutes") != 10)
        )
        | (
            (F.col("delivery_class") == "standard")
            & (~F.col("promised_minutes").isin(30, 35, 40, 45))
        )
    )

    failed_rules = F.filter(
        F.array(
            F.when(qa, F.lit("Q-A")),
            F.when(qb, F.lit("Q-B")),
            F.when(qc, F.lit("Q-C")),
            F.when(qd, F.lit("Q-D")),
        ),
        lambda x: x.isNotNull(),
    )

    status = (
        F.when(F.col("delivered_ts").isNotNull(), F.lit("delivered"))
        .otherwise(F.lit("cancelled"))
    )

    return r.withColumn("status", status).withColumn(
        "failed_rules", failed_rules
    ).drop("_c", "_r", "_z", "_rd")


@dp.materialized_view(
    name="orders",
    comment="One clean row per order; attributes from the earliest placed event, earliest timestamp per stage; quarantined orders excluded.",
)
def orders():
    return (
        spark.read.table("order_checked")
        .filter(F.size(F.col("failed_rules")) == 0)
        .drop("failed_rules")
    )


@dp.materialized_view(
    name="orders_quarantine",
    comment="Orders that broke at least one Q-rule, with ALL failed rules listed in failed_rules. Never overlaps orders.",
)
def orders_quarantine():
    return (
        spark.read.table("order_checked")
        .filter(F.size(F.col("failed_rules")) > 0)
    )
