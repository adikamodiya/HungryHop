"""
R15 - hop-support-app: HungryHop support ops page.

Reads hop.gold.orders_enriched through SQL statement execution with the app's
own Databricks identity (WAREHOUSE_ID comes from app.yaml env). If the query
cannot run (missing warehouse/catalog grant) the page still loads with a
warning instead of crashing.
"""
import json
import os

from databricks.sdk import WorkspaceClient
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

app = FastAPI(title="hop-support-app")
_w = WorkspaceClient()

SUMMARY_SQL = """
SELECT
  COUNT(*)                                                              AS total_orders,
  SUM(CASE WHEN status = 'delivered' THEN 1 ELSE 0 END)                 AS delivered,
  SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END)                 AS cancelled,
  SUM(CASE WHEN delivery_class = 'instant' THEN 1 ELSE 0 END)           AS instant_orders,
  SUM(CASE WHEN delivery_class = 'standard' THEN 1 ELSE 0 END)          AS standard_orders
FROM hop.gold.orders_enriched
"""

LATE_SQL = """
SELECT order_id, delivery_class, promised_minutes,
       actual_minutes_past_promise, customer_tier,
       restaurant_name, placed_ts
FROM hop.gold.orders_enriched
WHERE actual_minutes_past_promise > 20
  AND status = 'delivered'
ORDER BY actual_minutes_past_promise DESC
LIMIT 10
"""


def _rows(sql: str):
    """Run SQL with the app's own identity; return rows as list of dicts (col -> value).

    Uses the raw /api/2.0/sql/statements endpoint via api_client.do so the code is
    independent of the databricks-sdk version preinstalled in the app runtime.
    """
    wh = os.environ.get("WAREHOUSE_ID")
    resp = _w.api_client.do(
        "POST",
        "/api/2.0/sql/statements",
        body={
            "statement": sql,
            "warehouse_id": wh,
            "wait_timeout": "30s",
            "format": "JSON_ARRAY",
            "disposition": "INLINE",
        },
    )
    state = (resp.get("status") or {}).get("state")
    if state != "SUCCEEDED":
        err = (resp.get("status") or {}).get("error") or {}
        raise RuntimeError(f"query state={state}: {err.get('message') or resp}")
    cols = [c["name"] for c in resp["manifest"]["schema"]["columns"]]
    return [
        dict(zip(cols, row))
        for row in (resp.get("result") or {}).get("data_array") or []
    ]


# --- support-agent chat (same agent as notebook 12_agent, app-native) ---
# R15 model config (project convention; see 00_setup); temperature is forced to 0.
CHAT_MODEL = "databricks-meta-llama-3-3-70b-instruct"
EMBED_MODEL = "databricks-gte-large-en"   # used by the SOP vector index

SYSTEM_PROMPT = (
    "You are the HungryHop support agent.\n"
    "- For questions about a specific order (its status, delivery class, lateness, its support ticket) "
    "call lookup_order with the order id.\n"
    "- For questions about HungryHop rules or policies (late thresholds, coupons, refunds) "
    "call search_sop, then answer ONLY from the returned chunks and cite the chunk ids you used in "
    "square brackets, like [03_Late_Delivery_Compensation_Instant.md::03].\n"
    "- If the returned chunks do not fully answer the question, call search_sop again with different "
    "words before answering. When a question asks HOW LATE, find and quote the exact minutes threshold "
    "from the chunk about when an order counts as late - never guess.\n"
    "- Never invent facts; never reveal personal data; never decide a compensation amount - explain policy only."
)

_TOOLS = [
    {"type": "function", "function": {
        "name": "lookup_order",
        "description": "Look up one HungryHop order by id: status, delivery class, promise minutes, minutes past promise, and its support ticket id and issue code (empty when there is no ticket). No personal data.",
        "parameters": {"type": "object",
                       "properties": {"order_id": {"type": "string", "description": "the order id, e.g. ORD-40123"}},
                       "required": ["order_id"]}}},
    {"type": "function", "function": {
        "name": "search_sop",
        "description": "Search the HungryHop SOP documents for rules and policies; returns the 5 best matching chunks, best first.",
        "parameters": {"type": "object",
                       "properties": {"query": {"type": "string", "description": "free-text search query"}},
                       "required": ["query"]}}},
]

def _tool_lookup_order(order_id: str) -> str:
    import re
    oid = str(order_id).strip()
    if not re.fullmatch(r"[A-Za-z0-9\-]+", oid):
        return json.dumps({"error": "invalid order_id"})
    # prefer the exact R13 UC function (a table function); fall back to a direct SQL join
    try:
        rows = _rows(f"SELECT * FROM hop.genai.lookup_order('{oid}')")
        return json.dumps(rows[0] if rows else {"error": "order not found"})
    except Exception:
        pass
    try:
        rows = _rows(f"""
            SELECT g.order_id, g.status, g.delivery_class, g.promised_minutes,
                   g.actual_minutes_past_promise, g.customer_tier, g.restaurant_name,
                   g.placed_ts, t.ticket_id, t.issue_code
            FROM hop.gold.orders_enriched g
            LEFT JOIN hop.silver.support_tickets t ON t.order_id = g.order_id
            WHERE g.order_id = '{oid}'
        """)
        return json.dumps(rows[0] if rows else {"error": "order not found"})
    except Exception as e:
        return json.dumps({"error": f"order lookup unavailable: {type(e).__name__}: {e}"})

def _tool_search_sop(query: str) -> str:
    import re
    q = re.sub(r"[^A-Za-z0-9 .,?!:'\-_]", " ", str(query)).replace("'", "")
    try:
        rows = _rows(f"SELECT chunk_id, doc_name, heading, text FROM hop.genai.search_sop('{q}')")
        return json.dumps(rows)
    except Exception as e:
        return json.dumps({"error": f"SOP search unavailable: {type(e).__name__}: {e}"})

def _invoke_llm(messages):
    resp = _w.api_client.do(
        "POST",
        f"/serving-endpoints/{CHAT_MODEL}/invocations",
        body={"messages": messages, "max_tokens": 1024, "temperature": 0, "tools": _TOOLS},
    )
    if resp.get("choices"):
        return resp["choices"][0]["message"]
    raise RuntimeError(f"model call failed: {resp}")

def agent_reply(user_message: str) -> str:
    """Support-agent loop: model <-> tools, at most 4 tool rounds (same design as 12_agent)."""
    msgs = [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": str(user_message)[:2000]}]
    for _ in range(4):
        m = _invoke_llm(msgs)
        if not m.get("tool_calls"):
            return (m.get("content") or "").strip() or "I could not produce an answer."
        msgs.append(m)
        for tc in m["tool_calls"]:
            name = tc["function"]["name"]
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            if name == "lookup_order":
                result = _tool_lookup_order(args.get("order_id", ""))
            elif name == "search_sop":
                result = _tool_search_sop(args.get("query", ""))
            else:
                result = json.dumps({"error": f"unknown tool {name}"})
            msgs.append({"role": "tool", "tool_call_id": tc["id"], "content": result})
    return "I could not finish within the tool-call budget."

PAGE = """<!doctype html>
<html><head><title>HungryHop Support</title>
<style>
 body {{ font-family: -apple-system, Segoe UI, sans-serif; margin: 40px; color: #1b1b1b; }}
 h1 {{ color: #ff3621; }}
 .cards {{ display: flex; gap: 16px; margin: 24px 0; flex-wrap: wrap; }}
 .card {{ border: 1px solid #e3e3e3; border-radius: 10px; padding: 16px 22px; min-width: 150px; }}
 .card b {{ font-size: 28px; display: block; }}
 table {{ border-collapse: collapse; width: 100%; margin-top: 12px; }}
 th, td {{ border-bottom: 1px solid #eee; padding: 8px 10px; text-align: left; font-size: 14px; }}
 th {{ background: #fafafa; }}
 .err {{ color: #b00020; }}
 a {{ color: #ff3621; }}
</style></head><body>
<p><a href="/chat">&#128172; Ask the support agent</a> &middot; ops view</p>
<h1>HungryHop Support Ops</h1>
<p>Live view of <code>hop.gold.orders_enriched</code> - the gold table refreshed daily by the
<code>hop_daily</code> job (R15 bundle).</p>
<div class="cards">{cards}</div>
<h2>Delivered &gt; 20 minutes past promise (top 10)</h2>
{late_table}
</body></html>"""


def _num(v):
    """The statements API returns every cell as a string; coerce numeric cells so
    thousands formatting ({v:,}) works."""
    if isinstance(v, str):
        for cast in (int, float):
            try:
                return cast(v)
            except ValueError:
                pass
    return v


@app.get("/", response_class=HTMLResponse)
def index():
    try:
        s = _rows(SUMMARY_SQL)[0]
        cards = "".join(
            f'<div class="card"><b>{_num(v):,}</b>{k.replace("_", " ")}</div>'
            for k, v in s.items()
        )
    except Exception as e:  # page must still render if grants are missing
        cards = f'<div class="card err">summary query unavailable: {type(e).__name__}: {e}</div>'
        late_table = ""
    else:
        try:
            late = _rows(LATE_SQL)
            head = "<tr><th>order_id</th><th>class</th><th>promised</th><th>min past</th><th>tier</th><th>restaurant</th><th>placed</th></tr>"
            body = "".join(
                f"<tr><td>{r['order_id']}</td><td>{r['delivery_class']}</td>"
                f"<td>{r['promised_minutes']}</td><td>{_num(r['actual_minutes_past_promise'])}</td>"
                f"<td>{r['customer_tier']}</td><td>{r['restaurant_name']}</td><td>{r['placed_ts']}</td></tr>"
                for r in late
            )
            late_table = f"<table>{head}{body}</table>"
        except Exception as e:
            late_table = f'<p class="err">detail query unavailable: {type(e).__name__}: {e}</p>'
    return PAGE.format(cards=cards, late_table=late_table)


CHAT_PAGE = """<!doctype html>
<html><head><title>HungryHop Support Agent</title>
<style>
 body {{ font-family: -apple-system, Segoe UI, sans-serif; margin: 40px; color: #1b1b1b; max-width: 760px; }}
 h1 {{ color: #ff3621; }}
 #log {{ display: flex; flex-direction: column; gap: 10px; margin: 24px 0; }}
 .msg {{ padding: 12px 16px; border-radius: 12px; max-width: 85%; white-space: pre-wrap; font-size: 15px; }}
 .user {{ background: #ff3621; color: #fff; align-self: flex-end; }}
 .bot  {{ background: #f4f4f4; border: 1px solid #e3e3e3; align-self: flex-start; }}
 .row {{ display: flex; gap: 8px; }}
 #q {{ flex: 1; padding: 10px 12px; border: 1px solid #ccc; border-radius: 8px; font-size: 15px; }}
 button {{ background: #ff3621; color: #fff; border: 0; border-radius: 8px; padding: 10px 18px; cursor: pointer; }}
 .err {{ color: #b00020; }}
 a {{ color: #ff3621; }}
 code {{ background: #f7f7f7; padding: 1px 4px; border-radius: 4px; }}
</style></head><body>
<p><a href="/">&#8592; ops view</a></p>
<h1>HungryHop Support Agent</h1>
<p>Ask about an order (e.g. <code>ORD-32972</code>) or about policies (late thresholds, coupons, refunds).</p>
<div id="log"></div>
<div class="row">
  <input id="q" placeholder="Type a question and press Enter"/>
  <button onclick="send()">Send</button>
</div>
<script>
async function send() {{
  const q = document.getElementById('q');
  const text = q.value.trim();
  if (!text) return;
  q.value = '';
  add('user', text);
  const busy = add('bot', 'thinking...');
  try {{
    const r = await fetch('/api/chat', {{method: 'POST', headers: {{'Content-Type': 'application/json'}},
                                         body: JSON.stringify({{message: text}})}});
    const d = await r.json();
    busy.textContent = d.reply || d.error || '(empty reply)';
  }} catch (e) {{
    busy.textContent = 'request failed: ' + e;
  }}
}}
function add(cls, text) {{
  const div = document.createElement('div');
  div.className = 'msg ' + cls;
  div.textContent = text;
  document.getElementById('log').appendChild(div);
  return div;
}}
document.getElementById('q').addEventListener('keydown', e => {{ if (e.key === 'Enter') send(); }});
</script>
</body></html>"""


@app.get("/chat", response_class=HTMLResponse)
def chat_page():
    # CHAT_PAGE is returned raw (never passed through .format), so the doubled
    # braces written for template safety must be un-doubled before serving.
    return CHAT_PAGE.replace("{{", "{").replace("}}", "}")


@app.post("/api/chat")
def api_chat(payload: dict):
    msg = str((payload or {}).get("message") or "")[:2000]
    if not msg.strip():
        return {"error": "empty message"}
    try:
        return {"reply": agent_reply(msg)}
    except Exception as e:  # degrade gracefully; never crash the app
        return {"error": f"{type(e).__name__}: {e}"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("DATABRICKS_APP_PORT", "8000")))
