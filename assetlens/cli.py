"""assetlens command line.

  assetlens generate [--profile core|extended]     build the synthetic corpus
  assetlens ingest [paths...] [--llm X]            run the agent and store the register
  assetlens eval [--suite core|extended]           score against ground truth, write reports/
  assetlens review list|approve|reject|edit        work the human review queue
  assetlens exposure [--format md|csv|json]        portfolio exposure report
  assetlens scenarios                              list event scenarios
  assetlens event ID | --file F | --nhc | --fires  run an event, raise an alert, optional webhook
  assetlens export [--out register.csv]            export the register
  assetlens status                                 what is in the register
  assetlens serve                                  start the API and web app
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import sys
from pathlib import Path

from .config import ROOT, settings

SUPPORTED = {".pdf", ".htm", ".html", ".txt"}


def _store():
    from .store import get_store

    return get_store()


def _files(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for p in paths:
        p = Path(p)
        if p.is_dir():
            files += sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() in SUPPORTED)
        elif p.exists():
            files.append(p)
        else:
            print(f"skipping {p}: not found", file=sys.stderr)
    return files


def ingest(paths: list[str], provider: str | None = None, db=None, quiet: bool = False) -> int:
    """Run the agent on each file and save it to the register.

    Files are processed in name order; earlier quarters of the same fund that are
    already in the register are used for the quarter on quarter checks.
    """
    from .agent import AgentConfig
    from .pipeline import process
    from .store import get_store

    store = get_store(path=db) if db else _store()
    cfg = AgentConfig.from_settings(settings(), provider)
    n = 0
    for f in _files(paths):
        summary, records, trace = process(f, config=cfg, history=store.history_for)
        store.save(summary, records, trace)
        accepted = sum(r.status == "accepted" for r in records)
        if not quiet:
            print(f"{f.name}: {len(records)} assets, {accepted} accepted, {len(records) - accepted} in review"
                  + (f", flags={summary.flags}" if summary.flags else ""))
        n += 1
    return n


def _money(v: float) -> str:
    return f"${v / 1e6:,.1f}m"


def exposure_markdown(exp: dict, note: str) -> str:
    lines = ["# Portfolio exposure", "", note, "",
             f"{exp['asset_count']} accepted assets, {_money(exp['fund_share_usd'])} at fund share. "
             f"Expected annual loss {_money(exp['annual_loss_usd'])}; illustrative stress loss "
             f"{_money(exp['stress_loss_usd'])}.", "",
             "## By hazard band (fund share)", "", "| Hazard | High | Medium | Low | Unknown | Annual loss | Stress loss |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for h, d in exp["by_hazard"].items():
        lines.append(f"| {h} | {_money(d['high'])} | {_money(d['medium'])} | {_money(d['low'])} | "
                     f"{_money(d['unknown'])} | {_money(d['annual_loss_usd'])} | {_money(d['stress_loss_usd'])} |")
    for title, key in (("By fund", "by_fund"), ("By region", "by_region"), ("By asset type", "by_type")):
        lines += ["", f"## {title}", "", "| Group | Assets | Fund share | In a high band | Annual loss | Stress loss |",
                  "| --- | --- | --- | --- | --- | --- |"]
        for k, d in sorted(exp[key].items(), key=lambda kv: -kv[1]["fund_share_usd"]):
            lines.append(f"| {k} | {d['assets']} | {_money(d['fund_share_usd'])} | {_money(d['high_any_usd'])} | "
                         f"{_money(d['annual_loss_usd'])} | {_money(d['stress_loss_usd'])} |")
    lines += ["", "## Largest stress losses", "", "| Asset | Location | Fund share | Stress loss | Bands (H/F/W) |",
              "| --- | --- | --- | --- | --- |"]
    for a in exp["top_assets"]:
        b = a["bands"]
        lines.append(f"| {a['asset_name']} | {a['city']}, {a['state']} | {_money(a['fund_share_usd'])} | "
                     f"{_money(a['stress_loss_usd'])} | {b['hurricane']}/{b['flood']}/{b['wildfire']} |")
    return "\n".join(lines) + "\n"


def asset_rows(records) -> list[dict]:
    from .risk import score_asset

    rows = []
    for r in records:
        s = score_asset(r) if r.status == "accepted" else None
        row = {"asset_id": r.asset_id, "fund_name": r.fund_name, "report_date": r.report_date,
               "asset_name": r.asset_name, "asset_type": r.asset_type, "address": r.address, "city": r.city,
               "state": r.state, "zip": r.zip, "location_precision": r.location_precision, "lat": r.lat,
               "lon": r.lon, "county_fips": r.county_fips, "size_sqft": r.size_sqft, "value_usd": r.value_usd,
               "ownership_pct": r.ownership_pct, "fund_share_usd": r.fund_share_usd, "status": r.status,
               "confidence": r.confidence, "flags": ";".join(r.flags)}
        for h in ("hurricane", "flood", "wildfire"):
            row[f"{h}_band"] = s["bands"][h] if s else ""
            row[f"{h}_annual_loss_usd"] = round(s["annual_loss_usd"][h], 2) if s else ""
            row[f"{h}_stress_loss_usd"] = round(s["stress_loss_usd"][h], 2) if s else ""
        rows.append(row)
    return rows


def to_csv(rows: list[dict]) -> str:
    if not rows:
        return ""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def run_eval(suite: str, corpus: str | None, llm: str | None, ablations: bool, guard: bool, out: str) -> dict:
    from .evaluate import evaluate, full_report, run_ablations, run_guard
    from .synth.generate import generate

    corpus = corpus or ("corpus" if suite == "core" else "corpus/extended")
    if not any((Path(corpus) / "ground_truth").glob("*.json")):
        generate(corpus, profile=suite)
    provider = llm or settings().llm
    result = evaluate(corpus, provider=provider)
    abl = run_ablations(corpus, provider) if ablations else None
    grd = run_guard(corpus) if guard else None
    outdir = Path(out)
    outdir.mkdir(parents=True, exist_ok=True)
    stem = "eval" if suite == "core" else f"eval_{suite}"
    payload = dict(result, suite=suite, corpus=corpus, ablations=abl, guard=grd)
    (outdir / f"{stem}.json").write_text(json.dumps(payload, indent=2, default=str))
    title = "AssetLens evaluation" + ("" if suite == "core" else f", {suite} suite")
    (outdir / f"{stem}.md").write_text(full_report(result, abl, grd, title=title, corpus=corpus))
    return payload


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(prog="assetlens", description="Agentic document AI for private real estate funds")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate", help="build the synthetic corpus")
    g.add_argument("--out")
    g.add_argument("--seed", type=int, default=7)
    g.add_argument("--profile", choices=["core", "extended"], default="core")
    i = sub.add_parser("ingest", help="run the agent on documents and store the register")
    i.add_argument("paths", nargs="*", default=["corpus"])
    i.add_argument("--llm")
    i.add_argument("--reset", action="store_true", help="delete existing documents first")
    e = sub.add_parser("eval", help="score against ground truth")
    e.add_argument("--suite", choices=["core", "extended"], default="core")
    e.add_argument("--corpus")
    e.add_argument("--llm")
    e.add_argument("--no-ablations", action="store_true")
    e.add_argument("--no-guard", action="store_true")
    e.add_argument("--out", default="reports")
    r = sub.add_parser("review", help="work the review queue")
    r.add_argument("action", choices=["list", "approve", "reject", "edit", "log"])
    r.add_argument("asset_id", nargs="?")
    r.add_argument("--note", default="")
    r.add_argument("--reviewer", default="cli")
    r.add_argument("--set", action="append", default=[], metavar="FIELD=VALUE")
    x = sub.add_parser("exposure", help="portfolio exposure report")
    x.add_argument("--format", choices=["md", "csv", "json"], default="md")
    x.add_argument("--out")
    sub.add_parser("scenarios", help="list event scenarios")
    ev = sub.add_parser("event", help="run an event against the register")
    ev.add_argument("event_id", nargs="?")
    ev.add_argument("--file", help="GeoJSON, KML or KMZ footprint")
    ev.add_argument("--hazard", choices=["hurricane", "wildfire"])
    ev.add_argument("--nhc", action="store_true", help="fetch active NHC forecast cones")
    ev.add_argument("--fires", action="store_true", help="fetch current NIFC wildfire perimeters")
    ev.add_argument("--webhook", help="Slack compatible webhook URL (or ASSETLENS_ALERT_WEBHOOK)")
    xp = sub.add_parser("export", help="export the register as CSV")
    xp.add_argument("--out", default="register.csv")
    sub.add_parser("status", help="what is in the register")
    s = sub.add_parser("serve", help="start the API and web app")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)

    if args.cmd == "generate":
        from .synth.generate import generate

        out = args.out or ("corpus" if args.profile == "core" else "corpus/extended")
        for p in generate(out, args.seed, args.profile):
            print("wrote", p)
    elif args.cmd == "ingest":
        if args.reset:
            st = _store()
            for d in st.load_documents():
                st.delete_document(d.doc_id)
        n = ingest(args.paths, args.llm)
        print(f"{n} document(s) processed")
    elif args.cmd == "eval":
        res = run_eval(args.suite, args.corpus, args.llm, not args.no_ablations, not args.no_guard, args.out)
        from .evaluate import to_markdown

        print(to_markdown(res))
        stem = "eval" if args.suite == "core" else f"eval_{args.suite}"
        print(f"\nfull report: {args.out}/{stem}.md")
    elif args.cmd == "review":
        st = _store()
        if args.action == "list":
            for a in st.load_assets(status="review"):
                print(f"{a.asset_id}\t{a.asset_name}\t{', '.join(a.flags)}")
        elif args.action == "log":
            for row in st.review_log(args.asset_id):
                print(row)
        else:
            if not args.asset_id:
                sys.exit("asset_id is required")
            changes = {}
            for kv in args.set:
                k, _, v = kv.partition("=")
                changes[k] = float(v) if k in {"size_sqft", "value_usd", "ownership_pct", "lat", "lon"} else v
            rec = st.review(args.asset_id, args.action, args.reviewer, args.note, changes)
            if rec is None:
                sys.exit(f"no asset {args.asset_id}")
            print(f"{rec.asset_id}: {rec.status} ({', '.join(rec.flags)})")
    elif args.cmd == "exposure":
        from .risk import model_note, portfolio_exposure

        records = _store().load_assets()  # exposure counts each fund's latest report only
        if args.format == "json":
            text = json.dumps(portfolio_exposure(records), indent=2)
        elif args.format == "csv":
            text = to_csv(asset_rows(records))
        else:
            text = exposure_markdown(portfolio_exposure(records), model_note())
        if args.out:
            Path(args.out).write_text(text)
            print("wrote", args.out)
        else:
            print(text)
    elif args.cmd == "scenarios":
        from .events import list_scenarios

        for s_ in list_scenarios():
            print(f"{s_['id']:28s} {s_['hazard']:10s} {s_['name']}")
    elif args.cmd == "event":
        from . import events

        st = _store()
        if args.file:
            evs = [events.load_event(Path(args.file).read_bytes(), Path(args.file).name, hazard=args.hazard)]
        elif args.nhc:
            evs = events.fetch_nhc_cones()
            if not evs:
                print("no active NHC storms with a forecast cone")
        elif args.fires:
            recs = [r for r in st.load_assets(status="accepted") if r.lat is not None]
            bbox = (min(r.lat for r in recs) - 1, min(r.lon for r in recs) - 1,
                    max(r.lat for r in recs) + 1, max(r.lon for r in recs) + 1) if recs else None
            evs = events.fetch_fire_perimeters(bbox)
            if not evs:
                print("no current fire perimeters near the register")
        elif args.event_id:
            e_ = events.get_event(args.event_id)
            if e_ is None:
                sys.exit(f"unknown scenario {args.event_id}; see `assetlens scenarios`")
            evs = [e_]
        else:
            sys.exit("give a scenario id, --file, --nhc or --fires")
        hook = args.webhook or settings().alert_webhook
        for e_ in evs:
            res = events.run_event_on_store(st, e_)
            alert = events.make_alert(res)
            st.save_alert(alert)
            print(alert["text"], "\n")
            if hook and res["assets_in_path"]:
                print("webhook:", events.post_webhook(hook, alert))
    elif args.cmd == "export":
        Path(args.out).write_text(to_csv(asset_rows(_store().load_assets())))
        print("wrote", args.out)
    elif args.cmd == "status":
        from .risk import current_ids

        st = _store()
        assets = st.load_assets()
        print(f"current quarter records: {len(current_ids(assets))}  (all records incl. prior quarters below)")
        print(f"store: {type(st).__name__}  documents: {len(st.load_documents())}  assets: {len(assets)}  "
              f"accepted: {sum(a.status == 'accepted' for a in assets)}  "
              f"review: {sum(a.status == 'review' for a in assets)}  "
              f"rejected: {sum(a.status == 'rejected' for a in assets)}")
    elif args.cmd == "serve":
        import uvicorn

        uvicorn.run("assetlens.api:app", host=args.host, port=args.port)


if __name__ == "__main__":
    main()


__all__ = ["main", "ingest", "run_eval", "asset_rows", "to_csv", "exposure_markdown", "ROOT"]
