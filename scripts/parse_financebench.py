import json, re, time
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/financebench"
PDF = DATA / "pdfs"
OUT = DATA / "parsed_passages.jsonl"
rows = json.load(open(DATA / "financebench_open_source.jsonl"))
docs = {r["doc_name"]: r for r in rows}
FORM = {"10k": "10-K", "10q": "10-Q", "8k": "8-K", "Earnings": "EARNINGS"}

def filing_date(period, form, doc_name):
    m = re.search(r"dated-(\d{4})-(\d{2})-(\d{2})", doc_name)
    if m: return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    y = int(period)
    if form == "10-K": return f"{y+1}-03-01"
    if form == "10-Q":
        q = re.search(r"Q([1-4])", doc_name); qn = int(q.group(1)) if q else 2
        return f"{y}-{(3*qn):02d}-15"
    return f"{y+1}-02-15"

def clean(t):
    return re.sub(r"\s+", " ", t.replace("\u00a0", " ").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')).strip()

def chunk(text, size=1200, overlap=150):
    if len(text) <= size: return [text] if text else []
    out, i = [], 0
    while i < len(text):
        out.append(text[i:i+size])
        if i + size >= len(text): break
        i += size - overlap
    return out

def parse_one(pdf_path):
    import pymupdf
    p = Path(pdf_path); doc = p.stem; r = docs.get(doc, {})
    company = r.get("company", doc.split("_")[0])
    form = FORM.get(r.get("doc_type", "10k"), "10-K")
    period = r.get("doc_period", 0)
    fdate = filing_date(period, form, doc)
    out = []
    try:
        d = pymupdf.open(str(p))
        npages = d.page_count
        for pn in range(1, npages + 1):
            txt = clean(d.load_page(pn - 1).get_text("text") or "")
            if len(txt) < 20: continue
            for ci, c in enumerate(chunk(txt)):
                out.append({"id": f"{doc}:p{pn}:c{ci}", "doc_name": doc, "company": company,
                            "fiscal_year": int(period) if str(period).isdigit() else None,
                            "form_type": form, "filing_date": fdate, "page_num": pn,
                            "chunk_idx": ci, "text": c})
        d.close()
        return doc, npages, out, ""
    except Exception as e:
        return doc, 0, [], repr(e)[:120]

if __name__ == "__main__":
    t0 = time.time(); pdfs = sorted(str(p) for p in PDF.glob("*.pdf")); allout = []
    with ProcessPoolExecutor(max_workers=3) as ex:
        for i, (doc, npages, out, err) in enumerate(ex.map(parse_one, pdfs), 1):
            allout.extend(out)
            print(f"[{i}/{len(pdfs)}] {doc}: pages={npages} chunks={len(out)} {err}", flush=True)
    with open(OUT, "w") as f:
        for x in allout: f.write(json.dumps(x) + "\n")
    print("TOTAL passages:", len(allout), "docs:", len({x['doc_name'] for x in allout}), f"{time.time()-t0:.1f}s")
