"""Plain words for the placeholder payment ratings (UXF-5). One table for the case view, the draft narrative and
the response package, so no rendered narrative or package shows a raw rating code.

The codes and their buckets come from `payment_rating_map` (synthetic placeholder, verified=false, U6); these
words describe those placeholder buckets only and are not Metro 2 values.
"""
from __future__ import annotations

RATING_WORDS = {"PH_R0_CURRENT": "Current", "PH_R30": "30 days late", "PH_R60": "60 days late",
                "PH_R90": "90 days late", "PH_R120": "120 days late", "PH_R150": "150 days late",
                "PH_R180P": "180+ days late"}
RATING_NOTE = "Rating labels are placeholders until the Metro 2 mapping is verified."


def rating_words(code) -> str:
    """Plain words for a placeholder payment rating. Single-digit demo codes read as 30-day buckets. An
    unknown code is shown as it is (never guessed)."""
    if code is None or code == "":
        return "—"
    if code in RATING_WORDS:
        return RATING_WORDS[code]
    if isinstance(code, str) and code.isdigit() and len(code) == 1:
        return "Current" if code == "0" else f"{int(code) * 30} days late"
    return str(code)
