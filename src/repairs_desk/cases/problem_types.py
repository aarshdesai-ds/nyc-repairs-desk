"""The list of problem types a tenant can report, and how urgent each is.

Run this file to rebuild data/problem_types.json from the city's data.
"""

import json
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[3]
COMPLAINTS_FILE = PROJECT_DIR / "data" / "complaints_sample.json"
CATALOG_FILE = PROJECT_DIR / "data" / "problem_types.json"

URGENCY_ORDER = ["NON EMERGENCY", "EMERGENCY", "IMMEDIATE EMERGENCY"]

NOT_FOR_TENANTS = {
    "PLUMBING | WATER SUPPLY | NO HOT WATER",
    "GENERAL | TENANT HARASSMENT | HARASSMENT",
    "LINE OF TRAVEL | LINE OF TRAVEL | SCD SURVEY RESULTS",
}

EXTRA_TYPES = {
    "HEAT/HOT WATER | APARTMENT ONLY | HEAT ON IN SUMMER": "IMMEDIATE EMERGENCY",
    "HEAT/HOT WATER | ENTIRE BUILDING | HEAT ON IN SUMMER": "IMMEDIATE EMERGENCY",
    "OUTSIDE BUILDING | ROOF DOOR/HATCH | NAILED OR LOCKED SHUT": "IMMEDIATE EMERGENCY",
    "SAFETY | SPRINKLER | NO WATER": "IMMEDIATE EMERGENCY",
    "FLOORING/STAIRS | STAIRS | LANDING PLATFORM MISSING": "IMMEDIATE EMERGENCY",
    "WATER LEAK | HEAVY FLOW | AFFECTING STRUCTURAL STABILITY": "IMMEDIATE EMERGENCY",
    "SAFETY | SPRINKLER | SPRINKLER PAINTED": "EMERGENCY",
    "ELECTRIC | LIGHTING | SMOKING OR SPARKING": "EMERGENCY",
    "PLUMBING | BOILER | SMOKING OR FUMES": "EMERGENCY",
    "GENERAL | SIGNAGE MISSING | FLOOR NUMBER": "NON EMERGENCY",
    "GENERAL | SIGNAGE MISSING | SMOKE DETECTOR": "NON EMERGENCY",
    "GENERAL | SIGNAGE MISSING | CARBON MONOXIDE DETECTOR": "NON EMERGENCY",
    "GENERAL | SIGNAGE MISSING | BOILER ROOM KEY": "NON EMERGENCY",
    "ELECTRIC | OUTLET/SWITCH | MISSING COVER PLATE": "NON EMERGENCY",
    "ELECTRIC | WIRING | FUSE BLOWS OUT": "NON EMERGENCY",
    "ELECTRIC | WIRING | FRAYED": "NON EMERGENCY",
    "PLUMBING | SEWER | BROKEN OR BLOCKED DRAIN": "NON EMERGENCY",
}

def label(problem):
    """Write a problem type as one piece of text.

    Args:
        problem: A city row or a golden dataset issue.

    Returns:
        The three parts joined, e.g. "PLUMBING | TOILET | NO WATER".
    """
    return f"{problem['major_category']} | {problem['minor_category']} | {problem['problem_code']}"

def build_catalog(rows):
    """List every problem type a tenant could report, with its urgency.

    Starts from EXTRA_TYPES, which are missing from the sample, and
    leaves out NOT_FOR_TENANTS. If a type has more than one urgency, the
    most serious one is kept.

    Args:
        rows: The city's complaint rows, one for each problem.

    Returns:
        A dict of label to urgency.
    """
    catalog = {**EXTRA_TYPES}
    for row in rows:
        row_label = label(row)
        if row_label in NOT_FOR_TENANTS:
            continue
        if row_label not in catalog:
            catalog[row_label] = row['type']
        else:
            existing_urgency = catalog[row_label]
            new_urgency = row['type']
            if URGENCY_ORDER.index(existing_urgency) < URGENCY_ORDER.index(new_urgency):
                catalog[row_label] = new_urgency

    return catalog

def load_catalog(path):
    """Read the saved catalog.

    Args:
        path: Path to the JSON file, e.g. data/problem_types.json.

    Returns:
        A dict of label to urgency.
    """
    with open(path, encoding= "utf-8") as f:
        catalog = json.load(f)
    return catalog

def main():
    """Build the catalog from the city's data and save it to CATALOG_FILE."""
    with open(COMPLAINTS_FILE, encoding="utf-8") as f:
        complaints = json.load(f)
    catalog = build_catalog(complaints)
    with open(CATALOG_FILE, "w", encoding= "utf-8") as f:
        json.dump(catalog, f, indent=2, sort_keys=True)
    print(f"Saved {len(catalog)} problem types to {CATALOG_FILE.name}")

if __name__ == "__main__":
    main()
    