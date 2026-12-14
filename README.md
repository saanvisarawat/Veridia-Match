# Veridia manufacturer matcher

Give it what a buyer needs (material, process, certification, quantity, deadline) and it returns the
manufacturers that qualify, ranked, with the reason for every line. Standard library only: no install step.

## See it in 30 seconds
The brief's two buyers arrive together (`python -m veridia_match match-many examples/buyers_ab.json`):

```
buyer-A  33 of 1,000 qualify   top: Nilgiri Sterling Engineering Works, score 74/100, 3 weeks
buyer-B   1 of 1,000 qualifies top: Betwa Crest Precision Components (VM1006), 6 weeks, no buffer
         ! Only one manufacturer qualifies: single-source risk.
         > 5 more fail ONLY on lead time (closest 10 weeks); 2 more ONLY on minimum order size.
COORDINATION
 * VM1006: combined demand 2,500/month exceeds capacity 1,500/month. Reserved for buyer-B
   (buyer-A has 33 alternatives, buyer-B has 1); for buyer-A it is ranked below other options.
```
The web page (`python -m veridia_match serve`):

![web page](docs/ui.png)

Findings worth knowing: the shortlist is stable when the scoring weights are shaken (top-5 overlap 83-87% across 300
random perturbations) but the single #1 pick is not (it flips in 38-74% of trials), so treat the result as a
shortlist, not a winner. Full output: `logs/09_weight_sensitivity.log`.

## Setup (once), then run it in 60 seconds
```bash
git clone <this repo> && cd veridia-match
python -m pip install -e .          # makes `python -m veridia_match` work from anywhere (no other dependencies)
```
```bash
python -m veridia_match ask "3000 aluminium CNC parts a month, ISO 9001, within 6 weeks"   # plain English
python -m veridia_match match --material aluminium --process "CNC machining" --cert "ISO 9001" --qty 3000 --weeks 6
python -m veridia_match match-many examples/buyers_ab.json      # two buyers at once
python -m veridia_match serve                                    # web page at http://127.0.0.1:8000
python -m veridia_match quality                                  # what was wrong with the data
python -m pip install pytest && python -m pytest -q              # 133 tests
```
Without installing: set `PYTHONPATH=src` first (macOS/Linux: `export PYTHONPATH=src`; Windows cmd: `set PYTHONPATH=src`;
PowerShell: `$env:PYTHONPATH="src"`). `pip install -e .` must be the editable form so the program can find `data/`.

## How to read a result
| Part | Meaning |
|---|---|
| `summary` | One sentence: how many qualify and the top pick |
| `matches[].why` | Plain-English reasons (lead time, on-time %, certificate dates, capacity, audit) |
| `matches[].score_breakdown` | Exact arithmetic: value x weight = points. Points add up to the score |
| `matches[].warnings` | Things to check before ordering (certificate ends inside your supply horizon, zero lead-time buffer, ID shared with another company ...) |
| `funnel` | How 1,000 became N: each rule and how many survived it |
| `suggestions` / `near_misses` | Who missed by ONE rule, and what to relax to include them |
| `needs_confirmation` | Might qualify, but a required fact is missing in the data (never silently in or out) |
| `provenance` | `as_of` date, request fingerprint, **dataset version**, engine version, and which other live buyers it was coordinated with. Same request + same as_of + same dataset = same answer |

## The rules (all numbers in `src/veridia_match/config.py`)
**Hard rules** (must pass): offers the material(s) · offers at least one requested process · holds every requested
certification **and it is still valid on the delivery date** (as_of + lead time) · lead time within the limit ·
quantity within the manufacturer's min/max order · monthly capacity >= quantity x batches per month.

**Score (0-100)** for those who pass: speed, on-time reliability, certificate runway beyond delivery, capacity headroom,
audit recency. Weights depend on `priority` = balanced | speed | reliability. No AI is involved in ranking.

**Time:** `as_of` is pinned (default 2026-12-12, env `VERIDIA_AS_OF`, or per request) rather than "today", so a request is
reproducible. Every answer states the date it used.

## Data cleaning (full report: `python -m veridia_match quality`)
| Found in the CSV | Treatment |
|---|---|
| 10 manufacturer IDs used by two different companies | Both kept; second gets key `ID~2`; both flagged and the buyer is warned |
| 10 rows with no lead time | Unknown, never 0. With a deadline they go to `needs_confirmation` |
| 10 on-time % values over 100 (up to 142.6) | Replaced by the lower bound of the firm's own A/B/C rating band; flagged |
| 172 rows where export experience exceeds company age | Recorded; deliberately not used in scoring |
| One expiry date for all of a firm's certificates | Assumed to apply to all; stated as an assumption |

## Several buyers calling separately
`match-many` / `POST /match-many` coordinate buyers sent together. For buyers who call `POST /match` one by one, add an explicit
`label`: the request is remembered for 15 minutes (in memory only), matched against the other live labelled requests, and
the answer lists `coordination` and `provenance.coordinated_with`. The web page adds an anonymous label per browser tab, so people
using it at the same time are coordinated too. Without a label the answer is pure and never depends on anyone
else. Re-sending a label replaces the old request (change of mind). Each answer is computed from one consistent snapshot of the live buyers, so two buyers arriving at the same instant are handled as if
one came just before the other: the later one sees the earlier one, and the earlier one sees the later one the next time it asks.
This is advice, not a guaranteed allocation: nothing is locked or reserved. Labels must be unique per buyer.

## AI (optional, off unless `ANTHROPIC_API_KEY` is set)
1. Plain-English intake (`ask`, web page): model output is untrusted, unknown fields are dropped, then it passes the same validator; always echoes "I understood ...".
2. Narration: AI paragraph is accepted only if every number in it appears in the result; otherwise a template is used.
Both fall back to deterministic code. Key comes from the environment only (see `.env.example`). Tested with a stand-in model; run
`python scripts/live_ai_check.py` with your own key to check it against a real one.

## Layout
```
src/veridia_match/  config.py vocab.py models.py data.py engine.py contention.py active.py intake.py server.py cli.py
tests/              133 tests (data, validation, rules vs independent oracle, two buyers, AI guard rails, live server + concurrency)
scripts/            mutation_check.sh (breaks the code 14 ways; tests must catch each)
                    sensitivity.py (are the rankings stable if the weights change?)
                    live_ai_check.py (run the AI features once against a real model; needs your key)
logs/               captured output of every command above
NOTE.md             the two-page design note
```
