"""
R3 silver step: restaurant dimension as SCD Type 2 history.

The bronze.restaurant feed is an out-of-order CDC stream (op INSERT/UPDATE/DELETE
with a change timestamp op_ts). Auto CDC applies the changes in op_ts order:

- a new version of a restaurant closes the previous one (__END_AT = change time)
- the latest version stays open (__END_AT IS NULL)
- late-arriving older changes still land in the right slot of the history

Point-in-time lookup (what a restaurant looked like when an order was placed):
  __START_AT <= placed_ts AND (__END_AT > placed_ts OR __END_AT IS NULL)

Defensive cleaning: padded strings are TRIMmed before Auto CDC so a future
CDC file with " RST-001" or padded cuisine can't fork the key or store dirty
values. Verified no-op on the current feed (0 of 206 rows needed trimming).
Case normalization is deliberately NOT applied - with SCD2, a case change
would look like a real change and fabricate a spurious historical version.
"""
from pyspark import pipelines as dp
from pyspark.sql import functions as F


@dp.temporary_view()
def restaurant_changes():
    return (
        spark.readStream.table("hop.bronze.restaurants")
        .withColumn("op_ts", F.to_timestamp("op_ts"))
        .withColumn("restaurant_id", F.trim("restaurant_id"))
        .withColumn("name", F.trim("name"))
        .withColumn("cuisine", F.trim("cuisine"))
        .withColumn("zone_id", F.trim("zone_id"))
    )


dp.create_streaming_table(
    name="dim_restaurant_scd2",
    comment="SCD Type 2 restaurant history; one row per version with __START_AT/__END_AT validity, open version has __END_AT IS NULL.",
)


dp.create_auto_cdc_flow(
    target="dim_restaurant_scd2",
    source="restaurant_changes",
    keys=["restaurant_id"],
    sequence_by="op_ts",
    apply_as_deletes=F.expr("op = 'DELETE'"),
    stored_as_scd_type=2,
    except_column_list=["op", "_rescued_data"],
)
