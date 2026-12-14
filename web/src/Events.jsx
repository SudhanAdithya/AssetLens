import { useEffect, useState } from "react";
import { api, money } from "./api";
import MapView from "./MapView";

const GROUPS = [
  ["historical", "Historical storms (NOAA HURDAT2 tracks)"],
  ["footprint", "Sample footprints"],
  ["illustrative", "Illustrative scenarios"],
];

export default function Events({ assets, scenarios, onRun, run }) {
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState(null);
  const [alerts, setAlerts] = useState([]);
  const [hazard, setHazard] = useState("hurricane");
  const loadAlerts = () => api.alerts().then(setAlerts).catch(() => {});
  useEffect(() => { loadAlerts(); }, []);

  async function go(fn, label) {
    setBusy(label);
    setError(null);
    try {
      const res = await fn();
      const first = res.results ? res.results[0] : res;
      if (res.results && res.results.length === 0) setError(`No active ${label === "nhc" ? "NHC storms" : "fire perimeters"} right now.`);
      if (first) {
        onRun(first);
        setHazard(first.scenario.hazard === "wildfire" ? "wildfire" : "hurricane");
      }
      loadAlerts();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="events">
      <aside className="side">
        <div className="block">
          <h2>Run an event against the register</h2>
          <p className="quiet small">Replay a real storm track, or load a forecast cone or fire perimeter. Damage ratios are illustrative.</p>
          <div className="row wrap">
            <button disabled={!!busy} onClick={() => go(() => api.live("nhc"), "nhc")}>{busy === "nhc" ? "Fetching…" : "Live NHC cones"}</button>
            <button disabled={!!busy} onClick={() => go(() => api.live("fires"), "fires")}>{busy === "fires" ? "Fetching…" : "Live fire perimeters"}</button>
            <label className="file-button">
              Upload footprint
              <input type="file" accept=".geojson,.json,.kml,.kmz" onChange={(e) => {
                const f = e.target.files[0];
                if (f) go(() => api.uploadEvent(f), "upload");
                e.target.value = "";
              }} />
            </label>
          </div>
          {error && <p className="warn small">{error}</p>}
        </div>
        {GROUPS.map(([kind, title]) => (
          <div className="block" key={kind}>
            <h3>{title}</h3>
            <ul className="scenarios">
              {scenarios.filter((s) => s.kind === kind).map((s) => (
                <li key={s.id} className={run?.scenario.id === s.id ? "on" : ""}>
                  <div><strong>{s.name}</strong><p>{s.description}</p></div>
                  <button disabled={!!busy} onClick={() => go(() => api.runScenario(s.id), s.id)}>Run</button>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </aside>
      <div className="events-main">
        <MapView assets={assets} hazard={hazard} event={run} showLayer={false} height={460} />
        {run ? (
          <div className="result">
            <h2>{run.scenario.name}</h2>
            <p>
              <strong>{run.assets_in_path}</strong> assets in path, <strong>{money(run.value_in_path_usd)}</strong> fund share exposed,{" "}
              <strong>{money(run.estimated_loss_usd)}</strong> illustrative loss.
              {run.possibly_in_path > 0 && <> {run.possibly_in_path} more with vague locations could be in path ({money(run.possible_value_usd)}).</>}
              <span className="quiet"> Source: {run.scenario.source}. Pre-filter: {run.prefilter}.</span>
            </p>
            <div className="table-wrap"><table>
              <thead><tr><th>Asset</th><th>Location</th><th>Zone</th><th className="num">Distance</th><th className="num">Fund share</th><th className="num">Loss</th></tr></thead>
              <tbody>
                {[...run.hits, ...run.possible].map((h) => (
                  <tr key={h.asset_id} className={h.possible ? "quiet" : ""}>
                    <td>{h.asset_name}{h.possible && " (possible)"}<br /><span className="quiet small">{h.fund_name}</span></td>
                    <td>{h.city}, {h.state}</td><td>{h.zone}</td><td className="num">{h.distance_km} km</td>
                    <td className="num">{money(h.fund_share_usd)}</td><td className="num">{money(h.loss_usd)}</td>
                  </tr>
                ))}
                {run.hits.length + run.possible.length === 0 && <tr><td colSpan={6} className="quiet">No assets in this footprint.</td></tr>}
              </tbody>
            </table></div>
            {run.alert && <pre className="alert-text">{run.alert.text}</pre>}
          </div>
        ) : <p className="quiet">Pick a scenario to see which assets sit in its path.</p>}
        <div className="block">
          <h3>Alert history</h3>
          {alerts.length === 0 ? <p className="quiet">No alerts yet.</p> : (
            <ol className="log">
              {alerts.slice(0, 12).map((a) => (
                <li key={a.id}><b>{a.event_name}</b>: {a.assets_in_path} assets, {money(a.value_in_path_usd)} <span className="quiet">{a.created_at}</span></li>
              ))}
            </ol>
          )}
        </div>
      </div>
    </div>
  );
}
