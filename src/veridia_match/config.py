"""All tunable numbers live here, so a reviewer can see every judgement call in one place."""
from __future__ import annotations

import os
from datetime import date

ENGINE_VERSION = "1.0.0"

# --- Time -------------------------------------------------------------------
# The "as of" date decides whether a certificate is still valid. It is PINNED
# (not datetime.now()) so the same request always gives the same answer, today
# and in a test next year. Every response echoes the date it used. Override with
# the VERIDIA_AS_OF env var or a per-request `as_of`. Bump this when the
# dataset is refreshed.
DEFAULT_AS_OF = date.fromisoformat(os.environ.get("VERIDIA_AS_OF", "2026-12-12"))
STALE_DATA_DAYS = 90          # warn if as_of is this far past the newest audit in the data

# --- Request defaults and sanity limits -------------------------------------
DEFAULT_HORIZON_MONTHS = 12   # a "few thousand over time" buyer needs certs to last the programme
DEFAULT_TOP_N = 5
MAX_QUANTITY = 10_000_000     # above this we assume a typo and ask, rather than return nonsense
MAX_LEAD_WEEKS = 104
MAX_TEXT_LEN = 2000           # free-text intake limit

# --- Scoring (all factors are scaled 0..1, independent of the other candidates,
# so a manufacturer's score does not change just because the pool changed) ----
LEAD_REF_WEEKS = 16           # speed reference when the buyer gave no deadline
ON_TIME_FLOOR = 75.0          # on-time % that scores 0; 100% scores 1
AUDIT_FULL_STALE_MONTHS = 24  # audit this old scores 0
AUDIT_WARN_MONTHS = 18        # warn above this
CAPACITY_RATIO_FULL = 4.0     # capacity 4x the need scores 1; exactly the need scores 0

# Priority presets. Weights of factors that do not apply (e.g. certificate
# runway when no certificate was requested) are dropped and the rest re-scaled.
WEIGHTS = {
    "balanced":    {"speed": 0.30, "reliability": 0.30, "cert_runway": 0.15, "capacity": 0.15, "audit": 0.10},
    "speed":       {"speed": 0.50, "reliability": 0.20, "cert_runway": 0.10, "capacity": 0.10, "audit": 0.10},
    "reliability": {"speed": 0.15, "reliability": 0.50, "cert_runway": 0.15, "capacity": 0.10, "audit": 0.10},
}

# When the reported on-time % is impossible (>100) we fall back to the LOWER
# bound of the manufacturer's own A/B/C delivery-rating band (conservative).
RATING_FALLBACK = {"A": 95.0, "B": 90.0, "C": 78.0}

# --- Shortlist-coordination --------------------------------------------------
MAX_COORDINATION_PASSES = 5
