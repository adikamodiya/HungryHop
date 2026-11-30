"""
R2 silver step 1: deduplicate order events.

Bronze keeps EVERY line of every batch file by contract, so the same event_id
can appear multiple times. This dataset collapses to exactly one row per
event_id, keeping the earliest ingested copy. All bronze columns plus the
lineage columns (_source_file, _ingest_ts, _platform) are preserved.
"""
from pyspark import pipelines as dp
from pyspark.sql import functions as F
from pyspark.sql.window import Window


@dp.materialized_view(
    name="order_events_dedup",
    comment="One row per event_id (earliest ingested copy kept); input to the order rebuild.",
)
def order_events_dedup():
    src = spark.read.table("hop.bronze.order_events")
    w = Window.partitionBy("event_id").orderBy(F.col("_ingest_ts").asc())
    return (
        src.withColumn("_rn", F.row_number().over(w))
        .filter(F.col("_rn") == 1)
        .drop("_rn")
    )
