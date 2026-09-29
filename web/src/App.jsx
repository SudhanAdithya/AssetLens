import { useEffect, useMemo, useState } from "react";
import { MapContainer, TileLayer, CircleMarker, Circle, Polyline, Popup } from "react-leaflet";
import { api, money, FLAG_TEXT } from "./api";

const HAZARDS = ["hurricane", "flood", "wildfire"];
const BAND_COLOR = { high: "#B3261E", medium: "#C98A12", low: "#5B7F6A", unknown: "#8A949B" };

function Stat({ children }) {
  return <span className="stat">{children}</span>;
}

export default function App() {
  const [summary, setSummary] = useState(null);
  const [assets, setAssets] = useState([]);
  const [docs, setDocs] = useState([]);
  const [scenarios, setScenarios] = useState([]);
  const [hazard, setHazard] = useState("hurricane");
  const [run, setRun] = useState(null);
  const [selected, setSelected] = useState(null);
  const [error, setError] = useState(null);

  const load = () =>
    Promise.all([api.summary(), api.assets(), api.documents(), api.scenarios()])
      .then(([s, a, d, sc]) => { setSummary(s); setAssets(a); setDocs(d); setScenarios(sc); setError(null); })
      .catch((e) => setError(`Could not reach the API. Start it with "python -m assetlens.cli serve". (${e.message})`));

  useEffect(() => { load(); }, []);

  const accepted = useMemo(() => assets.filter((a) => a.status === "accepted"), [assets]);
  const review = useMemo(() => assets.filter((a) => a.status === "review"), [assets]);
  const maxShare = useMemo(() => Math.max(1, ...accepted.map((a) => a.fund_share_usd || 0)), [accepted]);

  async function approve(id) {
    await api.approve(id);
    setRun(null);
    load();
  }

  async function runScenario(id) {
    setRun(await api.runScenario(id));
  }

  if (error) return <main className="empty"><p>{error}</p></main>;
  if (!summary) return <main className="empty"><p>Loading the register…</p></main>;

  const exp = summary.exposure.by_hazard[hazard];
  const total = summary.exposure.fund_share_usd || 1;

  return (
    <div className="app">
      <header className="top">
        <h1>AssetLens</h1>
        <p className="lede">
          <Stat>{summary.accepted} assets</Stat> in the register from <Stat>{summary.documents} documents</Stat>,
          worth <Stat>{money(summary.exposure.fund_share_usd)}</Stat> at fund share.{" "}
          {summary.in_review > 0
            ? <><Stat>{summary.in_review}</Stat> {summary.in_review === 1 ? "record needs" : "records need"} review.</>
            : "Nothing is waiting for review."}
        </p>
      </header>

      <section className="split">
        <div className="map-wrap">
          <MapContainer center={[37.5, -96]} zoom={4} scrollWheelZoom className="map">
            <TileLayer
              attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
              url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
            />
            {run && run.scenario.zones.slice().reverse().map((z) =>
              run.scenario.track.length === 1
                ? <Circle key={z.name} center={run.scenario.track[0]} radius={z.radius_km * 1000}
                    pathOptions={{ color: "#1F5F8B", weight: 1, fillOpacity: 0.08 }} />
                : null)}
            {run && run.scenario.track.length > 1 && (
              <Polyline positions={run.scenario.track} pathOptions={{ color: "#1F5F8B", weight: 3, dashArray: "6 6" }} />
            )}
            {accepted.filter((a) => a.lat != null).map((a) => {
              const band = a.risk.bands[hazard];
              return (
                <CircleMarker
                  key={a.asset_id}
                  center={[a.lat, a.lon]}
                  radius={5 + 13 * Math.sqrt((a.fund_share_usd || 0) / maxShare)}
                  pathOptions={{ color: "#1B2A33", weight: 1, fillColor: BAND_COLOR[band], fillOpacity: 0.85 }}
                  eventHandlers={{ click: () => setSelected(a) }}
                >
                  <Popup>
                    <strong>{a.asset_name}</strong><br />
                    {a.city}, {a.state}<br />
                    {money(a.fund_share_usd)} fund share, {hazard} {band}
                  </Popup>
                </CircleMarker>
              );
            })}
          </MapContainer>
          <p className="map-note">Markers sit at city centroids and are sized by fund share value.</p>
        </div>

        <aside className="side">
          <div className="block">
            <h2>Exposure</h2>
            <div className="segmented" role="tablist" aria-label="Hazard">
              {HAZARDS.map((h) => (
                <button key={h} role="tab" aria-selected={hazard === h} onClick={() => setHazard(h)}>{h}</button>
              ))}
            </div>
            <div className="bar" aria-label={`${hazard} exposure by band`}>
              {["high", "medium", "low"].map((b) => (
                <span key={b} style={{ width: `${(100 * exp[b]) / total}%`, background: BAND_COLOR[b] }} />
              ))}
            </div>
            <dl className="bands">
              {["high", "medium", "low"].map((b) => (
                <div key={b}><dt><i style={{ background: BAND_COLOR[b] }} />{b}</dt><dd>{money(exp[b])}</dd></div>
              ))}
              <div className="loss"><dt>Stress loss</dt><dd>{money(exp.stress_loss_usd)}</dd></div>
            </dl>
          </div>

          <div className="block">
            <h2>Event scenarios</h2>
            <ul className="scenarios">
              {scenarios.map((s) => (
                <li key={s.id}>
                  <div>
                    <strong>{s.name}</strong>
                    <p>{s.description}</p>
                  </div>
                  <button onClick={() => runScenario(s.id)}>Run</button>
                </li>
              ))}
            </ul>
            {run && (
              <div className="result">
                <p>
                  <strong>{run.scenario.name}:</strong> {run.assets_in_path} assets in path,{" "}
                  {money(run.value_in_path_usd)} exposed, {money(run.estimated_loss_usd)} estimated loss.
                </p>
                <ol>
                  {run.hits.slice(0, 6).map((h) => (
                    <li key={h.asset_id}>{h.asset_name}, {h.city} <span>{h.zone}, {money(h.loss_usd)}</span></li>
                  ))}
                </ol>
                <button className="link" onClick={() => setRun(null)}>Clear scenario</button>
              </div>
            )}
          </div>

          <div className="block">
            <h2>Review queue</h2>
            {review.length === 0 && <p className="quiet">Every extracted record has been accepted.</p>}
            {review.map((a) => (
              <div key={a.asset_id} className="review">
                <strong>{a.asset_name}</strong>
                <p>{a.flags.map((f) => FLAG_TEXT[f] || f).join(". ")}.</p>
                <button onClick={() => approve(a.asset_id)}>Approve record</button>
              </div>
            ))}
          </div>
        </aside>
      </section>

      <section className="register">
        <h2>Asset register</h2>
        <div className="table-wrap">
          <table>
            <thead>
              <tr><th>Asset</th><th>Fund</th><th>Location</th><th className="num">Value</th><th className="num">Owned</th><th className="num">Fund share</th><th>{hazard}</th><th>Status</th></tr>
            </thead>
            <tbody>
              {assets.map((a) => (
                <tr key={a.asset_id} onClick={() => setSelected(a)} className={selected?.asset_id === a.asset_id ? "on" : ""}>
                  <td>{a.asset_name}</td>
                  <td className="quiet">{a.fund_name}</td>
                  <td>{[a.city, a.state].filter(Boolean).join(", ")}</td>
                  <td className="num">{money(a.value_usd)}</td>
                  <td className="num">{a.ownership_pct != null ? `${a.ownership_pct}%` : ""}</td>
                  <td className="num">{money(a.fund_share_usd)}</td>
                  <td><i className="dot" style={{ background: BAND_COLOR[a.risk.bands[hazard]] }} />{a.risk.bands[hazard]}</td>
                  <td className={a.status === "review" ? "warn" : ""}>{a.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {selected && (
        <section className="detail">
          <div className="detail-head">
            <h2>{selected.asset_name}</h2>
            <button className="link" onClick={() => setSelected(null)}>Close</button>
          </div>
          <p className="quiet">Every value below is tied to the exact text it was read from.</p>
          <table>
            <thead><tr><th>Field</th><th>Page</th><th>Source text</th><th>Check</th></tr></thead>
            <tbody>
              {Object.entries(selected.citations).map(([field, c]) => (
                <tr key={field}><td>{field.replace("_", " ")}</td><td>{c.page}</td><td>“{c.quote}”</td><td>{c.verified ? "found on page" : "not found"}</td></tr>
              ))}
            </tbody>
          </table>
          {selected.flags.length > 0 && <p>{selected.flags.map((f) => FLAG_TEXT[f] || f).join(". ")}.</p>}
        </section>
      )}

      <section className="docs">
        <h2>Documents and agent trace</h2>
        {docs.map((d) => (
          <details key={d.doc_id}>
            <summary>
              {d.fund_name || d.doc_id}
              {d.flags.length > 0 && <span className="warn"> {d.flags.map((f) => FLAG_TEXT[f] || f).join(". ")}</span>}
            </summary>
            <ol className="trace">
              {d.trace.map((t, i) => (
                <li key={i}><b>{t.step}</b> {t.asset ? `${t.asset}: ` : ""}{t.detail}</li>
              ))}
            </ol>
          </details>
        ))}
      </section>

      <footer>{summary.model_note}</footer>
    </div>
  );
}
