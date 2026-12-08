"""Recover explicit conductor facts with page evidence and retain competing values."""

import re
from collections import defaultdict

from ..intake import FactExtractor
from .inputs import Material, Option


MEASUREMENTS = {
    "10": (r"(?:required|requested) capacity increase", "%"),
    "11": (r"(?:existing )?structures in good health", "%"),
    "12": (r"(?:existing )?foundations in good health", "%"),
    "13": (r"spans with (?:existing )?clearance limitations", "%"),
    "19": (r"(?:maximum|longest) span(?: length)?", r"(?:ft|feet)"),
    "20": (r"(?:maximum|tallest) structure(?: height)?", r"(?:ft|feet)"),
}


def extract_conductor(document, reference):
    facts = []
    matches = defaultdict(list)
    lookup = {name.casefold(): name for name in reference["catalog"]}

    def record(key, value, page, quote):
        fact = FactExtractor._fact(
            document, page, "conductor." + key, value, quote, "proposed"
        )
        if any(f.evidence_id == fact.evidence_id for f in matches[key]):
            return
        facts.append(fact)
        matches[key].append(fact)

    for page in document.pages:
        for line in page.text.splitlines():
            line = line.strip()
            rating = re.fullmatch(
                r"required (summer|winter) (?:ampacity|rating)\s*:\s*([\d,]+(?:\.\d+)?)\s*(?:a|amps?)",
                line,
                re.I,
            )
            if rating:
                amps = float(rating[2].replace(",", ""))
                if amps > 0:
                    record("season", rating[1].lower(), page.page, line)
                    record("amps", amps, page.page, line)
            spec = re.fullmatch(
                r"(specified|baseline|candidate) conductor\s*:\s*(.+)", line, re.I
            )
            if spec:
                value = spec[2].strip()
                key = "candidate" if spec[1].lower() == "candidate" else "baseline"
                record(key, lookup.get(value.casefold(), value), page.page, line)
            vendor = re.fullmatch(
                r"(?:baseline |specified )?conductor supplier\s*:\s*(.+)", line, re.I
            )
            if vendor:
                record("supplier", vendor[1].strip(), page.page, line)
            for row, (prefix, unit) in MEASUREMENTS.items():
                numeric = re.fullmatch(
                    prefix + r"\s*:\s*(\d[\d,]*(?:\.\d+)?)\s*" + unit, line, re.I
                )
                if numeric:
                    number = float(numeric[1].replace(",", ""))
                    if unit == "%" and row != "10" and number > 100:
                        continue
                    limits = reference["screening_thresholds"][row]
                    meets = (
                        number > limits["above"]
                        if "above" in limits
                        else limits["min"] <= number <= limits["max"]
                    )
                    record(
                        "answer." + row,
                        "yes" if meets else "no",
                        page.page,
                        line,
                    )
            for q in reference["questions"]:
                question = q["question"].split("?")[0].strip()
                answer = re.fullmatch(
                    re.escape(question) + r"\?\s*[:–-]?\s*(yes|no|n/a)", line, re.I
                )
                if answer:
                    record(
                        "answer." + str(q["row"]),
                        answer[1].lower().replace("/", ""),
                        page.page,
                        line,
                    )

    return facts


def populate_conductor(project, facts):
    matches = defaultdict(list)
    for fact in facts:
        if fact.field.startswith("conductor."):
            matches[fact.field.removeprefix("conductor.")].append(fact)

    def unique(key):
        values = {f.value for f in matches[key]}
        return next(iter(values)) if len(values) == 1 else None

    # A rating and its season are a single requirement. An ambiguous pair stays open.
    if unique("season") and unique("amps"):
        project.conductor.season = unique("season")
        project.conductor.amps = unique("amps")
    baseline = unique("baseline")
    if baseline:
        active = next(
            (m for m in project.materials if m.name.casefold() == baseline.casefold()),
            None,
        )
        if active is None:
            generic = [
                m
                for m in project.materials
                if m.name.casefold() in ("conductor", "line conductor")
            ]
            active = generic[0] if len(generic) == 1 else Material(name=baseline)
            if len(generic) != 1:
                project.materials.append(active)
        active.specification = baseline
        if unique("supplier"):
            active.supplier = unique("supplier")
        project.conductor.current_material = active.name
    names = {o.name.casefold() for o in project.conductor.options}
    for f in matches["candidate"]:
        if f.value.casefold() not in names:
            project.conductor.options.append(Option(name=f.value))
            names.add(f.value.casefold())
