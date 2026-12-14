"""Command line: python -m veridia_match <command> --help"""
from __future__ import annotations

import argparse
import json
import sys

from . import config
from .contention import match_many
from .data import DatasetError, load_dataset
from .engine import match
from .intake import make_client, narrate, understand
from .models import InvalidRequirement, Requirement


def _print_result(res: dict, verbose: bool) -> None:
    print(f"\n{res['summary']}")
    print(f"(as of {res['provenance']['as_of']} | request {res['provenance']['request_fingerprint']} | priority: {res['provenance']['priority']})\n")
    for m in res["matches"]:
        print(f" #{m['rank']}  {m['name']}  [{m['id']}]  {m['location']}   score {m['score']:.1f}/100")
        for w in m["why"]:
            print(f"      - {w}")
        for w in m["warnings"]:
            print(f"      ! {w}")
        if verbose:
            for f in m["score_breakdown"]:
                print(f"      . {f['name']:<12} value {f['value']:.2f} x weight {f['weight']:.2f} = {f['points']:.1f} pts")
    print("\nHow the list was narrowed:")
    for f in res["funnel"]:
        print(f"   {f['stage']}")
    for s in res["suggestions"]:
        print(f" > {s}")
    for w in res["warnings"]:
        print(f" ! {w}")


def _fail(e: InvalidRequirement) -> int:
    print("Could not use that input:", file=sys.stderr)
    for i in e.issues:
        print(f"  - {i['field']}: {i['problem']}" + (f"  ({i['hint']})" if i.get("hint") else ""), file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="veridia_match", description="Match a buyer requirement to manufacturers.")
    p.add_argument("--data", help="path to the manufacturers CSV (default: bundled)")
    sub = p.add_subparsers(dest="cmd", required=True)

    m = sub.add_parser("match", help="structured search")
    m.add_argument("--material", required=True, help="e.g. aluminium, SS304")
    m.add_argument("--process", required=True, help="e.g. 'CNC machining', 'sheet metal'")
    m.add_argument("--cert", default="", help="comma separated, e.g. 'ISO 9001,AS9100'")
    m.add_argument("--qty", required=True, help="parts per batch, e.g. 3000 or 3k")
    m.add_argument("--batches-per-month", type=float, default=1.0)
    m.add_argument("--weeks", help="maximum lead time in weeks")
    m.add_argument("--priority", default="balanced", choices=list(config.WEIGHTS))
    m.add_argument("--top", type=int, default=config.DEFAULT_TOP_N)
    m.add_argument("--as-of", default=config.DEFAULT_AS_OF.isoformat(), help="date used to judge certificate validity")
    m.add_argument("--json", action="store_true"); m.add_argument("-v", "--verbose", action="store_true")

    a = sub.add_parser("ask", help="describe the need in plain English")
    a.add_argument("text"); a.add_argument("--as-of", default=config.DEFAULT_AS_OF.isoformat())
    a.add_argument("--json", action="store_true"); a.add_argument("-v", "--verbose", action="store_true")

    b = sub.add_parser("match-many", help="several buyers at once, from a JSON file")
    b.add_argument("file"); b.add_argument("--json", action="store_true")

    sub.add_parser("quality", help="print the data-quality report")
    s = sub.add_parser("serve", help="start the web UI + API")
    s.add_argument("--host", default="127.0.0.1"); s.add_argument("--port", type=int, default=8000)

    args = p.parse_args(argv)
    try:
        ds = load_dataset(args.data) if args.data else load_dataset()
    except DatasetError as e:
        print(f"Dataset problem: {e}", file=sys.stderr)
        return 3
    try:
        if args.cmd == "quality":
            print(json.dumps(ds.quality, indent=2))
        elif args.cmd == "serve":
            from .server import serve
            httpd = serve(args.host, args.port, ds)
            print(f"Serving on http://{args.host}:{args.port}  (Ctrl+C to stop)", file=sys.stderr)
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                httpd.server_close()
        elif args.cmd == "match":
            req = Requirement.from_dict({"materials": args.material, "processes": args.process, "certifications": args.cert,
                                         "quantity": args.qty, "batches_per_month": args.batches_per_month,
                                         "max_lead_weeks": args.weeks, "priority": args.priority, "top_n": args.top, "as_of": args.as_of})
            res = match(req, ds)
            print(json.dumps(res, indent=2)) if args.json else _print_result(res, args.verbose)
        elif args.cmd == "ask":
            client = make_client()
            u = understand(args.text, client, as_of=args.as_of)
            res = match(u["requirement"], ds)
            if args.json:
                print(json.dumps({"interpretation": u["interpretation"], "result": res}, indent=2))
            else:
                print(f"[parsed by: {u['source']}]")
                for line in u["interpretation"]:
                    print("  " + line)
                _print_result(res, args.verbose)
                print("\n" + narrate(res, client, ds)["text"])
        elif args.cmd == "match-many":
            with open(args.file, encoding="utf-8") as fh:
                reqs = [Requirement.from_dict(x) for x in json.load(fh)]
            out = match_many(reqs, ds)
            if args.json:
                print(json.dumps(out, indent=2))
            else:
                for label, res in out["results"].items():
                    print(f"\n=========== {label} ===========")
                    _print_result(res, False)
                print("\n=========== COORDINATION ===========")
                for c in out["coordination"] or [{"reason": "No shared-manufacturer conflicts."}]:
                    print(" * " + (f"{c['manufacturer_id']} {c['name']}: " if 'name' in c else "") + c["reason"])
    except InvalidRequirement as e:
        return _fail(e)
    except (OSError, json.JSONDecodeError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
