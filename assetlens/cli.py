"""assetlens command line.

  python -m assetlens.cli generate            build the synthetic corpus
  python -m assetlens.cli ingest [paths...]   run the pipeline and store results
  python -m assetlens.cli eval                score against ground truth
  python -m assetlens.cli serve               start the API and web app
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import store
from .evaluate import evaluate, to_markdown
from .pipeline import process
from .synth.generate import generate

SUPPORTED = {".pdf", ".htm", ".html", ".txt"}


def ingest(paths: list[str], provider: str | None = None, db=None) -> int:
    con = store.connect(db or store.DEFAULT_DB)
    files: list[Path] = []
    for p in paths:
        p = Path(p)
        files += sorted(f for f in p.rglob("*") if f.suffix.lower() in SUPPORTED) if p.is_dir() else [p]
    n = 0
    for f in files:
        summary, records, trace = process(f, provider)
        store.save(con, summary, records, trace)
        accepted = sum(r.status == "accepted" for r in records)
        print(f"{f.name}: {len(records)} assets, {accepted} accepted, flags={summary.flags}")
        n += 1
    return n


def main() -> None:
    ap = argparse.ArgumentParser(prog="assetlens")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate"); g.add_argument("--out", default="corpus"); g.add_argument("--seed", type=int, default=7)
    i = sub.add_parser("ingest"); i.add_argument("paths", nargs="*", default=["corpus"]); i.add_argument("--llm")
    e = sub.add_parser("eval"); e.add_argument("--corpus", default="corpus"); e.add_argument("--llm")
    s = sub.add_parser("serve"); s.add_argument("--host", default="127.0.0.1"); s.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()

    if args.cmd == "generate":
        for p in generate(args.out, args.seed):
            print("wrote", p)
    elif args.cmd == "ingest":
        ingest(args.paths, args.llm)
    elif args.cmd == "eval":
        result = evaluate(args.corpus, args.llm)
        Path("reports").mkdir(exist_ok=True)
        Path("reports/eval.json").write_text(json.dumps(result, indent=2))
        md = to_markdown(result)
        Path("reports/eval.md").write_text("# Evaluation\n\n" + md + "\n")
        print(md)
    elif args.cmd == "serve":
        import uvicorn
        uvicorn.run("assetlens.api:app", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
