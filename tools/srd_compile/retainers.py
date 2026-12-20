"""Parser for the SRD's Retainers page → `retainers.json`.

One table: Retainer Hiring Reactions, five 2d6 bands with open outer bands, as the monster
reaction table in `combat_tables.py` has. Hazard: the last band's result, `Offer accepted, +1
loyalty`, carries a second fact after a comma, which compiles to the band's `loyalty_modifier`
rather than to a result of its own.
"""

import re
from pathlib import Path

from .pipetable import tables_after_heading

SOURCE_PAGE = "Retainers.md"

# The printed result text, before any loyalty clause → the HiringReaction wire value.
_HIRING_RESULTS = {
    "Ill will": "ill_will",
    "Offer refused": "refused",
    "Roll again": "roll_again",
    "Offer accepted": "accepted",
}

_LOYALTY_CLAUSE = re.compile(r"([+-]\d+) loyalty")


def compile_retainers(srd_dir: Path) -> dict[str, object]:
    """Compile the retainer tables into the `retainers.json` structure (sans `_meta`).

    Args:
        srd_dir: The directory holding the scraped SRD markdown.

    Returns:
        The raw dict ready for `RetainerTables` validation.
    """
    page = (srd_dir / SOURCE_PAGE).read_text(encoding="utf-8")
    return {"hiring_reactions": {"bands": _parse_hiring_reactions(page)}}


def _parse_hiring_reactions(page: str) -> list[dict[str, object]]:
    table = tables_after_heading(page, "Applicant Reactions")[0]
    if table[0] != ["2d6", "Result"]:
        raise ValueError(f"unexpected hiring reaction table header: {table[0]}")
    bands = []
    for label, text in table[1:]:
        printed, _, clause = text.partition(", ")
        if printed not in _HIRING_RESULTS:
            raise ValueError(f"unknown hiring reaction result {text!r}")
        band: dict[str, object] = {"label": label, "text": text, "result": _HIRING_RESULTS[printed]}
        if clause:
            match = _LOYALTY_CLAUSE.fullmatch(clause)
            if match is None:
                raise ValueError(f"unparseable hiring reaction clause {clause!r} in {text!r}")
            band["loyalty_modifier"] = int(match[1])
        if label.endswith("or less"):
            band["max_total"] = int(label.split()[0])
        elif label.endswith("or more"):
            band["min_total"] = int(label.split()[0])
        else:
            low, high = label.split("–")
            band["min_total"], band["max_total"] = int(low), int(high)
        bands.append(band)
    if len(bands) != 5:
        raise ValueError(f"expected 5 hiring reaction bands, found {len(bands)}")
    return bands
