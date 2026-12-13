#!/usr/bin/env bash
# Mutation check: deliberately break the code in 5 ways; the test-suite must FAIL each time.
set -u
cd "$(dirname "$0")/.."
run() { # name file old new
  cp "$2" /tmp/backup.py
  python3 - "$2" "$3" "$4" <<'PY'
import sys
p, old, new = sys.argv[1:]
s = open(p).read()
assert old in s, "mutation target not found: " + old
open(p, "w").write(s.replace(old, new, 1))
PY
  if python3 -m pytest -q -x -p no:cacheprovider >/tmp/mut.log 2>&1; then echo "SURVIVED (BAD)  $1"; else echo "caught          $1  ->  $(grep -E '^FAILED' /tmp/mut.log | head -1 | cut -c1-90)"; fi
  cp /tmp/backup.py "$2"
}
E=src/veridia_match/engine.py
run "certificate must cover delivery date (< becomes >)"   $E "if m.cert_expiry < d:" "if m.cert_expiry > d:"
run "deadline check off by one (> becomes >=)"             $E "elif m.lead_weeks > req.max_lead_weeks:" "elif m.lead_weeks >= req.max_lead_weeks:"
run "unknown lead time silently passes"                    $E "f.append(Failure(\"lead_time\", \"lead time not on file\", unknown=True))" "pass"
run "capacity rule removed"                                $E "if m.capacity < req.monthly_need:" "if False:"
run "tie-break by id removed (non-deterministic order)"    $E "-(x.m.on_time or 0), x.m.uid))" "-(x.m.on_time or 0)))"
run "invalid on-time % trusted as-is"                      src/veridia_match/data.py "if on_time is None or not (0 <= on_time <= 100):" "if on_time is None:"
run "reused IDs not made unique"                           src/veridia_match/data.py "uid = f\"{sid}~{seen[sid]}\"" "uid = sid"
run "live coordination switched off"                       src/veridia_match/server.py "if len(live) > 1:" "if False:"
run "dataset version missing from answers"                 src/veridia_match/engine.py '"dataset_sha": out.dataset_sha,' '"dataset_sha": "",'
run "expired live requests never forgotten"                src/veridia_match/active.py "if exp <= now]" "if False]"
