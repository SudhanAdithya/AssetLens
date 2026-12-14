import { useState } from "react";
import { api, flagText, money } from "./api";
import AssetDetail from "./AssetDetail";

const EDITABLE = [
  ["address", "Street address"], ["city", "City"], ["state", "State"], ["zip", "Zip"],
  ["value_usd", "Value (USD)"], ["ownership_pct", "Ownership %"], ["size_sqft", "Size (sq ft)"],
];
const NUMERIC = new Set(["value_usd", "ownership_pct", "size_sqft"]);

function ReviewActions({ asset, onDone }) {
  const [note, setNote] = useState("");
  const [reviewer, setReviewer] = useState(() => localStorageGet("reviewer") || "");
  const [editing, setEditing] = useState(false);
  const [form, setForm] = useState(() => Object.fromEntries(EDITABLE.map(([k]) => [k, asset[k] ?? ""])));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  async function act(kind) {
    setBusy(true);
    setError(null);
    localStorageSet("reviewer", reviewer);
    try {
      if (kind === "edit") {
        const changes = {};
        for (const [k] of EDITABLE) {
          const v = form[k];
          const before = asset[k] ?? "";
          if (String(v) !== String(before)) changes[k] = NUMERIC.has(k) ? (v === "" ? null : Number(v)) : (v || null);
        }
        if (changes.address || changes.city || changes.state) changes.location_precision = changes.address || asset.address ? "street" : "city";
        await api.edit(asset.asset_id, changes, note, reviewer || "reviewer");
        setEditing(false);
      } else if (kind === "approve") {
        await api.approve(asset.asset_id, note, reviewer || "reviewer");
      } else {
        await api.reject(asset.asset_id, note, reviewer || "reviewer");
      }
      onDone();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="review-actions">
      <div className="row">
        <label>Reviewer <input value={reviewer} onChange={(e) => setReviewer(e.target.value)} placeholder="your name" /></label>
        <label className="grow">Note <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="what you checked" /></label>
      </div>
      {editing && (
        <div className="edit-grid">
          {EDITABLE.map(([k, label]) => (
            <label key={k}>{label}<input value={form[k] ?? ""} onChange={(e) => setForm({ ...form, [k]: e.target.value })} /></label>
          ))}
        </div>
      )}
      <div className="row">
        <button className="primary" disabled={busy} onClick={() => act("approve")}>Approve into register</button>
        {editing
          ? <button disabled={busy} onClick={() => act("edit")}>Save corrections</button>
          : <button disabled={busy} onClick={() => setEditing(true)}>Correct fields</button>}
        <button className="danger" disabled={busy} onClick={() => act("reject")}>Reject</button>
        {error && <span className="warn">{error}</span>}
      </div>
    </div>
  );
}

function localStorageGet(k) { try { return window.localStorage.getItem(k); } catch { return null; } }
function localStorageSet(k, v) { try { window.localStorage.setItem(k, v); } catch { /* storage unavailable */ } }

export default function ReviewQueue({ assets, onChange }) {
  const review = assets.filter((a) => a.status === "review");
  const [openId, setOpenId] = useState(review[0]?.asset_id);
  if (review.length === 0) {
    return <div className="empty-state"><h2>Nothing waiting for review</h2><p className="quiet">Every extracted record passed its checks or was decided by a reviewer.</p></div>;
  }
  const open = review.find((a) => a.asset_id === openId) || review[0];
  return (
    <div className="queue">
      <ul className="queue-list" aria-label="Records waiting for review">
        {review.map((a) => (
          <li key={a.asset_id} className={a.asset_id === open.asset_id ? "on" : ""}>
            <button onClick={() => setOpenId(a.asset_id)}>
              <strong>{a.asset_name}</strong>
              <span className="quiet">{a.fund_name} · {money(a.value_usd)}</span>
              <span className="warn small">{a.flags.filter((f) => !["state_inferred", "city_fuzzy_match"].includes(f)).map(flagText).join(". ")}</span>
            </button>
          </li>
        ))}
      </ul>
      <AssetDetail key={open.asset_id} asset={open}>
        <ReviewActions key={open.asset_id} asset={open} onDone={onChange} />
      </AssetDetail>
    </div>
  );
}
