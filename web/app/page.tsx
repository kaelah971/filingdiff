"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

const API = process.env.NEXT_PUBLIC_API_BASE ?? "";

type CompanyRow = { company: string; passages: number; docs: string[]; years: number[]; forms: string[] };
type Citation = { index: number; docName: string; pageNum: number; excerpt: string };
type QueryResp = {
  answer: string; verified: boolean; pathTrace: string; scope?: string; yearNote?: string;
  citations: Citation[]; resolvedFacts: { slot: string; value: unknown; unit?: string; source_doc?: string; source_page?: number }[];
  latencyMs: number; costUsd: number; tokens: { prompt: number; completion: number };
};
type DiffResp = {
  company: string; since: string; until: string;
  changed: { slot: string; metric: string; period: string; unit: string; old: { value: unknown; source_doc?: string; source_page?: number; filing_date?: string }; new: { value: unknown; source_doc?: string; source_page?: number; filing_date?: string } }[];
  added: { name: string; metric: string; period: string; value: unknown; unit?: string; source_doc?: string; source_page?: number }[];
  removed: { name: string; metric: string; period: string; value: unknown }[];
  newFilings: { doc_name: string; fiscal_year: number; form_type: string; filing_date: string }[];
  stateSince: unknown[]; stateUntil: unknown[];
};
type IngestResp = { status: string; company: string; filing: string; eventTime: string; factsExtracted: { metric: string; period: string; value: number; slot: string }[]; relationsWritten: number };
type ArmSummary = { n: number; evidence_recall_at_8: number; answer_accuracy: number; refusal_rate: number; median_latency_ms: number; mean_cost_per_question_usd: number };
type BenchReport = { benchmark?: string; model?: string; embedding_model?: string; n_questions?: number; excluded_questions_missing_pdf?: number; summary: Record<string, ArmSummary>; results?: Record<string, unknown[]> };
type BenchData = { financebench?: BenchReport; temporal?: BenchReport };
type TabId = "ask" | "diff" | "ingest" | "bench";

async function call<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(API + path, body === undefined ? { cache: "no-store" } : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`${res.status} ${(await res.text()).slice(0, 200)}`);
  return res.json() as Promise<T>;
}

const pct = (x: number | undefined) => (x === undefined || x === null ? "—" : `${(x * 100).toFixed(1)}%`);
const usd = (x: number | undefined) => (x === undefined ? "—" : `$${x.toFixed(5)}`);
const ms = (x: number | undefined) => (x === undefined ? "—" : x >= 1000 ? `${(x / 1000).toFixed(1)} s` : `${Math.round(x)} ms`);

/* ------------------------------------------------------------------ pieces */

function Highlighted({ text }: { text: string }) {
  const parts = text.split(/(\$?\d[\d,]*\.?\d*%?)/g);
  return <>{parts.map((p, i) => (/^[$]?\d/.test(p) ? <mark key={i}>{p}</mark> : <span key={i}>{p}</span>))}</>;
}

function AnswerText({ text, onCite }: { text: string; onCite: (n: number) => void }) {
  const parts = text.split(/(\[\d+(?:,\s*\d+)*\])/g);
  return <>{parts.map((p, i) => {
    const m = p.match(/^\[(\d+(?:,\s*\d+)*)\]$/);
    if (!m) return <span key={i}>{p}</span>;
    return m[1].split(",").map((n) => (
      <button key={`${i}-${n}`} className="cite" onClick={() => onCite(Number(n.trim()))}>{n.trim()}</button>
    ));
  })}</>;
}

function Ribbon({ path, yearNote }: { path: string; yearNote?: string }) {
  const nodes = useMemo(() => {
    const out: { kind: string; value: string }[] = [];
    const re = /([A-Za-z_]+)\(([^)]*)\)|-\[:([A-Z_]+)\]->|(\d+)\s+passages?/g;
    let m: RegExpExecArray | null;
    while ((m = re.exec(path))) {
      if (m[1]) out.push({ kind: m[1], value: m[2] || "ALL" });
      else if (m[3]) out.push({ kind: m[3], value: "" });
      else if (m[4]) out.push({ kind: "PASSAGES", value: `${m[4]} candidates` });
    }
    if (!out.length) return [{ kind: "SCOPE", value: path }];
    return out;
  }, [path]);
  return (
    <div className="ribbon" aria-label="Graph traversal path">
      {nodes.map((n, i) => (
        <span key={i} style={{ display: "inline-flex", alignItems: "center" }}>
          {i > 0 && <span className="edge" aria-hidden="true" />}
          {n.value === "" ? (
            <span className="lab mono" style={{ margin: "0 6px" }}>[{n.kind}]</span>
          ) : (
            <span className={`node ${i === 0 || i === nodes.length - 1 ? "term" : ""}`}>
              <span className="k">{n.kind}</span><span className="v">{n.value}</span>
            </span>
          )}
        </span>
      ))}
      {yearNote && <span className="lab mono">· {yearNote}</span>}
    </div>
  );
}

function Proof({ c, flash }: { c: Citation; flash: boolean }) {
  return (
    <article className={`proof ${flash ? "flash" : ""}`} id={`cite-${c.index}`}>
      <header className="proof-head">
        <span className="idx">[{c.index}]</span>
        <span>{c.docName} · p.{c.pageNum}</span>
      </header>
      <div className="proof-body"><Highlighted text={c.excerpt} /></div>
      <footer className="proof-foot">VERBATIM EXTRACT · SOURCE OF RECORD</footer>
    </article>
  );
}

function CompanySelect({ companies, value, onChange, allowAll }: { companies: CompanyRow[]; value: string; onChange: (v: string) => void; allowAll?: boolean }) {
  return (
    <select className="select" value={value} onChange={(e) => onChange(e.target.value)}>
      {allowAll && <option value="">All companies</option>}
      {!allowAll && value === "" && <option value="">Select a company…</option>}
      {companies.map((c) => <option key={c.company} value={c.company}>{c.company} ({c.docs.length})</option>)}
    </select>
  );
}

/* ------------------------------------------------------------------ tab 1 */

function AskTab({ companies }: { companies: CompanyRow[] }) {
  const [company, setCompany] = useState("3M");
  const [year, setYear] = useState("");
  const [form, setForm] = useState("");
  const [question, setQuestion] = useState("What is the FY2018 capital expenditure amount (in USD millions) for 3M? Give a response by relying on the details shown in the cash flow statement.");
  const [res, setRes] = useState<QueryResp | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [flash, setFlash] = useState<number | null>(null);

  const years = useMemo(() => companies.find((c) => c.company === company)?.years ?? [], [companies, company]);

  async function run(q?: string) {
    const text = (q ?? question).trim();
    if (!text) return;
    setBusy(true); setErr(null); setRes(null);
    try {
      const r = await call<QueryResp>("/api/query", { question: text, company: company || undefined, fiscalYear: year ? Number(year) : undefined, formType: form || undefined });
      setRes(r);
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }

  function onCite(n: number) {
    setFlash(n);
    document.getElementById(`cite-${n}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
    setTimeout(() => setFlash(null), 1600);
  }

  return (
    <div className="panel">
      <p className="lede">Ask a question the way an analyst would. FilingDiff resolves the company in the graph, walks to the right filing, ranks passages, and hands back the exact pages — or says it cannot verify.</p>
      <div className="scopebar">
        <div className="field"><label className="label" htmlFor="ask-company">Company</label>
          <CompanySelect companies={companies} value={company} onChange={setCompany} allowAll /></div>
        <div className="field"><label className="label" htmlFor="ask-year">Fiscal year</label>
          <select id="ask-year" className="select" value={year} onChange={(e) => setYear(e.target.value)}>
            <option value="">Any</option>
            {years.map((y) => <option key={y} value={y}>FY{y}</option>)}
          </select></div>
        <div className="field"><label className="label" htmlFor="ask-form">Form</label>
          <select id="ask-form" className="select" value={form} onChange={(e) => setForm(e.target.value)}>
            <option value="">Any</option><option>10-K</option><option>10-Q</option><option>8-K</option><option>EARNINGS</option>
          </select></div>
        <button className="btn" onClick={() => run()} disabled={busy}>{busy ? "Traversing…" : "Traverse & verify"}</button>
      </div>
      <div className="field"><label className="label" htmlFor="ask-q">Question</label>
        <textarea id="ask-q" className="textarea" style={{ minHeight: 78, fontSize: 16 }} value={question} onChange={(e) => setQuestion(e.target.value)} /></div>
      {err && <div className="error">{err}</div>}
      {busy && <div className="card"><div className="skeleton" style={{ width: "40%" }} /><div className="skeleton" style={{ width: "85%", height: 26, marginTop: 14 }} /><div className="skeleton" style={{ width: "60%", marginTop: 14 }} /></div>}
      {res && (
        <div className="result">
          <section className={`card ${res.verified ? "green" : "amber"}`}>
            <div className="answerhead">
              <span className={`badge ${res.verified ? "verified" : "unverified"}`}>{res.verified ? "● Verified in filings" : "▲ Unverified in filings"}</span>
              <span className="eyebrow">{ms(res.latencyMs)} · {usd(res.costUsd)} · {res.citations.length} sources</span>
            </div>
            <p className={`answer ${res.verified ? "" : "unverified"}`}>
              {res.verified ? <AnswerText text={res.answer} onCite={onCite} /> : res.answer}
            </p>
            <Ribbon path={res.pathTrace} yearNote={res.yearNote} />
          </section>

          {res.resolvedFacts.length > 0 && (
            <div>
              <div className="subhead"><h2>Resolved state in HydraDB</h2><span className="count">current as-of now · supersede history kept</span></div>
              <div className="facts">{res.resolvedFacts.map((f, i) => (
                <div className="fact" key={i}><b>{f.slot}</b><span>= {String(f.value)} {f.unit || ""}</span>
                  <span className="muted mono" style={{ fontSize: 11 }}>source {f.source_doc} p.{f.source_page}</span></div>
              ))}</div>
            </div>
          )}

          {res.citations.length > 0 && (
            <div>
              <div className="subhead"><h2>Sources of record</h2><span className="count">{res.citations.length} passages · verbatim from parsed PDF pages</span></div>
              <div className="cites">{res.citations.map((c) => <Proof key={c.index} c={c} flash={flash === c.index} />)}</div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ tab 2 */

function DiffTab({ companies }: { companies: CompanyRow[] }) {
  const [company, setCompany] = useState("3M");
  const [since, setSince] = useState("2022-12-31");
  const [until, setUntil] = useState("2023-12-31");
  const [res, setRes] = useState<DiffResp | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run() {
    if (!company) return;
    setBusy(true); setErr(null); setRes(null);
    try { setRes(await call<DiffResp>("/api/diff", { company, sinceDate: since, untilDate: until })); }
    catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }

  return (
    <div className="panel">
      <p className="lede">Compare what the graph held at two points in <em>valid time</em>. A later filing that restates an earlier figure supersedes it; the old value stays quarantined, not deleted. This reads HydraDB <span className="mono">as_of</span> each date — not ingest time.</p>
      <div className="scopebar" style={{ gridTemplateColumns: "1.2fr 0.7fr 0.7fr auto" }}>
        <div className="field"><label className="label">Company</label><CompanySelect companies={companies} value={company} onChange={setCompany} /></div>
        <div className="field"><label className="label">As of (before)</label><input className="input mono" type="date" value={since} onChange={(e) => setSince(e.target.value)} /></div>
        <div className="field"><label className="label">As of (after)</label><input className="input mono" type="date" value={until} onChange={(e) => setUntil(e.target.value)} /></div>
        <button className="btn" onClick={run} disabled={busy || !company}>{busy ? "Reading…" : "Compare dates"}</button>
      </div>
      {err && <div className="error">{err}</div>}
      {busy && <div className="card"><div className="skeleton" style={{ width: "55%" }} /></div>}
      {res && (
        <>
          <div className="subhead"><h2>{res.company} · {res.since} → {res.until}</h2>
            <span className="count">{(res.stateSince as unknown[]).length} facts before · {(res.stateUntil as unknown[]).length} after</span></div>
          <div className="diffcols">
            <div className="diffcol changed"><h3>Restated · superseded</h3>
              {res.changed.length === 0 && <div className="diffitem muted">No restated facts in this window.</div>}
              {res.changed.map((c, i) => (
                <div className="diffitem" key={i}>
                  <span className="what">{c.metric} · {c.period}</span>
                  <span className="vals"><span className="old">{String(c.old.value)} {c.unit}</span><span className="arrow">→</span><span className="new">{String(c.new.value)} {c.unit}</span></span>
                  <span className="src">was {c.old.source_doc} p.{c.old.source_page} · now {c.new.source_doc} p.{c.new.source_page}</span>
                </div>))}
            </div>
            <div className="diffcol added"><h3>New facts added</h3>
              {res.added.length === 0 && <div className="diffitem muted">No new facts recorded.</div>}
              {res.added.map((a, i) => (
                <div className="diffitem" key={i}>
                  <span className="what">{a.metric} · {a.period}</span>
                  <span className="vals"><span className="new">{String(a.value)} {a.unit || ""}</span></span>
                  <span className="src">{a.source_doc || "—"} p.{a.source_page ?? "—"}</span>
                </div>))}
            </div>
            <div className="diffcol"><h3>Filings filed in window</h3>
              {res.newFilings.length === 0 && <div className="diffitem muted">No new filings between these dates.</div>}
              {res.newFilings.map((f, i) => (
                <div className="diffitem" key={i}>
                  <span className="what">{f.doc_name}</span>
                  <span><span className="pill">{f.form_type}</span> <span className="src">FY{f.fiscal_year} · {f.filing_date}</span></span>
                </div>))}
            </div>
          </div>
          <p className="notes"><span>Try the Live Ingest tab: paste a superseding guidance release dated inside this window, then compare again.</span></p>
        </>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ tab 3 */

function IngestTab({ companies, onAsk }: { companies: CompanyRow[]; onAsk: (q: string, company: string) => void }) {
  const [company, setCompany] = useState("3M");
  const [docName, setDocName] = useState("3M_2024_8K_GUIDANCE");
  const [eventTime, setEventTime] = useState("2023-10-24");
  const [text, setText] = useState("3M updates fiscal 2023 outlook: the company now expects full-year adjusted revenue of $12.4 billion, revised down from its prior guidance of $12.9 billion, reflecting softer industrial demand and ongoing litigation reserves.");
  const [metric, setMetric] = useState("revenue");
  const [period, setPeriod] = useState("FY2023");
  const [value, setValue] = useState("12400");
  const [unit, setUnit] = useState("USD_m");
  const [res, setRes] = useState<IngestResp | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run() {
    setBusy(true); setErr(null); setRes(null);
    try {
      const r = await call<IngestResp>("/api/ingest", { company, docName, eventTime, text,
        ...(metric && value ? { metric, period, value: Number(value), unit } : {}) });
      setRes(r);
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }

  return (
    <div className="panel">
      <p className="lede">Paste a new filing, earnings release or guidance update. SelfGraph turns it into graph facts with a filing-date event time; a newer value for the same metric and period supersedes the old one — no retraining, no re-index.</p>
      <div className="scopebar" style={{ gridTemplateColumns: "1.1fr 1fr 0.6fr" }}>
        <div className="field"><label className="label">Company</label><CompanySelect companies={companies} value={company} onChange={setCompany} /></div>
        <div className="field"><label className="label">Document label</label><input className="input mono" value={docName} onChange={(e) => setDocName(e.target.value)} /></div>
        <div className="field"><label className="label">Filing date (event time)</label><input className="input mono" type="date" value={eventTime} onChange={(e) => setEventTime(e.target.value)} /></div>
      </div>
      <div className="field"><label className="label">Filing text</label><textarea className="textarea" value={text} onChange={(e) => setText(e.target.value)} /></div>
      <div className="scopebar" style={{ gridTemplateColumns: "1fr 0.7fr 0.7fr 0.7fr auto" }}>
        <div className="field"><label className="label">Metric (optional — blank = auto-extract)</label><input className="input mono" value={metric} onChange={(e) => setMetric(e.target.value)} /></div>
        <div className="field"><label className="label">Period</label><input className="input mono" value={period} onChange={(e) => setPeriod(e.target.value)} /></div>
        <div className="field"><label className="label">Value</label><input className="input mono" value={value} onChange={(e) => setValue(e.target.value)} /></div>
        <div className="field"><label className="label">Unit</label><input className="input mono" value={unit} onChange={(e) => setUnit(e.target.value)} /></div>
        <button className="btn" onClick={run} disabled={busy || !company || !text.trim()}>{busy ? "Writing to graph…" : "Ingest & supersede"}</button>
      </div>
      {err && <div className="error">{err}</div>}
      {busy && <div className="card"><div className="skeleton" style={{ width: "45%" }} /></div>}
      {res && (
        <section className="card green">
          <div className="answerhead">
            <span className="badge verified">● Ingested into HydraDB</span>
            <span className="eyebrow">{res.relationsWritten} relations written</span>
          </div>
          <p className="answer" style={{ fontSize: 22 }}>{res.company} · {res.filing} · filed {res.eventTime}</p>
          {res.factsExtracted.length === 0 && <p className="muted">No numeric metric was extracted from this text — the passage and filing were still linked into the graph.</p>}
          <div className="facts">{res.factsExtracted.map((f, i) => (
            <div className="fact" key={i}><b>{f.metric} · {f.period}</b><span>= {f.value}</span><span className="muted mono" style={{ fontSize: 11 }}>now the current value; prior value kept as history</span></div>
          ))}</div>
          {res.factsExtracted[0] && (
            <div style={{ marginTop: 14 }}>
              <button className="btn ghost small" onClick={() => {
                const f = res.factsExtracted[0];
                onAsk(`What is ${res.company}'s ${f.metric} for ${f.period}?`, res.company);
              }}>Verify the new truth in Ask & Verify →</button>
            </div>
          )}
        </section>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ tab 4 */

const ARM_LABEL: Record<string, { name: string; sub: string }> = {
  arm1_vector_flat: { name: "Vector RAG — flat", sub: "dense top-8 over all 32k chunks" },
  arm2_vector_filtered: { name: "Vector RAG + same scope filter", sub: "dense top-8, company/year/form metadata WHERE" },
  arm3_filingdiff_graph: { name: "FilingDiff — HydraDB traversal", sub: "Company→Filing→Passage graph scope · hybrid rank · resolved facts" },
  arm4_ablate_graph: { name: "Ablated graph", sub: "same hybrid ranker, scope edges removed" },
  arm2b_filtered_hybrid: { name: "Diagnostic — filtered hybrid", sub: "metadata filter + same hybrid ranker" },
};

function ArmTable({ summary, highlight }: { summary: Record<string, ArmSummary>; highlight: string[] }) {
  const order = ["arm2_vector_filtered", "arm3_filingdiff_graph", "arm1_vector_flat", "arm4_ablate_graph", "arm2b_filtered_hybrid"];
  const keys = [...order.filter((k) => summary[k]), ...Object.keys(summary).filter((k) => !order.includes(k))];
  const best = Math.max(...keys.map((k) => summary[k].answer_accuracy), 0.0001);
  return (
    <div className="tablewrap"><table className="bench">
      <thead><tr><th>Arm</th><th>Answer accuracy</th><th className="num">Recall@8</th><th className="num">Refusal rate</th><th className="num">Median latency</th><th className="num">$/question</th><th className="num">n</th></tr></thead>
      <tbody>{keys.map((k) => {
        const s = summary[k]; const l = ARM_LABEL[k] || { name: k, sub: "" };
        return (
          <tr key={k} className={highlight.includes(k) ? "ours" : ""}>
            <td className="arm">{l.name}<small>{l.sub}</small></td>
            <td><span className="mono" style={{ fontWeight: 500 }}>{pct(s.answer_accuracy)}</span>
              <div className="bar"><span style={{ width: `${Math.max(2, (s.answer_accuracy / best) * 100)}%` }} /></div></td>
            <td className="num">{pct(s.evidence_recall_at_8)}</td>
            <td className="num">{pct(s.refusal_rate)}</td>
            <td className="num">{ms(s.median_latency_ms)}</td>
            <td className="num">{usd(s.mean_cost_per_question_usd)}</td>
            <td className="num">{s.n}</td>
          </tr>);
      })}</tbody>
    </table></div>
  );
}

function BenchTab() {
  const [data, setData] = useState<BenchData | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { call<BenchData>("/api/benchmark").then(setData).catch((e) => setErr(String(e))); }, []);
  if (err) return <div className="error">{err}</div>;
  if (!data) return <div className="card"><div className="skeleton" style={{ width: "50%" }} /></div>;
  const fb = data.financebench; const tp = data.temporal;
  return (
    <div className="panel">
      <p className="lede">Every number below is read from <span className="mono">results/eval_report.json</span>, produced by <span className="mono">make eval</span>. Same chunks, same pages, same model, same prompt across arms.</p>
      {!fb && !tp && <div className="card"><p className="muted" style={{ margin: 0 }}>No evaluation report yet. Run <span className="mono">make eval</span> to populate it.</p></div>}
      {fb && (
        <>
          <div className="subhead"><h2>Benchmark A · FinanceBench open-source 150</h2>
            <span className="count">{fb.n_questions} questions scored · {fb.excluded_questions_missing_pdf ?? 0} excluded (PDF unavailable) · {fb.model} · {fb.embedding_model}</span></div>
          <ArmTable summary={fb.summary} highlight={["arm3_filingdiff_graph"]} />
          <div className="notes">
            <span>Headline comparison is <b>arm 3 vs arm 2</b> — filtered vector RAG is the baseline that already gets the metadata filter. <b>arm 4</b> removes the graph scope edges from arm 3&apos;s own pipeline.</span>
            <span>Cost uses published {fb.model} off-peak token prices (${(fb as BenchReport & { price_assumption_usd_per_m?: { input: number; output: number } }).price_assumption_usd_per_m?.input ?? "—"}/M in, ${(fb as BenchReport & { price_assumption_usd_per_m?: { input: number; output: number } }).price_assumption_usd_per_m?.output ?? "—"}/M out).</span>
          </div>
        </>
      )}
      {tp && (
        <>
          <div className="subhead"><h2>Benchmark B · Temporal supersession suite</h2>
            <span className="count">{tp.n_questions} constructed questions · restatements & superseded guidance across filings</span></div>
          <ArmTable summary={tp.summary} highlight={["arm3_filingdiff_graph"]} />
          <div className="notes"><span>Vector retrieval has no notion of which value is current; the graph resolves the latest non-superseded fact as of the asked date.</span></div>
        </>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ shell */

export default function Page() {
  const [tab, setTab] = useState<TabId>("ask");
  const [companies, setCompanies] = useState<CompanyRow[]>([]);
  const [health, setHealth] = useState<{ ok: boolean; passages: number; model: string } | null>(null);
  const [apiErr, setApiErr] = useState<string | null>(null);

  useEffect(() => {
    call<{ companies: CompanyRow[] }>("/api/companies").then((r) => setCompanies(r.companies)).catch((e) => setApiErr(String(e)));
    call<{ ok: boolean; passages: number; model: string }>("/api/health").then(setHealth).catch(() => {});
  }, []);

  const nav: { id: TabId; glyph: string; label: string; title: string }[] = [
    { id: "ask", glyph: "Q", label: "Ask & Verify", title: "Ask a filing." },
    { id: "diff", glyph: "Δ", label: "Filing Diff", title: "What changed between filings." },
    { id: "ingest", glyph: "+", label: "Live Ingest", title: "Teach the graph a new truth." },
    { id: "bench", glyph: "=", label: "Benchmark", title: "The proof, rerunnable." },
  ];
  const current = nav.find((n) => n.id === tab)!;
  const askRef = useRef<{ q: string; c: string } | null>(null);

  const onAsk = useCallback((q: string, c: string) => { askRef.current = { q, c }; setTab("ask"); }, []);

  return (
    <div className="layout">
      <aside className="rail">
        <div className="brand">
          <div className="word">Filing<em>Diff</em></div>
          <div className="sub">SEC filings · on the record</div>
        </div>
        <nav className="nav" aria-label="Sections">
          {nav.map((n) => (
            <button key={n.id} className={`navitem ${tab === n.id ? "on" : ""}`} onClick={() => setTab(n.id)} aria-current={tab === n.id ? "page" : undefined}>
              <span className="navglyph">{n.glyph}</span>{n.label}
            </button>
          ))}
        </nav>
        <div className="railfoot">
          <div className="statusrow"><span className={`dot ${health ? "" : "off"}`} />HYDRADB · bolt :7687</div>
          <div className="statusrow"><span className={`dot ${health ? "" : "off"}`} />NEON · {health ? health.passages.toLocaleString() : "—"} passages</div>
          <div>{health?.model ? `MODEL · ${health.model}` : "MODEL · —"}</div>
        </div>
      </aside>

      <main className="main">
        <header className="masthead">
          <div>
            <div className="eyebrow" style={{ marginBottom: 6 }}>Prove It · HydraDB Hackathon</div>
            <h1>{current.title}</h1>
          </div>
          <div className="meta">HYDRADB + SELFGRAPH<br />TEMPORALLY VERSIONED<br />EVIDENCE FIRST</div>
        </header>
        {apiErr && <div className="error" style={{ marginBottom: 16 }}>API unreachable at {API}: {apiErr}. Start it with <span className="mono">make api</span>.</div>}
        {tab === "ask" && <AskTab companies={companies} key={askRef.current?.q ?? "ask"} />}
        {tab === "diff" && <DiffTab companies={companies} />}
        {tab === "ingest" && <IngestTab companies={companies} onAsk={onAsk} />}
        {tab === "bench" && <BenchTab />}
      </main>
    </div>
  );
}
