"""Load the operational rulebook and preserve its edition for each forecast."""

import json
from hashlib import sha256
from pathlib import Path


POLICY_FIELDS = (
    "version",
    "rates",
    "offsets",
    "reserve_weeks",
    "readiness_weeks",
    "allowance_weeks",
    "calendar",
)


def load_reference(folder: Path):
    folder = Path(folder)
    if not folder.is_dir():
        raise FileNotFoundError(
            "Install the private forecast-rules directory or set PGE_RULEBOOK_DIR."
        )
    digests = {}

    def read(name):
        raw = (folder / name).read_bytes()
        digests[name] = sha256(raw).hexdigest()
        return json.loads(raw)

    policy = read("engineering-policy.json")
    try:
        return {
            **{key: policy[key] for key in POLICY_FIELDS},
            "advanced_review_hours_per_location": policy[
                "advanced_review_hours_per_location"
            ],
            "format_version": 1,
            "contracting_lead_months": policy.get("contracting_lead_months"),
            "register": policy["register"],
            "catalog": read("supplier-leads.json"),
            "historical_leads": policy.get("historical_leads", []),
            "conductor": read("conductor-catalog.json"),
            "digests": digests,
        }
    except KeyError as exc:
        raise ValueError(f"Missing engineering policy field {exc.args[0]}.") from exc


def operational_rules(snapshot):
    """Keep historical numeric inputs while retiring the old design-document register."""
    if snapshot.get("format_version") == 1:
        return snapshot
    return {
        **{key: snapshot[key] for key in POLICY_FIELDS},
        # This was a fixed validator in the original application edition.
        "advanced_review_hours_per_location": {"min": 2, "max": 4},
        "format_version": 1,
        "register": [],
        "catalog": snapshot["catalog"],
        "conductor": snapshot["conductor"],
        "digests": {},
    }
