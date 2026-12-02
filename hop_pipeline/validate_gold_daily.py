# Databricks notebook source
# R15 - hop_daily validation task: the TARGET catalog's gold table must hold
# exactly the rows of the source-of-truth hop.gold.orders_enriched.

catalog = dbutils.widgets.get("catalog")

tgt = spark.table(f"{catalog}.gold.orders_enriched").count()
src = spark.table("hop.gold.orders_enriched").count()

assert tgt > 0, f"{catalog}.gold.orders_enriched is empty"
assert tgt == src, (
    f"row mismatch: {catalog}.gold.orders_enriched={tgt} "
    f"vs hop.gold.orders_enriched={src}"
)
print(f"OK: {catalog}.gold.orders_enriched has {tgt} rows (matches hop.gold.orders_enriched)")
