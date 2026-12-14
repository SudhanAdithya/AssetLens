import { useEffect, useMemo, useState } from "react";
import { api, money, HAZARDS, BAND_COLOR } from "./api";
import MapView from "./MapView";
import AssetDetail from "./AssetDetail";
import ReviewQueue from "./ReviewQueue";
import Events from "./Events";
import Documents from "./Documents";
import Evaluation from "./Evaluation";

const TABS = [["portfolio", "Portfolio"], ["review", "Review queue"], ["events", "Events"], ["documents", "Documents"],
  ["evaluation", "Evaluation"]];
const GROUPS = [["by_fund", "Fund"], ["by_region", "Region"], ["by_type", "Asset type"], ["by_state", "State"]];

function Stat({ children }) {
  return <span className="stat">{children}</span>;
}

function Exposure({ exposure, hazard, setHazard }) {
  const [group, setGroup] = useState("by_fund");
  const exp = exposure.by_hazard[hazard];
  const total = exposure.fund_share_usd || 1;
  const rows = Object.entries(exposure[group]).sort((a, b) => b[1].fund_share_usd - a[1].fund_share_usd);
  return (
    <>
      <div className="block">
        <h2>Exposure by hazard</h2>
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
          <div className="loss"><dt>Expected annual loss (FEMA rate)</dt><dd>{money(exp.annual_loss_usd)}</dd></div>
          <div className="loss soft"><dt>Stress loss (illustrative)</dt><dd>{money(exp.stress_loss_usd)}</dd></div>
        </dl>
        {exp.range_could_be_high_usd > 0 && (
          <p className="small quiet">{money(exp.range_could_be_high_usd)} sits at vague locations that could be high.</p>
        )}
      </div>
      <div className="block">
        <h2>Rolled up</h2>
        <div className="segmented small" role="tablist" aria-label="Group by">
          {GROUPS.map(([k, l]) => <button key={k} role="tab" aria-selected={group === k} onClick={() => setGroup(k)}>{l}</button>)}
        </div>
        <table className="compact">
          <thead><tr><th>{GROUPS.find(([k]) => k === group)[1]}</th><th className="num">Fund share</th><th className="num">In a high band</th><th className="num">Annual loss</th></tr></thead>
          <tbody>{rows.map(([k, v]) => (
            <tr key={k}><td>{k}</td><td className="num">{money(v.fund_share_usd)}</td><td className="num">{money(v.high_any_usd)}</td><td className="num">{money(v.annual_loss_usd)}</td></tr>
          ))}</tbody>
        </table>
        <p className="small"><a href={api.exposureMdUrl()} target="_blank" rel="noreferrer">Exposure report</a> · <a href={api.registerCsvUrl()}>Register CSV</a></p>
      </div>
    </>
  );
}

function Register({ assets, hazard, selected, setSelected }) {
  const [fund, setFund] = useState("");
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const [prior, setPrior] = useState(false);
  const [sort, setSort] = useState(["fund_share_usd", -1]);
  const funds = useMemo(() => [...new Set(assets.map((a) => a.fund_name))].sort(), [assets]);
  const rows = useMemo(() => {
    const needle = q.toLowerCase();
    const out = assets.filter((a) => (prior || a.current !== false) && (!fund || a.fund_name === fund) && (!status || a.status === status) &&
      (!needle || `${a.asset_name} ${a.city} ${a.state}`.toLowerCase().includes(needle)));
    const [k, dir] = sort;
    return out.sort((a, b) => {
      const x = k === "band" ? a.risk.bands[hazard] : a[k];
      const y = k === "band" ? b.risk.bands[hazard] : b[k];
      return (x > y ? 1 : x < y ? -1 : 0) * dir;
    });
  }, [assets, fund, status, q, sort, hazard, prior]);
  const th = (k, label, cls = "") => (
    <th className={cls} aria-sort={sort[0] === k ? (sort[1] > 0 ? "ascending" : "descending") : "none"}>
      <button className="sort" onClick={() => setSort([k, sort[0] === k ? -sort[1] : -1])}>{label}{sort[0] === k ? (sort[1] > 0 ? " ▲" : " ▼") : ""}</button>
    </th>
  );
  return (
    <section className="register">
      <div className="register-head">
        <h2>Asset register</h2>
        <div className="filters">
          <input type="search" placeholder="Search name or city" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search the register" />
          <select value={fund} onChange={(e) => setFund(e.target.value)} aria-label="Fund"><option value="">All funds</option>{funds.map((f) => <option key={f}>{f}</option>)}</select>
          <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status"><option value="">Any status</option><option value="accepted">Accepted</option><option value="review">In review</option><option value="rejected">Rejected</option></select>
          <label><input type="checkbox" checked={prior} onChange={(e) => setPrior(e.target.checked)} /> Prior quarters</label>
        </div>
      </div>
      <div className="table-wrap">
        <table>
          <thead><tr>{th("asset_name", "Asset")}{th("fund_name", "Fund")}{th("city", "Location")}{th("value_usd", "Value", "num")}{th("ownership_pct", "Owned", "num")}{th("fund_share_usd", "Fund share", "num")}{th("band", hazard)}{th("status", "Status")}</tr></thead>
          <tbody>
            {rows.map((a) => (
              <tr key={a.asset_id} onClick={() => setSelected(a)} className={selected?.asset_id === a.asset_id ? "on" : ""}>
                <td>{a.asset_name}{a.current === false && <span className="quiet small"> ({a.report_date})</span>}</td>
                <td className="quiet">{a.fund_name}</td>
                <td>{[a.city, a.state].filter(Boolean).join(", ")}{a.location_precision !== "street" && <span className="quiet small"> ({a.location_precision})</span>}</td>
                <td className="num">{money(a.value_usd)}</td>
                <td className="num">{a.ownership_pct != null ? `${a.ownership_pct}%` : ""}</td>
                <td className="num">{money(a.fund_share_usd)}</td>
                <td>{a.status === "accepted" ? <><i className="dot" style={{ background: BAND_COLOR[a.risk.bands[hazard]] }} />{a.risk.bands[hazard]}</> : <span className="quiet">not scored</span>}</td>
                <td className={a.status === "accepted" ? "" : "warn"}>{a.status}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="small quiet">{rows.length} of {assets.length} records{!prior && " (current quarter of each fund)"}.</p>
    </section>
  );
}

export default function App() {
  const [tab, setTab] = useState(() => (window.location.hash || "#portfolio").slice(1));
  const [summary, setSummary] = useState(null);
  const [assets, setAssets] = useState([]);
  const [docs, setDocs] = useState([]);
  const [scenarios, setScenarios] = useState([]);
  const [config, setConfig] = useState(null);
  const [hazard, setHazard] = useState("hurricane");
  const [selected, setSelected] = useState(null);
  const [run, setRun] = useState(null);
  const [error, setError] = useState(null);

  const load = () =>
    Promise.all([api.summary(), api.assets(), api.documents(), api.scenarios(), api.config()])
      .then(([s, a, d, sc, cfg]) => {
        setSummary(s); setAssets(a); setDocs(d); setScenarios(sc); setConfig(cfg); setError(null);
        setSelected((cur) => (cur ? a.find((x) => x.asset_id === cur.asset_id) || null : null));
      })
      .catch((e) => setError(`Could not reach the API. Start it with "assetlens serve". (${e.message})`));

  useEffect(() => { load(); }, []);
  useEffect(() => {
    const onHash = () => setTab((window.location.hash || "#portfolio").slice(1));
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  const go = (t) => { window.location.hash = t; setTab(t); };

  if (error) return <main className="empty"><p>{error}</p></main>;
  if (!summary) return <main className="empty"><p>Loading the register…</p></main>;

  return (
    <div className="app">
      <header className="top">
        <div className="brand">
          <h1>AssetLens</h1>
          <p className="lede">
            <Stat>{summary.accepted} assets</Stat> in the register from <Stat>{summary.documents} documents</Stat>,
            worth <Stat>{money(summary.exposure.fund_share_usd)}</Stat> at fund share, expected annual loss{" "}
            <Stat>{money(summary.exposure.annual_loss_usd)}</Stat>.{" "}
            {summary.in_review > 0
              ? <><button className="link" onClick={() => go("review")}><Stat>{summary.in_review}</Stat> {summary.in_review === 1 ? "record needs" : "records need"} review.</button></>
              : "Nothing is waiting for review."}
          </p>
        </div>
        <nav className="tabs" aria-label="Sections">
          {TABS.map(([k, l]) => (
            <button key={k} aria-current={tab === k ? "page" : undefined} onClick={() => go(k)}>
              {l}{k === "review" && summary.in_review > 0 && <span className="badge">{summary.in_review}</span>}
            </button>
          ))}
        </nav>
      </header>

      {tab === "portfolio" && (
        <>
          <section className="split">
            <div className="map-wrap">
              <MapView assets={assets} hazard={hazard} event={null} selectedId={selected?.asset_id}
                onSelect={(a) => setSelected(a)} />
              <p className="map-note">
                Shaded counties are in the top half of US counties for FEMA's {hazard} loss rate. Markers are sized by fund share;
                dashed circles show the uncertainty of metro or state level locations.
              </p>
            </div>
            <aside className="side"><Exposure exposure={summary.exposure} hazard={hazard} setHazard={setHazard} /></aside>
          </section>
          {selected && <AssetDetail asset={selected} onClose={() => setSelected(null)} />}
          <Register assets={assets} hazard={hazard} selected={selected} setSelected={setSelected} />
        </>
      )}
      {tab === "review" && <ReviewQueue assets={assets} onChange={load} />}
      {tab === "events" && <Events assets={assets} scenarios={scenarios} run={run} onRun={setRun} />}
      {tab === "documents" && <Documents docs={docs} onChange={load} />}
      {tab === "evaluation" && <Evaluation />}

      <footer>
        {summary.model_note}
        {config && <> Extractor: {config.extractor}. Store: {config.store}{config.spatial_db ? " (PostGIS)" : ""}. Version {config.version}.</>}
      </footer>
    </div>
  );
}
