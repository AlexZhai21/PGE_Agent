"""Only unambiguous editing commands become changes; everything else needs clarification."""

import re


def chat_patch(message, affected_locations=None):
    value = message.strip().lower().strip(".")
    scope = re.fullmatch(
        r"(?:(?:set |change |confirm )?(?:project |confirmed )?work type(?: to| is|:) |"
        r"all (?:(\d+) )?(?:affected )?(?:locations|structures|sites) (?:include|have) )(.+)",
        value,
    )
    if scope:
        if scope[1] and int(scope[1]) != affected_locations:
            raise ValueError(
                "That count differs from the confirmed affected count. Confirm the project-wide scope first."
            )
        parts = re.split(r"\s*(?:,\s*(?:and\s+)?|\+|\band\b)\s*", scope[2])
        terms = {
            "t-line": "line",
            "transmission": "line",
            "transmission line": "line",
            "distribution": "distribution",
            "fiber": "fiber",
        }
        if len(parts) == 1:
            parts[0] = parts[0].removesuffix(" only")
        components = frozenset(terms.get(term, term) for term in parts)
        work_types = {
            frozenset(["line"]): "transmission",
            frozenset(["line", "distribution"]): "distribution",
            frozenset(["line", "distribution", "fiber"]): "distribution_fiber",
        }
        if components in work_types:
            return {"interface": work_types[components]}
        raise ValueError(
            "Which work type applies to all affected locations? Use Refine the workload to confirm the scope."
        )
    patterns = [
        (
            r"(?:change |set |update )?(?:the )?(?:affected (?:location )?count|affected locations)(?: to| is| =)? (\d+)",
            "affected_locations",
            int,
        ),
        (r"(?:use |assume )?(\d+) affected locations", "affected_locations", int),
        (
            r"(?:change |set |move )?(?:the )?construction(?: start(?: date)?)?(?: to| is| =)? (\d{4}-\d{2}-\d{2})",
            "construction_start",
            str,
        ),
        (
            r"(?:change |set )?(?:the )?complexity(?: to| is| =)? (standard|high|very high)",
            "complexity",
            lambda s: s.replace(" ", "_"),
        ),
        (r"(?:assume |use )?(\d+) engineers?(?: are available)?", "engineers", int),
        (
            r"(?:assume |use )?(\d+) (?:independent )?(?:qc )?reviewers?(?: are available)?",
            "reviewers",
            int,
        ),
    ]
    for pattern, key, convert in patterns:
        match = re.fullmatch(pattern, value)
        if match:
            return {key: convert(match[1])}
    raise ValueError(
        "Specify one change, e.g. “Change affected locations to 45” or “Move construction to 2029-04-01”. Use Review inputs for other changes."
    )
