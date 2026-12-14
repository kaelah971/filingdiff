import json, os, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parents[1]
LINKS = json.loads((ROOT/"data/financebench/doc_links.json").read_text())
OUT = ROOT/"data/financebench/pdfs"
OUT.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept": "application/pdf,*/*"}

def get(doc, url):
    p = OUT/f"{doc}.pdf"
    if p.exists() and p.stat().st_size > 50_000 and p.open("rb").read(4) == b"%PDF":
        return doc, "skip", p.stat().st_size
    last = ""
    for attempt in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=90, allow_redirects=True)
            if r.status_code == 200 and r.content[:4] == b"%PDF" and len(r.content) > 50_000:
                p.write_bytes(r.content)
                return doc, "ok", len(r.content)
            last = f"http {r.status_code} len {len(r.content)} magic {r.content[:4]!r}"
        except Exception as e:
            last = repr(e)[:200]
        time.sleep(1.5 * (attempt + 1))
    return doc, f"FAIL {last}", 0

def main():
    todo = sorted(LINKS.items())
    ok = fail = skip = 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(get, d, u): d for d, u in todo}
        for i, f in enumerate(as_completed(futs), 1):
            doc, status, size = f.result()
            if status == "ok": ok += 1
            elif status == "skip": skip += 1
            else: fail += 1
            print(f"[{i}/{len(todo)}] {doc}: {status} {size//1024 if size else 0}KB", flush=True)
    print(f"DONE ok={ok} skip={skip} fail={fail}", flush=True)

if __name__ == "__main__":
    main()
