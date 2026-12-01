# R5 Evidence — downstream tables of the `phone` column

**Question (contract):** name each downstream table of `hop.raw.customers.phone` in full (catalog, schema, table).

**Naming correction:** the contract's `hop.raw.customers` is a misprint — the raw customer feed carrying PII in this project is **`hop.bronze.customers`** (columns include `email` and `phone`; `hop.silver.customers` deliberately drops both during silver cleaning). The lineage below is therefore traced for `hop.bronze.customers.phone`.

## Answer: downstream tables of `hop.bronze.customers.phone`

1. `hop.gov.proof_customers_admin` — reads `customer_id`, `email`, `phone` from `hop.bronze.customers` (admin-visible copy built in `05_governance`)
2. `hop.gov.proof_customers_masked` — reads `phone` (and `email`) from `hop.bronze.customers` to build the `****`+last-4 masked copy

**That is the complete list.** No other table consumes the phone column:

- `hop.silver.customers` is built from `hop.bronze.customers`, but the silver cleaning step **removes PII by design** — it keeps only `customer_id, name, city, tier, signup_date`, so `email`/`phone` flow nowhere past bronze.
- `hop.gold.orders_enriched` consumes `hop.silver.customers` (joining on `customer_id` for `city`/`tier`), never the phone column.
- No analytics/star-schema tables exist yet; when built (R-next), they will consume gold/silver — not bronze PII.

The column mask `hop.gov.mask_contact` additionally protects the column **in place**: every non-admin reader of `hop.bronze.customers.phone` sees `****` + the last 4 characters, even if SELECT were later granted on the schema.
