"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

const API = process.env.NEXT_PUBLIC_API_BASE ?? "";

type CompanyRow = { company: string; passages: number; docs: string[]; years: number[]; forms: string[] };
type Citation = { index: number; docName: string; pageNum: number; excerpt: string; url?: string | null };
type ResolvedFact = {
  slot: string; value: unknown; unit?: string; source_doc?: string; source_page?: number;
  metric?: string; period?: string; url?: string | null; filing_date?: string; superseded?: unknown;
};
type QueryResp = {
  answer: string; verified: boolean; pathTrace: string; scope?: string; yearNote?: string;
  citations: Citation[]; resolvedFacts: ResolvedFact[];
  latencyMs: number; costUsd: number; tokens: { prompt: number; completion: number }; asOf?: string | null;
  mismatch?: { questionCompanies: string[]; questionYears: number[]; questionForms?: string[]; filterCompany?: string; filterYear?: number; filterForm?: string } | null;
};
type DiffFact = { value: unknown; unit?: string; metric?: string; source_doc?: string; source_page?: number; filing_date?: string; url?: string | null };
type DiffResp = {
  company: string; since: string; until: string;
  changed: { slot: string; metric: string; period: string; unit: string; old: DiffFact; new: DiffFact }[];
  added: { name: string; metric: string; period: string; value: unknown; unit?: string; source_doc?: string; source_page?: number; url?: string | null }[];
  removed: { name: string; metric: string; period: string; value: unknown }[];
  newFilings: { doc_name: string; fiscal_year: number; form_type: string; filing_date: string }[];
  stateSince: unknown[]; stateUntil: unknown[];
};
type IngestResp = { status: string; company: string; filing: string; eventTime: string; factsExtracted: { metric: string; period: string; value: number; unit?: string; slot: string }[]; relationsWritten: number };
type ArmSummary = { n: number; evidence_recall_at_8: number; answer_accuracy: number; refusal_rate: number; median_latency_ms: number; mean_cost_per_question_usd: number };
type BenchRec = {
  qid: string; question: string; gold: string; pred: string; correct: boolean; refused: boolean; hit?: boolean;
  latency_ms: number; cost_usd: number; retrieved?: [string, number][]; family?: string; path?: string | null;
  meta?: { path?: string; facts?: unknown[] } | null;
};
type BenchReport = { benchmark?: string; model?: string; embedding_model?: string; n_questions?: number; excluded_questions_missing_pdf?: number; summary: Record<string, ArmSummary>; results?: Record<string, BenchRec[]> };
type BenchData = { financebench?: BenchReport; temporal?: BenchReport };
type TabId = "ask" | "diff" | "ingest" | "bench";

async function call<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(API + path, body === undefined ? { cache: "no-store" } : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const j = await res.json();
      if (j && j.detail) msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch { /* keep status text */ }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

function friendlyErr(e: unknown): string {
  const m = e instanceof Error ? e.message : String(e);
  if (/failed to fetch|networkerror|load failed|fetch failed|network request failed/i.test(m)) {
    return "We couldn’t reach the service just now. It may be waking up — try again in a few seconds.";
  }
  if (/^(500|502|503|504)\b|internal server error|bad gateway|service unavailable|gateway time-?out/i.test(m)) {
    return "The service is restarting or briefly unavailable. Try again in a few seconds.";
  }
  return m;
}

const pct = (x: number | undefined) => (x === undefined || x === null ? "—" : `${(x * 100).toFixed(1)}%`);
const usd = (x: number | undefined) => (x === undefined ? "—" : `$${x.toFixed(5)}`);
const ms = (x: number | undefined) => (x === undefined ? "—" : x >= 1000 ? `${(x / 1000).toFixed(1)} s` : `${Math.round(x)} ms`);

/* ------------------------------------------------------------------ pieces */

const METRIC_LABEL: Record<string, string> = {
  revenue: "Revenue", net_income: "Net income", cost_of_sales: "Cost of sales", operating_income: "Operating income",
  diluted_eps: "Diluted EPS", cash_and_equivalents: "Cash and cash equivalents", gross_profit: "Gross profit",
  total_assets: "Total assets", accounts_receivable: "Accounts receivable", cash_from_operations: "Cash from operations",
  long_term_debt: "Long-term debt", inventory: "Inventory", rnd_expense: "R&D expense", diluted_shares: "Diluted shares",
  capex: "Capital expenditure", total_liabilities: "Total liabilities",
};

function metricLabel(metric?: string): string {
  if (!metric) return "Figure";
  return METRIC_LABEL[metric] ?? metric.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

function fmtNum(n: number): string {
  const abs = Math.abs(n);
  const max = abs < 10 && !Number.isInteger(n) ? 2 : 1;
  return n.toLocaleString("en-US", { maximumFractionDigits: max });
}

/** Money and units from the graph, written the way an analyst reads them: $18,365 million, $8.89, 15.2%. */
function factValue(value: unknown, unit?: string, metric?: string): string {
  const n = typeof value === "number" ? value : Number(String(value).replace(/,/g, ""));
  if (!Number.isFinite(n)) return `${String(value)}${unit ? ` ${unit}` : ""}`;
  if (unit === "USD_m") {
    if (metric === "diluted_shares") return `${fmtNum(n)} million shares`;
    return `$${fmtNum(n)} million`;
  }
  if (unit === "USD") {
    if (metric === "diluted_eps" || !Number.isInteger(n)) return `$${n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    return `$${fmtNum(n)}`;
  }
  if (unit === "%" || unit === "percent") return `${fmtNum(n)}%`;
  return `${fmtNum(n)}${unit ? ` ${unit}` : ""}`;
}

function factTitle(f: ResolvedFact): string {
  if (!f.metric) return f.slot;
  return `${metricLabel(f.metric)}${f.period ? ` · ${f.period}` : ""}`;
}

/* ---- pinpoint the relevant figures inside a filing excerpt ---- */
const NUM_TOKEN_RE = /\$?\d[\d,]*(?:\.\d+)?%?/g;

function normNum(raw: string): string {
  const s = raw.replace(/[$,%()]/g, "");
  return s.endsWith(".") ? s.slice(0, -1) : s;
}

function valueNorms(v: unknown): string[] {
  const n = typeof v === "number" ? v : Number(String(v).replace(/,/g, ""));
  if (!Number.isFinite(n)) return [];
  const out = new Set<string>();
  out.add(normNum(String(n)));
  out.add(normNum(n.toLocaleString("en-US", { maximumFractionDigits: 2 })));
  return [...out];
}

function answerNorms(answer: string): string[] {
  const clean = answer.replace(/\[\d+(?:,\s*\d+)*\]/g, " ");
  const out: string[] = [];
  for (const m of clean.matchAll(NUM_TOKEN_RE)) {
    const raw = m[0];
    const norm = normNum(raw);
    if (!norm) continue;
    if (/^(19|20)\d{2}$/.test(norm)) continue; // years (FY2017) are not the answer figure
    if (norm.replace(".", "").length < 3 && !raw.includes(".") && !raw.includes("%")) continue;
    out.push(norm);
  }
  return out;
}

type FocusResult = { text: string; norms: Set<string>; matched: boolean };

function focusExcerpt(excerpt: string, keyNorms: string[], extraNorms: string[]): FocusResult {
  const keys = new Set(keyNorms.filter(Boolean));
  const all = new Set([...keyNorms, ...extraNorms].filter(Boolean));
  const tokens = [...excerpt.matchAll(NUM_TOKEN_RE)].map((m) => ({
    norm: normNum(m[0]), start: m.index ?? 0, end: (m.index ?? 0) + m[0].length,
  }));
  // Prefer the resolved figure; fall back to any figure named in the answer.
  let anchor = tokens.find((t) => keys.has(t.norm));
  if (!anchor) anchor = tokens.find((t) => all.has(t.norm));
  if (!anchor) {
    const end = Math.min(excerpt.length, 420);
    return { text: excerpt.slice(0, end).trim() + (end < excerpt.length ? " …" : ""), norms: new Set(), matched: false };
  }
  let start = Math.max(0, anchor.start - 170);
  let end = Math.min(excerpt.length, anchor.end + 220);
  for (const t of tokens) {
    if (!all.has(t.norm)) continue;
    if (t.end <= anchor.start && t.start >= start - 40) start = Math.max(0, Math.min(start, t.start - 30));
    if (t.start >= anchor.end && t.end <= end + 40) end = Math.min(excerpt.length, Math.max(end, t.end + 30));
  }
  if (start > 0) {
    const sp = excerpt.indexOf(" ", start);
    if (sp !== -1 && sp < anchor.start) start = sp + 1;
  }
  if (end < excerpt.length) {
    const sp = excerpt.lastIndexOf(" ", end);
    if (sp !== -1 && sp > anchor.end) end = sp;
  }
  const norms = new Set(tokens.filter((t) => all.has(t.norm) && t.start >= start && t.end <= end).map((t) => t.norm));
  const text = (start > 0 ? "… " : "") + excerpt.slice(start, end).trim() + (end < excerpt.length ? " …" : "");
  return { text, norms, matched: true };
}

function FocusedText({ text, norms }: { text: string; norms: Set<string> }) {
  if (norms.size === 0) return <>{text}</>;
  const out: ReactNode[] = [];
  let last = 0;
  let k = 0;
  for (const m of text.matchAll(NUM_TOKEN_RE)) {
    const idx = m.index ?? 0;
    if (idx > last) out.push(text.slice(last, idx));
    const raw = m[0];
    out.push(norms.has(normNum(raw)) ? <mark key={k++}>{raw}</mark> : raw);
    last = idx + raw.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return <>{out}</>;
}

function AnswerText({ text, onCite }: { text: string; onCite: (n: number) => void }) {
  const parts = text.split(/(\[\d+(?:,\s*\d+)*\])/g);
  return <>{parts.map((p, i) => {
    const m = p.match(/^\[(\d+(?:,\s*\d+)*)\]$/);
    if (!m) return <span key={i}>{p}</span>;
    return m[1].split(",").map((n) => (
      <button key={`${i}-${n}`} className="cite" onClick={() => onCite(Number(n.trim()))} aria-label={`See source ${n.trim()}`}>{n.trim()}</button>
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

function Proof({ c, flash, keyNorms, extraNorms }: { c: Citation; flash: boolean; keyNorms: string[]; extraNorms: string[] }) {
  const focus = useMemo(() => focusExcerpt(c.excerpt, keyNorms, extraNorms), [c.excerpt, keyNorms, extraNorms]);
  return (
    <article className={`proof ${flash ? "flash" : ""}`} id={`cite-${c.index}`}>
      <header className="proof-head">
        <span><span className="idx">[{c.index}]</span> {c.docName} · p.{c.pageNum}</span>
        {c.url && <a className="doclink" href={c.url} target="_blank" rel="noreferrer">Open filing page ↗</a>}
      </header>
      <div className="proof-body"><FocusedText text={focus.text} norms={focus.norms} /></div>
      <footer className="proof-foot">{focus.matched ? "EXACT TEXT AROUND THE ANSWER" : "EXACT TEXT FROM THE FILING"} · {c.docName} p.{c.pageNum}</footer>
    </article>
  );
}

function CompanySelect({ companies, value, onChange, allowAll, id }: { companies: CompanyRow[]; value: string; onChange: (v: string) => void; allowAll?: boolean; id?: string }) {
  return (
    <select id={id} className="select" value={value} onChange={(e) => onChange(e.target.value)}>
      {allowAll && <option value="">All companies</option>}
      {!allowAll && value === "" && <option value="">Select a company…</option>}
      {companies.map((c) => <option key={c.company} value={c.company}>{c.company} ({c.docs.length})</option>)}
    </select>
  );
}

/* ------------------------------------------------------------------ tab 1 */

const EXAMPLES = [
  { company: "3M", label: "FY2018 capital expenditure", q: "What is the FY2018 capital expenditure amount (in USD millions) for 3M? Give a response to the question by relying on the details shown in the cash flow statement." },
  { company: "Amazon", label: "current cash from operations, FY2017", q: "What is Amazon's most recently reported cash from operations for FY2017?" },
  { company: "Coca-Cola", label: "FY2022 revenue", q: "What was Coca-Cola's revenue for FY2022?" },
];

function AskTab({ companies, initialQuestion, initialCompany, autoRun }: { companies: CompanyRow[]; initialQuestion?: string; initialCompany?: string; autoRun?: boolean }) {
  const [company, setCompany] = useState(initialCompany ?? "3M");
  const [year, setYear] = useState("");
  const [form, setForm] = useState("");
  const [question, setQuestion] = useState(initialQuestion ?? EXAMPLES[0].q);
  const [res, setRes] = useState<QueryResp | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [flash, setFlash] = useState<number | null>(null);
  const seq = useRef(0);

  const years = useMemo(() => companies.find((c) => c.company === company)?.years ?? [], [companies, company]);
  const mentionedCompany = useMemo(() => {
    const ql = question.toLowerCase();
    const hit = companies
      .filter((c) => c.company && ql.includes(c.company.toLowerCase()))
      .sort((a, b) => b.company.length - a.company.length)[0];
    return hit ? hit.company : null;
  }, [question, companies]);
  const filterClash = !!(company && mentionedCompany && company !== mentionedCompany);

  const cited = useMemo(() => {
    const set = new Set<number>();
    for (const m of (res?.answer ?? "").matchAll(/\[(\d+(?:,\s*\d+)*)\]/g)) {
      m[1].split(",").forEach((n) => set.add(Number(n.trim())));
    }
    return set;
  }, [res?.answer]);
  const primary = useMemo(() => {
    if (!res) return [];
    const picked = res.citations.filter((c) => cited.has(c.index));
    return picked.length ? picked : res.citations.slice(0, 1);
  }, [res, cited]);
  const others = useMemo(() => {
    if (!res) return [];
    const ids = new Set(primary.map((c) => c.index));
    return res.citations.filter((c) => !ids.has(c.index));
  }, [res, primary]);
  const keyNorms = useMemo(() => (res?.resolvedFacts ?? []).flatMap((f) => valueNorms(f.value)), [res]);
  const extraNorms = useMemo(() => answerNorms(res?.verified ? (res?.answer ?? "") : ""), [res]);

  useEffect(() => {
    if (autoRun && initialQuestion) run(initialQuestion, initialCompany ?? "", "", "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function run(q?: string, companyOverride?: string, yearOverride?: string, formOverride?: string) {
    const text = (q ?? question).trim();
    if (!text) { seq.current++; setBusy(false); setErr("Type a question first."); setRes(null); return; }
    const useCompany = companyOverride ?? company;
    const useYear = yearOverride ?? year;
    const useForm = formOverride ?? form;
    const my = ++seq.current; // only the newest request may update the screen
    setBusy(true); setErr(null); setRes(null);
    try {
      const r = await call<QueryResp>("/api/query", {
        question: text,
        company: useCompany || undefined,
        fiscalYear: useYear ? Number(useYear) : undefined,
        formType: useForm || undefined,
      });
      if (my !== seq.current) return;
      setRes(r);
      setTimeout(() => document.querySelector(".result")?.scrollIntoView({ behavior: "smooth", block: "start" }), 60);
    } catch (e) { if (my === seq.current) setErr(e instanceof Error ? e.message : String(e)); }
    finally { if (my === seq.current) setBusy(false); }
  }

  function onCite(n: number) {
    setFlash(n);
    document.getElementById(`cite-${n}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
    setTimeout(() => setFlash(null), 1600);
  }

  return (
    <div className="panel">
      <p className="lede">Ask in your own words. FilingDiff finds the company, walks to the right filing, and shows the number with the page it came from. If the filings don’t support an answer, it says so instead of guessing.</p>
      <div>
        <div className="subhead"><h2>Try one of these</h2><span className="count">one click</span></div>
        <div className="examples">
          {EXAMPLES.map((ex) => (
            <button key={ex.label} className="example" disabled={busy} onClick={() => { setCompany(ex.company); setYear(""); setForm(""); setQuestion(ex.q); run(ex.q, ex.company, "", ""); }}>
              <span className="e-company">{ex.company}</span>{ex.label}
            </button>
          ))}
        </div>
      </div>
      <div className="scopebar">
        <div className="field"><label className="label" htmlFor="ask-company">Company</label>
          <CompanySelect id="ask-company" companies={companies} value={company} onChange={(v) => { setCompany(v); setYear(""); }} allowAll /></div>
        <div className="field"><label className="label" htmlFor="ask-year">Fiscal year</label>
          <select id="ask-year" className="select" value={year} onChange={(e) => setYear(e.target.value)}>
            <option value="">Any</option>
            {years.map((y) => <option key={y} value={y}>FY{y}</option>)}
          </select></div>
        <div className="field"><label className="label" htmlFor="ask-form">Filing type</label>
          <select id="ask-form" className="select" value={form} onChange={(e) => setForm(e.target.value)}>
            <option value="">Any</option><option>10-K</option><option>10-Q</option><option>8-K</option><option>EARNINGS</option>
          </select></div>
        <button className="btn" onClick={() => run()} disabled={busy}>{busy ? "Looking…" : "Find the answer"}</button>
      </div>
      <div className="field"><label className="label" htmlFor="ask-q">Your question</label>
        <textarea id="ask-q" className="textarea" style={{ minHeight: 78, fontSize: 16 }} value={question} onChange={(e) => setQuestion(e.target.value)} /></div>
      {filterClash && (
        <div className="notice">
          Your question is about <b>{mentionedCompany}</b>, but the Company filter is set to <b>{company}</b> — the filter is what gets searched.{" "}
          <button className="linkbtn" onClick={() => { setCompany(mentionedCompany!); setYear(""); setForm(""); }}>Switch to {mentionedCompany}</button>
        </div>
      )}
      {err && <div className="error">{friendlyErr(err)}<br /><button className="btn ghost small" style={{ marginTop: 8 }} onClick={() => run()}>Try again</button></div>}
      {busy && <div className="card"><div className="skeleton" style={{ width: "40%" }} /><div className="skeleton" style={{ width: "85%", height: 26, marginTop: 14 }} /><div className="skeleton" style={{ width: "60%", marginTop: 14 }} /></div>}
      {res && (
        <div className="result">
          {res.mismatch && (
            <div className="notice">
              <b>Heads-up:</b> your question mentions {res.mismatch.questionCompanies.join(", ")}
              {res.mismatch.questionYears?.length ? ` · FY${res.mismatch.questionYears.join(", FY")}` : ""}, but the filters were set to{" "}
              {res.mismatch.filterCompany || "any company"}{res.mismatch.filterYear ? ` · FY${res.mismatch.filterYear}` : ""}. I searched the filters
              {res.verified ? "." : " — that’s why nothing answered it."}{" "}
              {res.mismatch.questionCompanies[0] && (
                <button className="linkbtn" onClick={() => {
                  const mm = res.mismatch!;
                  const c = mm.questionCompanies[0];
                  const y = mm.questionYears?.[0] ? String(mm.questionYears[0]) : "";
                  setCompany(c); setYear(y); setForm("");
                  run(question, c, y, "");
                }}>Search {res.mismatch.questionCompanies[0]}{res.mismatch.questionYears?.[0] ? ` · FY${res.mismatch.questionYears[0]}` : ""} instead</button>
              )}
            </div>
          )}
          <section className={`card ${res.verified ? "green" : "amber"}`}>
            <div className="answerhead">
              <span className={`badge ${res.verified ? "verified" : "unverified"}`}>{res.verified ? "● Checked in the filings" : "▲ Not in these filings"}</span>
              <span className="eyebrow">{ms(res.latencyMs)} · {usd(res.costUsd)} · {res.citations.length} pages checked</span>
            </div>
            <p className={`answer ${res.verified ? "" : "unverified"}`}>
              {res.verified ? <AnswerText text={res.answer} onCite={onCite} /> : "The filings we searched don’t contain enough evidence to answer this. Try another question, or widen the company / year."}
            </p>
            {res.verified && primary[0] && (
              <div className="answersrc">
                <span>Source: <b>{primary[0].docName}</b>, p.{primary[0].pageNum}</span>
                <button className="linkbtn" onClick={() => onCite(primary[0].index)}>See excerpt below ↓</button>
                {primary[0].url && <a className="doclink" href={primary[0].url} target="_blank" rel="noreferrer">Open filing page ↗</a>}
              </div>
            )}
            {res.pathTrace && (
              <details className="pathbox">
                <summary>How FilingDiff found this (graph path)</summary>
                <Ribbon path={res.pathTrace} yearNote={res.yearNote} />
              </details>
            )}
          </section>

          {res.verified && res.resolvedFacts.length > 0 && (
            <div>
              <div className="subhead"><h2>Figure used in this answer</h2><span className="count">{res.asOf ? `as originally reported · as of ${res.asOf}` : "current value · older filings kept as history"}</span></div>
              <div className="facts">{res.resolvedFacts.map((f, i) => (
                <div className="factcard" key={i}>
                  <div className="factcard-top">
                    <span className="factname">{factTitle(f)}</span>
                    <span className="facttag">{res.asOf ? "As originally reported" : "Current value"}</span>
                  </div>
                  <div className="factvalue">{factValue(f.value, f.unit, f.metric)}</div>
                  <div className="factmeta">
                    <span>Source: {f.source_doc || "—"}, p.{f.source_page ?? "—"}</span>
                    {f.url && <a className="doclink" href={f.url} target="_blank" rel="noreferrer">Open filing page ↗</a>}
                  </div>
                </div>
              ))}</div>
            </div>
          )}

          {res.verified && primary.length > 0 && (
            <div>
              <div className="subhead"><h2>Sources for this answer</h2><span className="count">{primary.length} cited · {res.citations.length} pages retrieved</span></div>
              <div className="cites primary">{primary.map((c) => <Proof key={c.index} c={c} flash={flash === c.index} keyNorms={keyNorms} extraNorms={extraNorms} />)}</div>
              {others.length > 0 && (
                <details className="othsrc">
                  <summary>Other pages FilingDiff looked at ({others.length})</summary>
                  <div className="cites" style={{ marginTop: 10 }}>{others.map((c) => <Proof key={c.index} c={c} flash={flash === c.index} keyNorms={keyNorms} extraNorms={extraNorms} />)}</div>
                </details>
              )}
            </div>
          )}

          {!res.verified && res.citations.length > 0 && (
            <details className="othsrc">
              <summary>Pages FilingDiff checked ({res.citations.length})</summary>
              <div className="cites" style={{ marginTop: 10 }}>{res.citations.map((c) => <Proof key={c.index} c={c} flash={flash === c.index} keyNorms={keyNorms} extraNorms={extraNorms} />)}</div>
            </details>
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
      <p className="lede">See what a company changed between two dates. When a later filing restates a number, the old value is retired — not deleted — so you can compare what was said then with what is said now.</p>
      <p className="hint">Try <b>Amazon</b>, 2019-01-01 → 2021-01-01: its FY2017 cash from operations was restated from $18,434M to $18,365M.</p>
      <div className="scopebar diff">
        <div className="field"><label className="label" htmlFor="diff-company">Company</label><CompanySelect id="diff-company" companies={companies} value={company} onChange={setCompany} /></div>
        <div className="field"><label className="label" htmlFor="diff-since">Before</label><input id="diff-since" className="input mono" type="date" value={since} onChange={(e) => setSince(e.target.value)} /></div>
        <div className="field"><label className="label" htmlFor="diff-until">After</label><input id="diff-until" className="input mono" type="date" value={until} onChange={(e) => setUntil(e.target.value)} /></div>
        <button className="btn" onClick={run} disabled={busy || !company}>{busy ? "Reading…" : "See what changed"}</button>
      </div>
      {err && <div className="error">{friendlyErr(err)}</div>}
      {busy && <div className="card"><div className="skeleton" style={{ width: "55%" }} /></div>}
      {res && (
        <>
          <div className="subhead"><h2>{res.company} · {res.since} → {res.until}</h2>
            <span className="count">{(res.stateSince as unknown[]).length} facts before · {(res.stateUntil as unknown[]).length} after</span></div>
          <div className="diffcols">
            <div className="diffcol changed"><h3>Changed or restated</h3>
              {res.changed.length === 0 && <div className="diffitem muted">Nothing was restated in this window.</div>}
              {res.changed.map((c, i) => (
                <div className="diffitem" key={i}>
                  <span className="what">{metricLabel(c.metric)} · {c.period}</span>
                  <span className="vals"><span className="old">{factValue(c.old.value, c.unit, c.metric)}</span><span className="arrow">→</span><span className="new">{factValue(c.new.value, c.unit, c.metric)}</span></span>
                  <span className="src">was {c.old.source_doc} p.{c.old.source_page}{c.old.url && <> · <a className="doclink" href={c.old.url} target="_blank" rel="noreferrer">open page ↗</a></>} · now {c.new.source_doc} p.{c.new.source_page}{c.new.url && <> · <a className="doclink" href={c.new.url} target="_blank" rel="noreferrer">open page ↗</a></>}</span>
                </div>))}
            </div>
            <div className="diffcol added"><h3>New facts</h3>
              {res.added.length === 0 && <div className="diffitem muted">No new facts in this window.</div>}
              {res.added.map((a, i) => (
                <div className="diffitem" key={i}>
                  <span className="what">{metricLabel(a.metric)} · {a.period}</span>
                  <span className="vals"><span className="new">{factValue(a.value, a.unit, a.metric)}</span></span>
                  <span className="src">{a.source_doc || "—"} p.{a.source_page ?? "—"}{a.url && <> · <a className="doclink" href={a.url} target="_blank" rel="noreferrer">open page ↗</a></>}</span>
                </div>))}
            </div>
            <div className="diffcol"><h3>New filings</h3>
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
  const defaultDoc = (name: string) => `${name.replace(/[^a-z0-9]+/gi, "_").replace(/^_+|_+$/g, "").toUpperCase()}_2024_8K_GUIDANCE`;
  const [company, setCompany] = useState("3M");
  const [docName, setDocName] = useState("3M_2024_8K_GUIDANCE");
  const [docTouched, setDocTouched] = useState(false);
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
    if (!text.trim()) { setErr("Add some filing text first."); return; }
    if (metric.trim() && !value.trim()) { setErr("Add a value for the measure, or clear the Measure field to let FilingDiff extract figures from the text."); return; }
    if (!metric.trim() && value.trim()) { setErr("Add a measure name, or clear Value to auto-extract figures from the text."); return; }
    if (value.trim() && !Number.isFinite(Number(value))) { setErr("Value must be a number."); return; }
    setBusy(true); setErr(null); setRes(null);
    try {
      const r = await call<IngestResp>("/api/ingest", { company, docName, eventTime, text,
        ...(metric.trim() && value.trim() ? { metric: metric.trim(), period: period.trim(), value: Number(value), unit } : {}) });
      setRes(r);
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }

  return (
    <div className="panel">
      <p className="lede">Paste a new filing, earnings release or guidance update. It is added to the graph with its filing date; a newer value for the same measure replaces the old one, and the old value stays as history.</p>
      <div className="scopebar ingest">
        <div className="field"><label className="label" htmlFor="ingest-company">Company</label><CompanySelect id="ingest-company" companies={companies} value={company} onChange={(v) => { setCompany(v); if (!docTouched) setDocName(defaultDoc(v)); }} /></div>
        <div className="field"><label className="label" htmlFor="ingest-doc">Document name</label><input id="ingest-doc" className="input mono" value={docName} onChange={(e) => { setDocName(e.target.value); setDocTouched(true); }} /></div>
        <div className="field"><label className="label" htmlFor="ingest-date">Filing date</label><input id="ingest-date" className="input mono" type="date" value={eventTime} onChange={(e) => setEventTime(e.target.value)} /></div>
      </div>
      <div className="field"><label className="label" htmlFor="ingest-text">Filing text</label><textarea id="ingest-text" className="textarea" value={text} onChange={(e) => setText(e.target.value)} /></div>
      <div className="scopebar metric">
        <div className="field"><label className="label" htmlFor="ingest-metric">Measure (optional)</label><input id="ingest-metric" className="input mono" value={metric} onChange={(e) => setMetric(e.target.value)} /></div>
        <div className="field"><label className="label" htmlFor="ingest-period">For period</label><input id="ingest-period" className="input mono" value={period} onChange={(e) => setPeriod(e.target.value)} /></div>
        <div className="field"><label className="label" htmlFor="ingest-value">Value</label><input id="ingest-value" className="input mono" value={value} onChange={(e) => setValue(e.target.value)} /></div>
        <div className="field"><label className="label" htmlFor="ingest-unit">Unit</label><input id="ingest-unit" className="input mono" value={unit} onChange={(e) => setUnit(e.target.value)} /></div>
        <button className="btn" onClick={run} disabled={busy || !company || !text.trim()}>{busy ? "Saving…" : "Add this filing"}</button>
      </div>
      {err && <div className="error">{friendlyErr(err)}</div>}
      {busy && <div className="card"><div className="skeleton" style={{ width: "45%" }} /></div>}
      {res && (
        <section className="card green">
          <div className="answerhead">
            <span className="badge verified">● Added to the graph</span>
            <span className="eyebrow">{res.relationsWritten} facts and links saved</span>
          </div>
          <p className="answer" style={{ fontSize: 22 }}>{res.company} · {res.filing} · filed {res.eventTime}</p>
          {res.factsExtracted.length === 0 && <p className="muted">No number was found in this text, so only the filing and its text were saved.</p>}
          <div className="facts">{res.factsExtracted.map((f, i) => (
            <div className="factcard" key={i}>
              <div className="factcard-top">
                <span className="factname">{metricLabel(f.metric)} · {f.period}</span>
                <span className="facttag">New current value</span>
              </div>
              <div className="factvalue">{factValue(f.value, f.unit, f.metric)}</div>
              <div className="factmeta">Saved to the graph · the prior value is kept as history</div>
            </div>
          ))}</div>
          {res.factsExtracted[0] && (
            <div style={{ marginTop: 14 }}>
              <button className="btn ghost small" onClick={() => {
                const f = res.factsExtracted[0];
                onAsk(`What is ${res.company}'s ${metricLabel(f.metric).toLowerCase()} for ${f.period}?`, res.company);
              }}>Ask about this new figure →</button>
            </div>
          )}
        </section>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ tab 4 */

const ARM_LABEL: Record<string, { name: string; sub: string }> = {
  arm1_vector_flat: { name: "Standard search — everything", sub: "looks through all 32,000 passages" },
  arm2_vector_filtered: { name: "Standard search — filtered", sub: "only the filings for the company and year in the question" },
  arm3_filingdiff_graph: { name: "FilingDiff — graph-guided", sub: "follows the company → filing → page links; uses facts the graph has already resolved" },
  arm4_ablate_graph: { name: "FilingDiff without its links", sub: "same search, company → filing links removed (the control)" },
  arm2b_filtered_hybrid: { name: "Diagnostic — filtered hybrid", sub: "same filter, same ranking as FilingDiff" },
};

function ArmTable({ summary, highlight, onPick }: { summary: Record<string, ArmSummary>; highlight: string[]; onPick?: (arm: string) => void }) {
  const order = ["arm2_vector_filtered", "arm3_filingdiff_graph", "arm1_vector_flat", "arm4_ablate_graph", "arm2b_filtered_hybrid"];
  const keys = [...order.filter((k) => summary[k]), ...Object.keys(summary).filter((k) => !order.includes(k))];
  const best = Math.max(...keys.map((k) => summary[k].answer_accuracy), 0.0001);
  return (
    <div className="tablewrap"><table className="bench">
      <thead><tr><th>Version</th><th>Correct answers</th><th className="num">Right page in top 8</th><th className="num">Says “can’t verify”</th><th className="num">Typical time</th><th className="num">Cost / question</th><th className="num">Questions</th></tr></thead>
      <tbody>{keys.map((k) => {
        const s = summary[k]; const l = ARM_LABEL[k] || { name: k, sub: "" };
        return (
          <tr key={k} className={highlight.includes(k) ? "ours" : ""}>
            <td className="arm">{l.name}<small>{l.sub}</small>
              {onPick && <button className="linkbtn drill-link" onClick={() => onPick(k)}>See the {s.n} answers →</button>}</td>
            <td data-label="Correct answers"><span className="mono" style={{ fontWeight: 500 }}>{pct(s.answer_accuracy)}</span>
              <div className="bar"><span style={{ width: `${Math.max(2, (s.answer_accuracy / best) * 100)}%` }} /></div></td>
            <td className="num" data-label="Right page in top 8">{pct(s.evidence_recall_at_8)}</td>
            <td className="num" data-label="Says can’t verify">{pct(s.refusal_rate)}</td>
            <td className="num" data-label="Typical time">{ms(s.median_latency_ms)}</td>
            <td className="num" data-label="Cost / question">{usd(s.mean_cost_per_question_usd)}</td>
            <td className="num" data-label="Questions">{s.n}</td>
          </tr>);
      })}</tbody>
    </table></div>
  );
}

const Q_FILTERS = [
  { id: "all", label: "All" },
  { id: "ok", label: "Correct" },
  { id: "bad", label: "Wrong" },
  { id: "ref", label: "Said can’t verify" },
] as const;

function DrillView({ data, suite, arm, onBack }: { data: BenchData; suite: "fb" | "tp"; arm: string; onBack: () => void }) {
  const report = suite === "fb" ? data.financebench : data.temporal;
  const recs = report?.results?.[arm] ?? [];
  const [filter, setFilter] = useState<"all" | "ok" | "bad" | "ref">("all");
  const lbl = ARM_LABEL[arm] || { name: arm, sub: "" };
  const nOk = recs.filter((r) => r.correct).length;
  const nRef = recs.filter((r) => !r.correct && r.refused).length;
  const nBad = recs.length - nOk - nRef;
  const shown = recs.filter((r) => filter === "all" ? true : filter === "ok" ? r.correct : filter === "ref" ? (!r.correct && r.refused) : (!r.correct && !r.refused));
  return (
    <div className="panel drill">
      <button className="btn ghost small" onClick={onBack} style={{ alignSelf: "flex-start" }}>← Back to test results</button>
      <div>
        <div className="eyebrow">{suite === "fb" ? "Test A · real SEC questions" : "Test B · what changed between filings"}</div>
        <h2 className="drill-title">{lbl.name}</h2>
        <p className="hint" style={{ margin: "4px 0 0" }}>{lbl.sub}</p>
      </div>
      <div className="plainbox">
        <b>{nOk} of {recs.length}</b> answers matched the official answer · {nBad} wrong · {nRef} said “not in these filings”.
        {suite === "tp" ? " “Restatement” questions ask for a figure a later filing changed; “control” questions are unchanged facts." : ""}
        {" "}Each row below is one question from the benchmark. The official answer is never shown to the model.
      </div>
      <div className="qchips" role="tablist" aria-label="Filter answers">
        {Q_FILTERS.map((f) => {
          const c = f.id === "all" ? recs.length : f.id === "ok" ? nOk : f.id === "ref" ? nRef : nBad;
          return (
            <button key={f.id} role="tab" aria-selected={filter === f.id} className={`qchip ${filter === f.id ? "on" : ""}`} onClick={() => setFilter(f.id)}>
              {f.label} ({c})
            </button>
          );
        })}
      </div>
      <div className="qlist">
        {shown.map((r, i) => {
          const path = r.meta?.path || r.path || null;
          const state = r.correct ? "ok" : r.refused ? "ref" : "bad";
          return (
            <article key={r.qid} className={`qcard ${state}`}>
              <header className="qhead">
                <span className={`qbadge ${state}`}>{r.correct ? "✓ Correct" : r.refused ? "▲ Said can’t verify" : "✗ Wrong"}</span>
                <span className="mono qmeta">{r.family ? `${r.family} · ` : ""}{r.qid} · {ms(r.latency_ms)} · {usd(r.cost_usd)}</span>
              </header>
              <p className="qtext">{r.question}</p>
              <dl className="qrows">
                <div><dt>Official answer</dt><dd>{r.gold}</dd></div>
                <div><dt>It answered</dt><dd>{r.refused ? "— said it couldn’t verify" : r.pred}</dd></div>
                {r.retrieved && r.retrieved.length > 0 && (
                  <div><dt>Pages it looked at</dt><dd className="mono qpages">{r.retrieved.slice(0, 4).map(([d, p]) => `${d} p.${p}`).join(" · ")}{r.retrieved.length > 4 ? ` · +${r.retrieved.length - 4} more` : ""}</dd></div>
                )}
                {path && <div><dt>Path</dt><dd className="mono qpages">{path}</dd></div>}
              </dl>
            </article>
          );
        })}
        {shown.length === 0 && <div className="card"><p className="muted" style={{ margin: 0 }}>No questions in this bucket.</p></div>}
      </div>
      <button className="btn ghost small" onClick={onBack} style={{ alignSelf: "flex-start" }}>← Back to test results</button>
    </div>
  );
}

function BenchTab() {
  const [data, setData] = useState<BenchData | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [drill, setDrill] = useState<{ suite: "fb" | "tp"; arm: string } | null>(null);
  const load = useCallback(() => {
    setErr(null); setData(null);
    call<BenchData>("/api/benchmark").then(setData).catch((e) => setErr(String(e)));
  }, []);
  useEffect(() => { load(); }, [load]);
  if (err) return <div className="error">{friendlyErr(err)}<br /><button className="btn ghost small" style={{ marginTop: 8 }} onClick={load}>Try again</button></div>;
  if (!data) return <div className="card"><div className="skeleton" style={{ width: "50%" }} /></div>;
  if (drill) return <DrillView data={data} suite={drill.suite} arm={drill.arm} onBack={() => setDrill(null)} />;
  const fb = data.financebench; const tp = data.temporal;
  return (
    <div className="panel">
      <p className="lede">Four versions of the same system, on the same 114 real SEC questions, with the same documents, model and prompt. Each answer was checked against the official answer.</p>
      <div className="plainbox"><b>How to read this page.</b> “Correct answers” means the answer matched the official answer. “Right page in top 8” means the correct page was in the eight pages the system looked at. The fair comparison is <b>FilingDiff</b> against <b>Standard search — filtered</b>, because that version already knows the company and year. Comparing against “everything” would flatter us.
        <br /><br />Tap <b>“See the N answers →”</b> on any version to read every question it was asked, the official answer, what it said, and the pages it looked at.</div>
      {!fb && !tp && <div className="card"><p className="muted" style={{ margin: 0 }}>No evaluation report yet. Run <span className="mono">make eval</span> to populate it.</p></div>}
      {fb && (
        <>
          <div className="subhead"><h2>Test A · real SEC questions (FinanceBench)</h2>
            <span className="count">{fb.n_questions} questions scored · {fb.excluded_questions_missing_pdf ?? 0} left out (filing PDFs unavailable) · {fb.model} · {fb.embedding_model}</span></div>
          <ArmTable summary={fb.summary} highlight={["arm3_filingdiff_graph"]} onPick={(k) => setDrill({ suite: "fb", arm: k })} />
          <div className="notes">
            <span><b>Why the last row matters:</b> remove FilingDiff’s company → filing links and it drops back to the level of searching everything. That is the graph doing the work.</span>
            <span><b>Where the difference lives:</b> on the 20 questions where the graph already holds a resolved figure, FilingDiff answered <b>80%</b> correctly vs <b>55%</b> for filtered search. On the 82 questions where the graph offered neither a resolved fact nor an alias, they are identical (31/82 each).</span>
            <span>Cost uses published {fb.model} off-peak prices (${(fb as BenchReport & { price_assumption_usd_per_m?: { input: number; output: number } }).price_assumption_usd_per_m?.input ?? "—"}/M tokens in, ${(fb as BenchReport & { price_assumption_usd_per_m?: { input: number; output: number } }).price_assumption_usd_per_m?.output ?? "—"}/M out).</span>
          </div>
        </>
      )}
      {tp && (
        <>
          <div className="subhead"><h2>Test B · what changed between filings</h2>
            <span className="count">{tp.n_questions} questions about restated and unchanged figures</span></div>
          <ArmTable summary={tp.summary} highlight={["arm3_filingdiff_graph"]} onPick={(k) => setDrill({ suite: "tp", arm: k })} />
          <div className="notes">
            <span><b>Restatement questions</b> ask for a figure that a later filing changed (Amazon FY2017 cash from operations). <b>Unchanged-fact questions</b> are the control: both should answer them, so a win there would be suspicious.</span>
            <span>Ordinary search has no idea which value is current — it returns whatever page matches best. The graph knows which figure is still in force, and what it was before the change.</span>
          </div>
        </>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ shell */

export default function Page() {
  const [tab, setTab] = useState<TabId>("ask");
  const [companies, setCompanies] = useState<CompanyRow[]>([]);
  const [health, setHealth] = useState<{ ok: boolean; passages?: number; model?: string; error?: string } | null>(null);
  const [apiErr, setApiErr] = useState<string | null>(null);
  const healthy = !!health?.ok;

  useEffect(() => {
    call<{ companies: CompanyRow[] }>("/api/companies").then((r) => setCompanies(r.companies)).catch((e) => setApiErr(String(e)));
    call<{ ok: boolean; passages?: number; model?: string; error?: string }>("/api/health").then(setHealth).catch(() => {});
  }, []);

  // if the API was down on load, keep checking quietly and recover without a reload
  useEffect(() => {
    if (!apiErr) return;
    const t = setInterval(async () => {
      try {
        const h = await call<{ ok: boolean; passages?: number; model?: string }>("/api/health");
        if (h && h.ok) {
          setHealth(h); setApiErr(null);
          const r = await call<{ companies: CompanyRow[] }>("/api/companies");
          setCompanies(r.companies);
        }
      } catch { /* still down */ }
    }, 4000);
    return () => clearInterval(t);
  }, [apiErr]);

  const nav: { id: TabId; glyph: string; label: string; title: string }[] = [
    { id: "ask", glyph: "Q", label: "Ask & verify", title: "Ask what a filing says." },
    { id: "diff", glyph: "Δ", label: "What changed", title: "See what changed between filings." },
    { id: "ingest", glyph: "+", label: "Add a filing", title: "Add a new filing." },
    { id: "bench", glyph: "=", label: "Test results", title: "The test results." },
  ];
  const current = nav.find((n) => n.id === tab)!;
  const [seed, setSeed] = useState<{ q: string; c?: string } | null>(null);
  const [auto, setAuto] = useState(false);
  const onAsk = useCallback((q: string, c: string) => { setSeed({ q, c }); setAuto(true); setTab("ask"); }, []);

  useEffect(() => {
    const sp = new URLSearchParams(window.location.search);
    const q = sp.get("q");
    const c = sp.get("company") || undefined;
    const t = sp.get("tab");
    if (q) { setSeed({ q, c }); setAuto(true); setTab("ask"); }
    else if (t && ["ask", "diff", "ingest", "bench"].includes(t)) setTab(t as TabId);
  }, []);

  return (
    <div className="layout">
      <aside className="rail">
        <div className="brand">
          <div className="brandrow">
            <a className="word" href="/" style={{ textDecoration: "none", color: "inherit" }}>Filing<em>Diff</em></a>
            <a className="homelink" href="/" aria-label="Back to the landing page">← Home</a>
          </div>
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
          <div className="statusrow"><span className={`dot ${healthy ? "" : "off"}`} />{healthy ? "Graph connected" : "Graph offline"}</div>
          <div className="statusrow"><span className={`dot ${healthy ? "" : "off"}`} />{healthy && typeof health?.passages === "number" ? health.passages.toLocaleString() : "—"} document passages</div>
          <div>{healthy && health?.model ? `Answers by ${health.model}` : "Service offline"}</div>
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
        {apiErr && <div className="error" style={{ marginBottom: 16 }}>We can’t reach the service right now. Give it a few seconds and reload the page.</div>}
        {tab === "ask" && <AskTab companies={companies} initialQuestion={seed?.q} initialCompany={seed?.q ? (seed?.c ?? "") : undefined} autoRun={auto} key={seed?.q ?? "ask"} />}
        {tab === "diff" && <DiffTab companies={companies} />}
        {tab === "ingest" && <IngestTab companies={companies} onAsk={onAsk} />}
        {tab === "bench" && <BenchTab />}
      </main>
    </div>
  );
}
