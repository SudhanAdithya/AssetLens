import { useEffect, useState } from "react";
import { api, money, num, flagText, FIELD_LABEL, HAZARDS, BAND_COLOR } from "./api";

export function CitationView({ docId, fileType, page, quote }) {
  const [text, setText] = useState(null);
  const [err, setErr] = useState(null);
  const [full, setFull] = useState(false);
  const isPdf = (fileType || "pdf") === "pdf";
  useEffect(() => {
    setText(null);
    setErr(null);
    if (!isPdf && page) api.pageText(docId, page, quote).then(setText).catch((e) => setErr(e.message));
  }, [docId, page, quote, isPdf]);

  if (!page) return null;
  if (isPdf) {
    return (
      <figure className="page-view">
        <img src={api.pageImageUrl(docId, page, quote, !full)} alt={`Page ${page} with the cited text highlighted`} />
        <figcaption>
          Page {page}. The highlighted text is where the value was read.{" "}
          <button className="link" onClick={() => setFull(!full)}>{full ? "Zoom to the quote" : "Show the full page"}</button>
        </figcaption>
      </figure>
    );
  }
  if (err) return <p className="warn">{err}</p>;
  if (!text) return <p className="quiet">Loading page text…</p>;
  const [s, e] = text.span || [0, 0];
  const from = Math.max(0, s - 500);
  const to = Math.min(text.text.length, e + 500);
  return (
    <figure className="page-view text">
      <pre>
        {from > 0 && "…"}{text.text.slice(from, s)}
        {text.span && <mark>{text.text.slice(s, e)}</mark>}
        {text.text.slice(e, to)}{to < text.text.length && "…"}
      </pre>
      <figcaption>Page {page} of the HTML or text document (no page image).{!text.span && " Quote not found."}</figcaption>
    </figure>
  );
}

const fieldValue = (a, f) => {
  const v = a[f];
  if (v == null) return "";
  if (f === "value_usd") return money(v);
  if (f === "ownership_pct") return `${v}%`;
  if (f === "size_sqft") return num(v);
  return String(v);
};

export default function AssetDetail({ asset, onClose, children }) {
  const [full, setFull] = useState(null);
  const [cite, setCite] = useState(null);
  useEffect(() => {
    setFull(null);
    setCite(null);
    api.asset(asset.asset_id).then((d) => {
      setFull(d);
      const first = d.citations.value_usd ? "value_usd" : Object.keys(d.citations)[0];
      if (first) setCite(first);
    }).catch(() => setFull(null));
  }, [asset.asset_id]);

  const a = full || asset;
  const doc = full?.document;
  const fileType = doc && !doc.source_path.toLowerCase().endsWith(".pdf") ? "text" : "pdf";
  const c = cite ? a.citations[cite] : null;
  const risk = a.risk;

  return (
    <section className="detail" aria-label={`Details for ${a.asset_name}`}>
      <div className="detail-head">
        <div>
          <h2>{a.asset_name}</h2>
          <p className="quiet">
            {a.fund_name} · {[a.address, a.city, a.state, a.zip].filter(Boolean).join(", ")} ·{" "}
            <span className={a.status === "accepted" ? "" : "warn"}>{a.status}</span> · confidence {a.confidence}
          </p>
        </div>
        {onClose && <button className="link" onClick={onClose}>Close</button>}
      </div>
      {children}
      <div className="detail-grid">
        <div>
          <h3>Extracted fields and their sources</h3>
          <table className="cites">
            <thead><tr><th>Field</th><th>Value</th><th>Page</th><th>Source text</th><th>Check</th></tr></thead>
            <tbody>
              {Object.entries(a.citations).map(([f, ct]) => (
                <tr key={f} className={cite === f ? "on" : ""} onClick={() => setCite(f)}>
                  <td>{FIELD_LABEL[f] || f}</td>
                  <td className="num">{fieldValue(a, f)}</td>
                  <td>{ct.page}</td>
                  <td>“{ct.quote}”</td>
                  <td className={ct.verified ? "ok" : "warn"}>{ct.verified ? "found on page" : "not found"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {a.flags.length > 0 && (
            <ul className="flags">{a.flags.map((f) => <li key={f}>{flagText(f)}</li>)}</ul>
          )}
          {risk && a.status === "accepted" && (
            <>
              <h3>Hazard exposure</h3>
              <table className="hazard-table">
                <thead><tr><th>Hazard</th><th>Band</th><th>FEMA loss rate percentile</th><th>Annual loss</th><th>Stress loss</th></tr></thead>
                <tbody>
                  {HAZARDS.map((h) => (
                    <tr key={h}>
                      <td>{h}</td>
                      <td><i className="dot" style={{ background: BAND_COLOR[risk.bands[h]] }} />{risk.bands[h]}
                        {risk.band_range && risk.band_range[h][0] !== risk.band_range[h][1] &&
                          <span className="quiet"> (range {risk.band_range[h].join(" to ")})</span>}</td>
                      <td className="num">{risk.details.loss_rate_percentile?.[h] ?? ""}</td>
                      <td className="num">{money(risk.annual_loss_usd[h])}</td>
                      <td className="num">{money(risk.stress_loss_usd[h])}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="quiet small">
                County {risk.details.county_fips || "unknown"}
                {risk.details.nri_ratings && <> · FEMA ratings: hurricane {risk.details.nri_ratings.hurricane}, inland
                  flood {risk.details.nri_ratings.inland_flood}, wildfire {risk.details.nri_ratings.wildfire}</>}
                {" "}· {risk.details.hurricane_passes_100km_1950_2015} hurricanes passed within 100 km since 1950
                ({risk.details.major_hurricane_passes_100km_1950_2015} major).
                {a.location_radius_km > 15 && ` Placed at a ${a.geocode_method?.replaceAll("_", " ")} with a ${a.location_radius_km} km uncertainty radius.`}
                {risk.details.fema_flood_zone && ` FEMA flood zone ${risk.details.fema_flood_zone.fld_zone}.`}
              </p>
            </>
          )}
          {full?.review_log?.length > 0 && (
            <>
              <h3>Review history</h3>
              <ol className="log">
                {full.review_log.map((r) => <li key={r.id}><b>{r.action}</b> by {r.reviewer} {r.note && `: ${r.note}`} <span className="quiet">{r.at}</span></li>)}
              </ol>
            </>
          )}
        </div>
        <div>
          {c ? <CitationView docId={a.doc_id} fileType={fileType} page={c.page} quote={c.quote} />
            : <p className="quiet">Select a field to see where it was read.</p>}
        </div>
      </div>
    </section>
  );
}
