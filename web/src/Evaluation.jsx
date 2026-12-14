import { useEffect, useState } from "react";
import { api, pct } from "./api";

const ROWS = [
  ["Asset recall", "asset_recall", 0.98], ["Field accuracy, digital", "field_accuracy_digital", 0.95],
  ["Field accuracy, scanned", "field_accuracy_scanned", 0.85], ["Citation validity", "citation_validity", 0.99],
  ["Error detection recall", "error_detection_recall", 0.9], ["False flag rate", "false_flag_rate", 0.1],
  ["Straight through rate", "straight_through_rate", null], ["Register error rate", "register_error_rate", null],
  ["Geocode accuracy (250 m)", "geocode_accuracy_250m", 0.9],
];
const COMPARE = [["Recall", "asset_recall"], ["Field acc.", "field_accuracy"], ["Error recall", "error_detection_recall"],
  ["False flags", "false_flag_rate"], ["Straight through", "straight_through_rate"], ["Register errors", "register_error_rate"]];

function Compare({ title, note, runs }) {
  if (!runs) return null;
  return (
    <div className="block">
      <h3>{title}</h3>
      <p className="quiet small">{note}</p>
      <div className="table-wrap"><table>
        <thead><tr><th>Run</th>{COMPARE.map(([l]) => <th key={l} className="num">{l}</th>)}</tr></thead>
        <tbody>{Object.entries(runs).map(([name, r]) => (
          <tr key={name}><td>{name}</td>{COMPARE.map(([l, k]) => <td key={l} className="num">{pct(r[k])}</td>)}</tr>
        ))}</tbody>
      </table></div>
    </div>
  );
}

export default function Evaluation() {
  const [suite, setSuite] = useState("core");
  const [data, setData] = useState({});
  const [error, setError] = useState(null);
  useEffect(() => {
    setError(null);
    if (data[suite]) return;
    api.evaluation(suite).then((d) => setData((x) => ({ ...x, [suite]: d }))).catch((e) => setError(e.message));
  }, [suite]); // eslint-disable-line react-hooks/exhaustive-deps
  const r = data[suite];

  return (
    <div className="evaluation">
      <div className="segmented narrow" role="tablist" aria-label="Benchmark suite">
        {[["core", "Core (3 funds)"], ["extended", "Extended (8 funds)"]].map(([k, l]) => (
          <button key={k} role="tab" aria-selected={suite === k} onClick={() => setSuite(k)}>{l}</button>
        ))}
      </div>
      {error && <p className="warn">{error}</p>}
      {r && (
        <>
          <p className="lede">
            {r.documents} documents, {r.totals.truth_assets} assets, extractor <b>{r.extractor}</b>.
            {" "}{r.totals.expected_flags} injected errors, {r.totals.flags_caught} caught. {r.seconds_per_doc}s per document.
          </p>
          <div className="eval-grid">
            <div className="block">
              <h3>Headline metrics</h3>
              <table>
                <thead><tr><th>Metric</th><th className="num">Value</th><th className="num">Target</th></tr></thead>
                <tbody>{ROWS.map(([l, k, t]) => {
                  const v = r[k];
                  const met = t == null || v == null ? null : (k === "false_flag_rate" ? v <= t : v >= t);
                  return (
                    <tr key={k}><td>{l}</td><td className={`num ${met === false ? "warn" : ""}`}>{pct(v)}</td>
                      <td className="num quiet">{t == null ? "" : (k === "false_flag_rate" ? `under ${pct(t, 0)}` : pct(t, 0))}</td></tr>
                  );
                })}</tbody>
              </table>
            </div>
            <div className="block">
              <h3>Injected errors</h3>
              <table>
                <thead><tr><th>Error</th><th className="num">Expected</th><th className="num">Caught</th></tr></thead>
                <tbody>{Object.entries(r.errors_by_type).map(([k, v]) => (
                  <tr key={k}><td>{k.replaceAll("_", " ")}</td><td className="num">{v.expected}</td><td className="num">{v.caught}</td></tr>
                ))}</tbody>
              </table>
            </div>
          </div>
          <div className="block">
            <h3>By document</h3>
            <div className="table-wrap"><table>
              <thead><tr><th>Document</th><th>Layout</th><th>Scanned</th><th className="num">Found</th><th className="num">Field acc.</th><th className="num">Errors caught</th><th className="num">In review</th><th className="num">Seconds</th></tr></thead>
              <tbody>{r.per_document.map((d) => (
                <tr key={d.doc_id}><td>{d.doc_id}</td><td>{d.layout} ({d.file_type})</td><td>{d.scanned ? "yes" : "no"}</td>
                  <td className="num">{d.found}/{d.truth}</td><td className="num">{pct(d.field_accuracy)}</td>
                  <td className="num">{d.flags_caught}/{d.expected_flags}</td><td className="num">{d.in_review}</td><td className="num">{d.seconds}</td></tr>
              ))}</tbody>
            </table></div>
          </div>
          <Compare title="Baseline and ablations" runs={r.ablations}
            note="The single call baseline is one extraction pass with no location search, no quote check, no repair and no validation." />
          <Compare title="Citation guard under simulated hallucination" runs={r.guard}
            note="A simulated LLM corrupts about 15% of records with a wrong number and an invented quote. Register errors are wrong values that reached the register without review." />
        </>
      )}
    </div>
  );
}
