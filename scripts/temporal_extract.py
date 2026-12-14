import asyncio, json, os, re, sys, time
from collections import defaultdict
from pathlib import Path
from dotenv import load_dotenv
ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
import psycopg
from openai import AsyncOpenAI

METRICS = ["revenue", "cost_of_sales", "gross_profit", "operating_income", "net_income", "diluted_eps",
           "total_assets", "total_liabilities", "cash_and_equivalents", "accounts_receivable", "inventory",
           "cash_from_operations", "capex", "rnd_expense", "long_term_debt", "diluted_shares"]
PROMPT = f"""You extract financial-statement line items from SEC filing excerpts.
Return ONLY JSON: {{"facts":[{{"metric":"...", "period":"FY2018", "value":0.0, "unit":"USD_m", "page":0, "evidence":"..."}}]}}
Rules:
- metric must be one of: {", ".join(METRICS)}.
- period: the fiscal year the amount belongs to. Statements show 2-3 years side by side: extract EVERY period present for each metric.
- value: plain number (negative for losses). Use USD millions for money line items (USD for diluted_eps).
- page: the page number shown in the excerpt header (Page N).
- evidence: max 100 chars verbatim from the excerpt.
- Only values readable directly from the statement tables. No computed or derived numbers. Skip metrics not present."""

QUERIES = ["consolidated statements of operations", "consolidated statements of income", "consolidated balance sheets", "consolidated statements of cash flows"]

async def main():
    conn = psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=30, autocommit=True)
    rows = json.load(open(ROOT / "data/financebench/financebench_open_source.jsonl"))
    docs = {}
    for r in rows:
        if r["doc_type"] == "10k":
            docs[r["doc_name"]] = {"company": r["company"], "period": r["doc_period"]}
    have = {r[0] for r in conn.execute("select distinct doc_name from passages").fetchall()}
    docs = {d: v for d, v in docs.items() if d in have}
    byc = defaultdict(list)
    for d, v in docs.items(): byc[v["company"]].append(d)
    # docs of companies with >=2 10-Ks
    todo = sorted({d for c, ds in byc.items() if len(ds) >= 2 for d in ds})
    print("10-K docs to extract:", len(todo), flush=True)

    client = AsyncOpenAI(api_key=os.environ["DEEPSEEK_API_KEY"], base_url="https://api.deepseek.com", timeout=180)
    sem = asyncio.Semaphore(4)

    async def extract_doc(doc):
        import re as _re
        hdr = _re.compile(r"consolidated\s+(statements?|balance)", _re.I)
        chunks = {}
        with conn.cursor() as cur:
            cur.execute("SELECT id, page_num, text FROM passages WHERE doc_name=%s ORDER BY page_num", (doc,))
            for pid, pg, txt in cur.fetchall():
                if hdr.search(txt[:420]):
                    chunks[pid] = (pg, txt)
        sel = sorted(chunks.items(), key=lambda kv: kv[1][0])[:6]
        body = "\n\n".join(f"[Page {pg}]\n{txt}" for _, (pg, txt) in sel)
        async with sem:
            for attempt in range(2):
                try:
                    r = await client.chat.completions.create(
                        model=os.environ.get("EVAL_MODEL", "deepseek-flash"), temperature=0, max_tokens=4000,
                        extra_body={"thinking": {"type": "disabled"}, "response_format": {"type": "json_object"}},
                        messages=[{"role": "system", "content": PROMPT},
                                  {"role": "user", "content": f"Filing: {doc}\n\nEXCERPTS:\n{body}"}])
                    data = json.loads(r.choices[0].message.content)
                    facts = data.get("facts", [])
                    return doc, facts, ""
                except Exception as e:
                    err = repr(e)[:200]
        return doc, [], err

    out = {}
    t0 = time.time()
    for i, grp in enumerate(range(0, len(todo), 6), 1):
        batch = todo[grp:grp+6]
        res = await asyncio.gather(*[extract_doc(d) for d in batch])
        for doc, facts, err in res:
            out[doc] = {"doc": doc, "company": docs[doc]["company"], "doc_period": docs[doc]["period"], "facts": facts, "error": err}
            print(f"{doc}: {len(facts)} facts {err}", flush=True)
    (ROOT / "data/financebench/temporal_facts_raw.json").write_text(json.dumps(out, indent=1))
    print("DONE", len(out), f"{time.time()-t0:.0f}s", flush=True)

asyncio.run(main())
