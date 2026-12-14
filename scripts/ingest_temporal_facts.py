import asyncio, json, re, sys, time
from collections import defaultdict
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from graph_common import *

# ---- normalisation rules (documented in README):
#  * Corning 2022 10-K: extraction picked consolidated "Net income" (incl. NCI); use attributable-to-Corning figures.
#  * 3M 2022 10-K: two net-income rows in the same filing (with / without NCI); keep attributable-to-3M.
#  * Best Buy: "capex" in 2017 10-K is cash-flow additions to PP&E, in 2019 10-K is "total capital expenditures"
#    (different definition) -> drop capex for Best Buy to avoid a false supersession.
OVERRIDES = {
    ("CORNING_2022_10K", "net_income", "FY2022"): 1316,
    ("CORNING_2022_10K", "net_income", "FY2021"): 1906,
    ("CORNING_2022_10K", "net_income", "FY2020"): 512,
}
DROP = {("BESTBUY_2017_10K", "capex"), ("BESTBUY_2019_10K", "capex")}
# 3M: keep the attributable figures
KEEP_3M = {"FY2022": 5777, "FY2021": 5921, "FY2020": 0, "FY2019": 0, "FY2018": 0, "FY2017": 0, "FY2016": 0}

def period_norm(p):
    m = re.search(r"(20\d{2})", str(p or "")); return f"FY{m.group(1)}" if m else None

def load_facts():
    raw = json.load(open(ROOT / "data/financebench/temporal_facts_raw.json"))
    parsed = {}
    for line in open(ROOT / "data/financebench/parsed_passages.jsonl"):
        p = json.loads(line); parsed.setdefault(p["doc_name"], p["filing_date"])
    clean = []
    for doc, v in raw.items():
        fd = parsed.get(doc)
        seen = {}
        for f in v["facts"]:
            metric = str(f.get("metric") or "").lower(); per = period_norm(f.get("period")); val = f.get("value")
            if not metric or not per or val is None: continue
            if (doc, metric) in DROP: continue
            if doc.startswith("3M_") and metric == "net_income":
                if per in KEEP_3M and KEEP_3M[per]: val = KEEP_3M[per]
                elif per in KEEP_3M: continue
            if (doc, metric, per) in OVERRIDES: val = OVERRIDES[(doc, metric, per)]
            key = (metric, per, str(val))
            if key in seen: continue
            seen[key] = True
            clean.append({"doc": doc, "company": v["company"], "filing_date": fd, "metric": metric,
                          "period": per, "value": val, "unit": f.get("unit") or "", "page": f.get("page")})
    return clean

async def main():
    facts = load_facts()
    facts.sort(key=lambda x: (x["company"], x["metric"], x["period"], x["filing_date"] or ""))
    print("clean facts:", len(facts), flush=True)
    slots = {}
    for f in facts:
        sk = (f["company"], f["metric"], f["period"])
        slots.setdefault(sk, []).append(f)
    ents, seen_e = [], set()
    def add_ent(e):
        if e["id"] not in seen_e: seen_e.add(e["id"]); ents.append(e)
    slot_rel_time = {}   # (rel key) -> (rel, event_time)
    val_rel_time = {}
    for (company, metric, period), fs in slots.items():
        cid = company_id(company)
        sid = f"metricslot:{slug(company)}-{slug(metric)}-{slug(period)}"
        add_ent({"id": sid, "type": "MetricSlot", "name": f"{company} {metric} {period}",
                 "properties": {"metric": metric, "period": period, "company": company}})
        dates = sorted([x["filing_date"] for x in fs if x.get("filing_date")])
        slot_rel_time[(cid, sid)] = ({"from_entity": cid, "type": "HAS_SLOT", "to_entity": sid}, dates[0] if dates else None)
        uniq = {}
        for f in sorted(fs, key=lambda x: x["filing_date"] or ""):
            vid = f"metricvalue:{slug(company)}-{slug(metric)}-{slug(period)}-{slug(str(f['value']))}"
            if vid in uniq:  # keep latest filing's provenance for identical value
                pass
            uniq[vid] = f
            add_ent({"id": vid, "type": "MetricValue", "name": f"{f['value']} {f['unit']}".strip(),
                     "properties": {"value": f["value"], "unit": f["unit"], "metric": metric, "period": period,
                                    "source_doc": f["doc"], "source_page": f["page"], "filing_date": f["filing_date"]}})
        for vid, f in uniq.items():
            val_rel_time[(sid, vid, f["filing_date"])] = ({"from_entity": sid, "type": "HAS_VALUE", "to_entity": vid}, f["filing_date"])
    print("slots:", len(slots), "entities:", len(ents), "slot rels:", len(slot_rel_time), "value rels:", len(val_rel_time), flush=True)
    t0 = time.time()
    async with open_graph(make_store("hydradb")) as g:
        for i in range(0, len(ents), 200):
            await g.insert.facts({"entities": ents[i:i+200], "relations": []}, source_id=f"tf2-e{i}")
        # HAS_SLOT grouped by event_time
        by_time = defaultdict(list)
        for rel, et in slot_rel_time.values(): by_time[et].append(rel)
        for et, rs in sorted(by_time.items(), key=lambda kv: kv[0] or ""):
            for i in range(0, len(rs), 200):
                await g.insert.facts({"entities": [], "relations": rs[i:i+200]}, event_time=et, source_id=f"tf2-slot-{et}-{i}")
        # HAS_VALUE in ascending filing date (so supersede retires older values)
        by_time = defaultdict(list)
        for (rel, et) in val_rel_time.values(): by_time[et].append(rel)
        for et, rs in sorted(by_time.items(), key=lambda kv: kv[0] or ""):
            for i in range(0, len(rs), 200):
                await g.insert.facts({"entities": [], "relations": rs[i:i+200]}, event_time=et, source_id=f"tf2-val-{et}-{i}")
    print(f"TEMPORAL FACTS INGESTED {time.time()-t0:.1f}s", flush=True)

if __name__ == "__main__":
    asyncio.run(main())
