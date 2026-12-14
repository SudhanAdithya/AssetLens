import { useState } from "react";
import { api, flagText } from "./api";

const EXTRACTORS = [
  ["", "Server default"], ["heuristic", "Offline (no key)"], ["anthropic", "Anthropic"], ["openai", "OpenAI"],
  ["gemini", "Gemini"], ["groq", "Groq"], ["openrouter", "OpenRouter"], ["ollama", "Ollama (local)"],
];

export default function Documents({ docs, onChange }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [last, setLast] = useState(null);
  const [llm, setLlm] = useState("");
  const [drag, setDrag] = useState(false);

  async function upload(files) {
    setBusy(true);
    setError(null);
    try {
      for (const f of files) {
        const res = await api.upload(f, llm);
        setLast(res);
      }
      onChange();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function act(fn) {
    setError(null);
    try { await fn(); onChange(); } catch (e) { setError(e.message); }
  }

  return (
    <div className="documents">
      <div
        className={`dropzone ${drag ? "drag" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); upload([...e.dataTransfer.files]); }}
      >
        <h2>Add fund reports</h2>
        <p className="quiet">PDF (digital or scanned), HTML or text. The agent reads the schedule, cites every value, checks it, and routes doubtful records to review. Earlier quarters already in the register are used for quarter on quarter checks.</p>
        <div className="row">
          <label className="file-button primary">
            {busy ? "Processing…" : "Choose files"}
            <input type="file" multiple accept=".pdf,.html,.htm,.txt" disabled={busy} onChange={(e) => { upload([...e.target.files]); e.target.value = ""; }} />
          </label>
          <label>Extractor <select value={llm} onChange={(e) => setLlm(e.target.value)}>
            {EXTRACTORS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
          <span className="quiet small">or drop files here</span>
        </div>
        {error && <p className="warn">{error}</p>}
        {last && <p className="ok">Processed {last.doc_id}: {last.assets.length} assets, {last.assets.filter((a) => a.status === "review").length} sent to review.</p>}
      </div>

      <h2>Documents and agent trace</h2>
      {docs.map((d) => (
        <details key={d.doc_id}>
          <summary>
            <span>{d.fund_name || d.doc_id}</span>
            <span className="quiet small"> {d.doc_id} · {d.report_date || "no date"} · {d.extractor} · {d.pages} pages{d.scanned_pages ? ` (${d.scanned_pages} scanned)` : ""} · {d.seconds}s</span>
            {d.flags.length > 0 && <span className="warn small"> · {d.flags.map(flagText).join(". ")}</span>}
          </summary>
          <div className="doc-body">
            <div className="row wrap small">
              <a href={api.fileUrl(d.doc_id)}>Download original</a>
              <button className="link" onClick={() => act(() => api.reprocess(d.doc_id))}>Reprocess</button>
              <button className="link danger" onClick={() => window.confirm(`Remove ${d.doc_id} and its assets from the register?`) && act(() => api.removeDocument(d.doc_id))}>Remove</button>
              {d.usage?.calls > 0 && <span className="quiet">{d.usage.calls} LLM calls, {(d.usage.input_tokens + d.usage.output_tokens).toLocaleString()} tokens, ${d.usage.cost_usd.toFixed(4)}</span>}
            </div>
            <ol className="trace">
              {d.trace.map((t, i) => (
                <li key={i}><b>{t.step}</b> {t.asset ? `${t.asset}: ` : ""}{t.detail}{t.ms != null && <span className="quiet"> ({t.ms} ms)</span>}</li>
              ))}
            </ol>
          </div>
        </details>
      ))}
    </div>
  );
}
