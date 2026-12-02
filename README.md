# HungryHop — delivery ops lakehouse, agent & compensation assistant

One row per clean order, an ops dashboard, an SOP knowledge base, and an
LLM support/compensation assistant — built round by round (R1–R15) in this
repository.

## Setup

- **Project location:** this Git folder (`HungryHop/`), notebooks `00_setup`
  through `12_agent` plus the `hop_pipeline/` transformations, `app/`, and
  `evidence/`.
- **Catalog:** all curated data lives in the `hop` catalog
  (`hop.silver.*`, `hop.gold.orders_enriched` — 27 contract columns,
  policy-free).
- **Model config:** every notebook defines
  `CHAT_MODEL = "databricks-meta-llama-3-3-70b-instruct"` and
  `EMBED_MODEL = "databricks-gte-large-en"`; all LLM calls run with
  temperature 0 for deterministic output.
- **Compute:** serverless everywhere (notebooks, pipeline, job, app).
- **Unity Catalog functions** for the agent: `hop.genai.lookup_order` and
  `hop.genai.search_sop` (no PII leaves the gold/SOP tables).

## Run order

1. `00_setup` — workspace variables and model config.
2. `01_ingest`, `02_ingest_seeds` — raw files into `hop.raw`.
3. `03_clean_reference` — cleaned silver reference tables.
4. Lakeflow pipeline (`hop_pipeline/`) — silver orders, event dedup, and
   `dim_restaurant_scd2` (or notebook `02_ingest_seeds` + `03_clean_reference`
   equivalents).
5. `04_gold` — builds `hop.gold.orders_enriched` (source of truth).
6. `05_governance` … `08_ticket_classify` — governance, analytics, tickets.
7. `09_sop_chunk_index` — SOP chunk + vector index; `10_rag_eval`,
   `11_compensation`, `12_agent` — RAG evaluation, compensation logic, and the
   support agent.
8. Daily: the `hop_daily_<target>` job (below) refreshes and validates gold.

## Bundle deploy

The project ships as a Declarative Automation Bundle (`databricks.yml`):

- **Pipeline** `hop-gold-orders-enriched-<target>` — publishes
  `gold.orders_enriched` into the target catalog from the shared
  `hop.silver` layer (serverless).
- **Job** `hop_daily_<target>` — 2 tasks (pipeline refresh + row-parity
  validation notebook).
- **Targets** `dev` → catalog `hop_dev`, `prod` → catalog `hop_prod`.

Deploy and run (full log in `evidence/r15_bundle_log.txt`):

```bash
databricks bundle validate -t dev
databricks bundle deploy -t dev
databricks bundle run hop_daily -t dev
databricks bundle deploy -t prod
databricks bundle run hop_daily -t prod
```

Both targets produce `hop_dev.gold.orders_enriched` and
`hop_prod.gold.orders_enriched` with exactly the same rows as
`hop.gold.orders_enriched` (14,960 rows, verified).

## App

- **App:** `hop-support-app` (source in `app/` — FastAPI + `app.yaml`).
- **URL:** https://hop-support-app-7474649491412411.aws.databricksapps.com
- **Chat:** `/chat` — a chat with the same support agent as notebook
  `12_agent` (tools `hop.genai.lookup_order` and `hop.genai.search_sop`,
  cited answers, temperature 0). Link at the top of the ops page.
- **Ops view:** `/` — live summary cards and the worst late deliveries from
  `hop.gold.orders_enriched` (query via SQL statement execution).
- Screenshot: `evidence/screenshots/r15_app.png` (chat page; ops view in
  `r15_app_ops.png`).
- Note: on Free Edition the app stops after ~24 h of inactivity — restart it
  before grading (`Apps → hop-support-app → Start`).

## Grade

Run `grader/00_grader` from the Git folder; it writes
`evidence/scorecard.json`. Before grading make sure: the app is RUNNING,
`evidence/` contains all round artifacts, and no personal access tokens exist
anywhere in the repo.
