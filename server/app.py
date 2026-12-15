"""FilingDiff API — HydraDB/SelfGraph graph traversal + Neon retrieval + DeepSeek generation."""
import asyncio, json, os, re, sys, time, uuid
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from dotenv import load_dotenv
load_dotenv(ROOT / ".env")

from fastapi import FastAPI, HTTPException
from datetime import date as _date
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from selfgraph import SelfGraph
from run_eval import Harness, parse_scope, SYSTEM_PROMPT, EVAL_MODEL, TOP_K, hit
from graph_common import make_store, company_id, filing_id, passage_id, slug, SCHEMA

app = FastAPI(title="FilingDiff API")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

H: Optional[Harness] = None
_graph = None

def harness():
    global H
    if H is None:
        H = Harness()
    return H

async def graph():
    global _graph
    if _graph is None:
        _graph = SelfGraph(store=make_store(os.getenv("GRAPH_STORE", "hydradb")), schema=SCHEMA, contradiction="supersede", level="light")
        await _graph.initialize()
    return _graph


# Official filing URLs (FinanceBench doc_links.json) so every citation can open the real page.
DOC_LINKS: dict = {}
try:
    DOC_LINKS = json.loads((ROOT / "data" / "financebench" / "doc_links.json").read_text(encoding="utf-8"))
except Exception:
    DOC_LINKS = {}


def doc_url(doc, page):
    base = DOC_LINKS.get(doc or "")
    if not base:
        return None
    return f"{base}#page={page}" if page else base


def clean_text(s):
    """The model occasionally echoes a U+FFFD dash from PDF extraction; show a real dash instead."""
    if not isinstance(s, str):
        return s
    s = s.replace("\ufffd", "—")
    return re.sub(r"\s*—\s*—\s*", " — ", s)


class QueryIn(BaseModel):
    question: str
    company: Optional[str] = None
    fiscalYear: Optional[int] = None
    formType: Optional[str] = None


@app.get("/api/health")
async def health():
    try:
        h = harness()
        n = h.execute("select count(*) from passages").fetchone()[0]
        return {"ok": True, "passages": n, "model": EVAL_MODEL}
    except Exception as e:
        return {"ok": False, "error": str(e)[:200], "model": EVAL_MODEL}


@app.get("/api/companies")
async def companies():
    h = harness()
    rows = h._rows("""
        SELECT company, count(*) AS passages, array_agg(DISTINCT doc_name) AS docs,
               array_agg(DISTINCT fiscal_year) AS years, array_agg(DISTINCT form_type) AS forms
        FROM passages GROUP BY company ORDER BY company""", ())
    for r in rows:
        r["years"] = sorted([y for y in r["years"] if y is not None])
        r["docs"] = sorted(r["docs"])
    return {"companies": rows}


@app.get("/api/filings")
async def filings(company: str):
    h = harness()
    rows = h._rows("""SELECT doc_name, min(fiscal_year) AS fiscal_year, min(form_type) AS form_type,
                             min(filing_date) AS filing_date, count(*) AS passages, max(page_num) AS last_page
                      FROM passages WHERE company=%s GROUP BY doc_name ORDER BY filing_date, doc_name""", (company,))
    return {"filings": rows}


@app.post("/api/query")
async def query(body: QueryIn):
    h = harness(); g = await graph()
    t0 = time.perf_counter()
    q = body.question.strip()
    if not q:
        raise HTTPException(status_code=400, detail="Type a question first.")
    companies = sorted({r[0] for r in h.conn.execute("select distinct company from passages").fetchall()})
    scope = parse_scope(q, companies)
    h.company_names = companies
    if body.company:
        scope = ([body.company] if body.company in companies else scope[0], [body.fiscalYear] if body.fiscalYear else scope[1],
                 [body.formType] if body.formType else scope[2])
    elif body.fiscalYear:
        scope = (scope[0], [body.fiscalYear], scope[2])
    # Detect a conflict between what the question says and the filters the user set.
    qcomp, qyears, qforms = parse_scope(q, companies)
    mismatch = None
    if (body.company and qcomp and body.company not in qcomp) or \
       (body.fiscalYear and qyears and body.fiscalYear not in qyears):
        mismatch = {"questionCompanies": qcomp, "questionYears": qyears, "questionForms": qforms,
                    "filterCompany": body.company, "filterYear": body.fiscalYear, "filterForm": body.formType}
    # "As originally reported in its FY2017 10-K…" reads the graph at that filing's time (valid time).
    as_of = None
    if "originally" in q.lower():
        ym = re.search(r"(20\d{2})", q)
        if ym:
            as_of = f"{int(ym.group(1)) + 1}-12-31"
    rows, meta = await h.arm3(g, q, scope, as_of=as_of)
    ans, llm_ms, cost, ptok, ctok = await h.generate(q, rows, meta.get("facts"))
    ans = clean_text(ans)
    verified = "UNVERIFIED_IN_FILINGS" not in ans
    citations = [{"index": i + 1, "docName": r["doc_name"], "pageNum": r["page_num"],
                  "excerpt": clean_text(r["text"]), "url": doc_url(r["doc_name"], r["page_num"])}
                 for i, r in enumerate(rows)]
    facts_out = []
    for f in meta.get("facts") or []:
        f2 = dict(f)
        f2["url"] = doc_url(f2.get("source_doc"), f2.get("source_page"))
        facts_out.append(f2)
    return {"answer": ans, "verified": verified, "pathTrace": meta.get("path", meta.get("scope")),
            "scope": meta.get("scope"), "yearNote": meta.get("year_note"),
            "citations": citations, "resolvedFacts": facts_out,
            "mismatch": mismatch, "asOf": as_of,
            "latencyMs": round((time.perf_counter() - t0) * 1000), "costUsd": round(cost, 6),
            "tokens": {"prompt": ptok, "completion": ctok}}


# ------------------------------------------------------------------ temporal state / diff
async def metric_state(g, company: str, as_of: Optional[str]):
    """Resolved MetricSlot -> MetricValue state for a company at a point in time (valid time axis)."""
    cid = company_id(company)
    res = await g.neighbors(cid, direction="out", limit=300, as_of=as_of)
    slots = [n.entity for n in res.neighbors if n.entity.type == "MetricSlot"]
    out = []
    for s in slots:
        vr = await g.neighbors(s.id, direction="out", limit=20, as_of=as_of)
        for n in vr.neighbors:
            e = n.entity
            if e.type == "MetricValue":
                out.append({"slot": s.id, "name": s.name, "metric": s.properties.get("metric"),
                            "period": s.properties.get("period"), "value": e.properties.get("value"),
                            "unit": e.properties.get("unit"), "source_doc": e.properties.get("source_doc"),
                            "source_page": e.properties.get("source_page"), "filing_date": e.properties.get("filing_date"),
                            "url": doc_url(e.properties.get("source_doc"), e.properties.get("source_page"))})
    return out


class DiffIn(BaseModel):
    company: str
    sinceDate: str
    untilDate: str


def _iso_date(s):
    try:
        return _date.fromisoformat((s or "").strip())
    except Exception:
        return None


@app.post("/api/diff")
async def diff(body: DiffIn):
    sd, ed = _iso_date(body.sinceDate), _iso_date(body.untilDate)
    if not sd or not ed:
        raise HTTPException(status_code=400, detail="Pick both dates — “Before” and “After”.")
    if sd > ed:
        raise HTTPException(status_code=400, detail="“Before” must be earlier than “After”.")
    body.sinceDate, body.untilDate = sd.isoformat(), ed.isoformat()
    h = harness(); g = await graph()
    a = await metric_state(g, body.company, body.sinceDate)
    b = await metric_state(g, body.company, body.untilDate)
    amap = {x["slot"]: x for x in a}
    bmap = {x["slot"]: x for x in b}
    changed, added = [], []
    for k, v in bmap.items():
        old = amap.get(k)
        if old is None:
            added.append(v)
        elif str(old["value"]) != str(v["value"]):
            changed.append({"slot": v["name"], "metric": v["metric"], "period": v["period"], "unit": v["unit"],
                            "old": old, "new": v})
    removed = [amap[k] for k in amap if k not in bmap]
    filings = h._rows("""SELECT doc_name, min(fiscal_year) AS fiscal_year, min(form_type) AS form_type, min(filing_date) AS filing_date
                         FROM passages WHERE company=%s AND filing_date > %s AND filing_date <= %s
                         GROUP BY doc_name ORDER BY filing_date""", (body.company, body.sinceDate, body.untilDate))
    return {"company": body.company, "since": body.sinceDate, "until": body.untilDate,
            "changed": changed, "added": added, "removed": removed,
            "newFilings": filings,
            "stateSince": a, "stateUntil": b}


# ------------------------------------------------------------------ live ingest (supersede)
class IngestIn(BaseModel):
    company: str
    docName: Optional[str] = None
    eventTime: Optional[str] = None
    text: str
    metric: Optional[str] = None
    period: Optional[str] = None
    value: Optional[float] = None
    unit: Optional[str] = None


EXTRACT_PROMPT = """Extract structured metric facts from this SEC filing excerpt.
Return ONLY JSON: {"facts":[{"metric": "<short lowercase metric name e.g. revenue, net income, capex, eps>", "period": "FY2023", "value": <number>, "unit": "USD_m"}]}
Rules: only extract explicit numeric financial metrics (revenue, net income, operating income, capex, R&D, EPS, guidance values). If none, return {"facts":[]}."""


@app.post("/api/ingest")
async def ingest(body: IngestIn):
    h = harness(); g = await graph()
    company = (body.company or "").strip()
    text = (body.text or "").strip()
    if not company:
        raise HTTPException(status_code=400, detail="Pick a company.")
    if not text:
        raise HTTPException(status_code=400, detail="Add some filing text first.")
    doc = body.docName or f"{slug(company).upper()}_LIVE"
    et = body.eventTime or "2024-01-01"
    cid, fid = company_id(company), filing_id(doc)
    ents = [{"id": cid, "type": "Company", "name": company},
            {"id": fid, "type": "Filing", "name": doc,
             "properties": {"form_type": "LIVE", "fiscal_year": int(et[:4]), "filing_date": et, "company": company}}]
    rels = [{"from_entity": cid, "type": "FILED", "to_entity": fid}]
    pid = passage_id(doc, 1, 0)
    ents.append({"id": pid, "type": "Passage", "name": f"{doc} p1",
                 "properties": {"text": text.replace("\x00", " "), "page_num": 1, "chunk_idx": 0, "doc_name": doc}})
    rels.append({"from_entity": fid, "type": "HAS_PASSAGE", "to_entity": pid})

    facts = []
    if body.metric and body.value is not None:
        facts = [{"metric": body.metric, "period": body.period or f"FY{et[:4]}", "value": body.value, "unit": body.unit or ""}]
    else:
        try:
            r = await h.llm.chat.completions.create(model=EVAL_MODEL, temperature=0, max_tokens=400,
                extra_body={"thinking": {"type": "disabled"}, "response_format": {"type": "json_object"}},
                messages=[{"role": "user", "content": EXTRACT_PROMPT + "\n\nEXCERPT:\n" + text}])
            facts = json.loads(r.choices[0].message.content).get("facts", [])
        except Exception:
            facts = []

    written = []
    for f in facts:
        metric, period, val = str(f.get("metric", "")).lower().strip(), str(f.get("period", "")).strip(), f.get("value")
        if not metric or val is None:
            continue
        sid = f"metricslot:{slug(company)}-{slug(metric)}-{slug(period)}"
        vid = f"metricvalue:{slug(company)}-{slug(metric)}-{slug(period)}-{slug(str(val))}"
        ents.append({"id": sid, "type": "MetricSlot", "name": f"{company} {metric} {period}",
                     "properties": {"metric": metric, "period": period}})
        ents.append({"id": vid, "type": "MetricValue", "name": f"{val} {f.get('unit','')}".strip(),
                     "properties": {"value": val, "unit": f.get("unit", ""), "source_doc": doc, "source_page": 1, "filing_date": et}})
        rels.append({"from_entity": cid, "type": "HAS_SLOT", "to_entity": sid})
        rels.append({"from_entity": sid, "type": "HAS_VALUE", "to_entity": vid})
        rels.append({"from_entity": vid, "type": "FROM_PASSAGE", "to_entity": pid})
        written.append({"slot": sid, "value": val, "period": period, "metric": metric, "unit": f.get("unit", "")})

    res = await g.insert.facts({"entities": ents, "relations": rels}, event_time=et, source_id=f"live-{uuid.uuid4().hex[:8]}")

    # Mirror the passage into Neon (text + embedding) so Ask can retrieve it straight away.
    mirrored = True
    try:
        nid = f"{doc}:p1:c0"
        fy = int(et[:4]) if et[:4].isdigit() else None
        h.execute("""INSERT INTO passages (id, doc_name, company, fiscal_year, form_type, filing_date, page_num, pdf_page, chunk_idx, text, char_len)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                     ON CONFLICT (id) DO UPDATE SET text = EXCLUDED.text, company = EXCLUDED.company,
                       fiscal_year = EXCLUDED.fiscal_year, filing_date = EXCLUDED.filing_date, form_type = EXCLUDED.form_type""",
                  (nid, doc, company, fy, "LIVE", et, 1, 1, 0, text.replace("\x00", " "), len(text)))
        vec = h.embed_query(text)
        vlit = "[" + ",".join(f"{x:.6f}" for x in vec) + "]"
        h.execute("INSERT INTO passage_embeddings (id, embedding) VALUES (%s, %s::vector) ON CONFLICT (id) DO UPDATE SET embedding = EXCLUDED.embedding", (nid, vlit))
    except Exception as e:
        mirrored = False
        print("neon mirror failed:", repr(e)[:200], flush=True)

    return {"status": "ingested", "company": company, "filing": doc, "eventTime": et,
            "factsExtracted": written, "relationsWritten": len(rels), "searchable": mirrored}


# ------------------------------------------------------------------ benchmark viewer
@app.get("/api/benchmark")
async def benchmark():
    out = {}
    for name, fname in (("financebench", "results/eval_report.json"), ("temporal", "results/eval_temporal.json")):
        p = ROOT / fname
        if p.exists():
            out[name] = json.loads(p.read_text())
    return out
