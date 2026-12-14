import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "FilingDiff — ask a filing, get the answer and the page",
  description: "Ask a question about a public company and get the number, the page it came from, and the proof. Restated figures resolved.",
};

const EXAMPLES = [
  {
    company: "3M",
    label: "FY2018 capital expenditure",
    blurb: "A plain lookup — one number, one page.",
    q: "What is the FY2018 capital expenditure amount (in USD millions) for 3M? Give a response by relying on the details shown in the cash flow statement.",
  },
  {
    company: "Amazon",
    label: "current cash from operations, FY2017",
    blurb: "A restated figure — see which value is current.",
    q: "What is Amazon's most recently reported cash from operations for FY2017?",
  },
  {
    company: "Coca-Cola",
    label: "FY2022 revenue",
    blurb: "A simple revenue question.",
    q: "What was Coca-Cola's revenue for FY2022?",
  },
];

const appHref = (ex: (typeof EXAMPLES)[number]) =>
  `/app?q=${encodeURIComponent(ex.q)}&company=${encodeURIComponent(ex.company)}`;

export default function Landing() {
  return (
    <div className="land">
      <header className="landnav">
        <a className="word" href="/">Filing<em>Diff</em></a>
        <nav className="landlinks" aria-label="Site">
          <a href="/app?tab=bench">Test results</a>
          <a href="https://github.com/kaelah971/filingdiff" target="_blank" rel="noreferrer">Code</a>
          <a className="btn" href="/app">Open the app →</a>
        </nav>
      </header>

      <section className="hero">
        <div className="hero-copy">
          <div className="eyebrow">SEC filings, answered with receipts</div>
          <h1>Ask a filing. Get the number, the page, and the proof.</h1>
          <p className="hero-sub">
            FilingDiff reads annual and quarterly reports for you. Every answer shows the exact page it came from —
            and when a later filing changes a number, it gives you the new number, not the old one.
          </p>
          <div className="cta-row">
            <a className="btn big" href="/app">Try it with a question →</a>
            <a className="btn ghost big" href="/app?tab=bench">See the test results</a>
          </div>
          <div className="hero-facts mono">61 real SEC filings · 32,092 passages · every answer cites its page</div>
        </div>

        <aside className="redline" aria-label="Example: a restated figure">
          <div className="redline-top">
            <span>Example · restated figure</span>
            <span className="pill">FY2017 10-K → FY2019 10-K</span>
          </div>
          <div className="redline-co">Amazon · cash from operations, FY2017</div>
          <div className="redline-vals">
            <span className="bigval old">$18,434M</span>
            <span className="arrow">→</span>
            <span className="bigval new">$18,365M</span>
          </div>
          <p className="redline-note">
            The FY2017 10-K reported $18,434M. A later filing restated it to $18,365M.
            Ordinary search hands you the old page. FilingDiff answers with the current value and shows both.
          </p>
          <a className="btn" href={appHref(EXAMPLES[1])}>Ask this question →</a>
        </aside>
      </section>

      <section className="how">
        <div className="eyebrow">How it works</div>
        <div className="steps">
          <div className="step">
            <span className="stepno">01</span>
            <h3>Ask in your own words</h3>
            <p>Pick a company and type a question the way you’d ask a colleague. No special syntax.</p>
          </div>
          <div className="step">
            <span className="stepno">02</span>
            <h3>It follows the paper trail</h3>
            <p>The graph links company → filing → page, so it looks only where the answer can be — not at 32,000 random chunks.</p>
          </div>
          <div className="step">
            <span className="stepno">03</span>
            <h3>Check the receipt</h3>
            <p>You see the number, the page, and the exact words from the filing. If the filings don’t support an answer, it says so.</p>
          </div>
        </div>
      </section>

      <section className="try">
        <div className="eyebrow">Try one right now</div>
        <h2>Three questions that show what it can do</h2>
        <div className="trygrid">
          {EXAMPLES.map((ex) => (
            <a key={ex.label} className="trycard" href={appHref(ex)}>
              <span className="e-company">{ex.company}</span>
              <strong>{ex.label}</strong>
              <span className="hint">{ex.blurb}</span>
            </a>
          ))}
        </div>
      </section>

      <section className="why">
        <div className="eyebrow">Why not just search?</div>
        <div className="compare">
          <div className="compare-col bad">
            <h3>Ordinary search</h3>
            <p>Finds the passage that looks closest to your question. Ask about a number that was later changed, and it hands you the old page — confidently.</p>
          </div>
          <div className="compare-col good">
            <h3>FilingDiff</h3>
            <p>Knows which filing is current. When a figure is restated it answers with the new value, cites the page it lives on, and shows you the old one.</p>
          </div>
        </div>
      </section>

      <footer className="landfoot">
        <span>Built on HydraDB + SelfGraph for the Prove It hackathon.</span>
        <a href="/app?tab=bench">Test results</a>
        <a href="https://github.com/kaelah971/filingdiff" target="_blank" rel="noreferrer">Code on GitHub</a>
      </footer>
    </div>
  );
}
