"""Local PDF text, direct statements and page-linked intake evidence."""

import hashlib
import json
import re
from datetime import datetime
from io import BytesIO

from pypdf import PdfReader

from .models import DocumentPage, EvidenceItem, ParsedDocument, ProjectRecord


LABELS = {
    "project_name": ("project name", "project title"),
    "project_number": (
        "project number",
        "project number (t.dot)",
        "project number (tdot)",
        "pm order",
    ),
    "project_type": ("project type", "work type description"),
    "project_manager": ("project manager",),
    "core_team": ("core team members",),
    "scope": ("project scope", "scope of work"),
    "materials": ("long-lead material", "long lead material"),
    "project_start": ("project start date",),
    "project_completion": ("project completion date",),
    "construction_finish": ("construction finish", "construction completion date"),
    "outage_phases": ("outage phases",),
    "in_service_date": ("in service date", "in-service date"),
    "voltage_kv": ("voltage (kv)", "operating voltage (kv)"),
    "affected_locations": (
        "affected locations",
        "locations affected",
        "structures to replace",
        "structures to be replaced",
        "structures in project scope",
    ),
    "circuit_structures": (
        "total circuit structures",
        "existing circuit structures",
        "circuit total",
    ),
    "line_miles": ("line miles", "line mileage", "route length (mi)"),
    "construction_start": (
        "construction start",
        "construction start date",
        "start of construction",
    ),
    "target_ifc": ("target ifc", "issued for construction date", "target ifc date"),
}
BY_LABEL = {label: field for field, labels in LABELS.items() for label in labels}
DATE_FIELDS = {
    "construction_start",
    "target_ifc",
    "project_start",
    "project_completion",
    "construction_finish",
    "in_service_date",
}
COUNT = r"(?:\d{1,3}(?:,\d{3})+|\d+)"


def parse_value(field, literal):
    """Convert only a complete literal in the declared field's units."""
    if literal.strip().casefold() in {"tbd", "unknown", "to be determined", "n/a", ""}:
        return None
    if field in DATE_FIELDS:
        for fmt in (
            "%Y-%m-%d",
            "%m/%d/%Y",
            "%B %d, %Y",
            "%b %d, %Y",
            "%d %B %Y",
            "%d %b %Y",
        ):
            try:
                return datetime.strptime(literal, fmt).date().isoformat()
            except ValueError:
                continue
        return None
    if field in {"affected_locations", "circuit_structures"}:
        return int(literal.replace(",", "")) if re.fullmatch(COUNT, literal) else None
    if field in {"line_miles", "voltage_kv"}:
        unit = r"(?:mi|miles?)" if field == "line_miles" else "kv"
        m = re.fullmatch(rf"({COUNT}(?:\.\d+)?)\s*(?:{unit})?", literal, re.I)
        if m:
            number = float(m[1].replace(",", ""))
            if number > 0:
                return number
        return None
    return literal.strip() or None


def direct_statements(body):
    """Small offline path for direct assertions and single-record tables."""
    lines = body.splitlines()
    for i, raw in enumerate(lines):
        line = raw.strip()
        cells = [s.strip() for s in re.split(r"\s*\|\s*|\s{2,}", line.strip("|"))]
        header = [BY_LABEL.get(s.casefold()) for s in cells]
        if len(cells) > 1 and all(header) and i + 1 < len(lines):
            # Header and data must describe one complete record. Never shift a blank cell.
            for j, row in enumerate(lines[i + 1 :], i + 1):
                vals = [
                    s.strip()
                    for s in re.split(r"\s*\|\s*|\s{2,}", row.strip().strip("|"))
                ]
                if len(vals) != len(header):
                    break
                parsed = [parse_value(k, v) for k, v in zip(header, vals)]
                if None in parsed:
                    break
                for field, value in zip(header, parsed):
                    yield field, value, "\n".join(lines[i : j + 1])
            continue
        pair = line.split(":", 1) if ":" in line else cells
        if len(pair) == 2 and (field := BY_LABEL.get(pair[0].strip().casefold())):
            value = parse_value(field, pair[1].strip())
            if value is not None:
                yield field, value, line
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            clause = sentence.rstrip(".").strip()
            for field, pattern in (
                (
                    "affected_locations",
                    rf"(?:the (?:project|work|scope) (?:affects|covers)|work is required at) ({COUNT}) (?:locations|structures|sites)",
                ),
                (
                    "circuit_structures",
                    rf"(?:the )?(?:full |entire )?circuit (?:has|contains) ({COUNT}) structures",
                ),
                (
                    "construction_start",
                    r"construction (?:starts|begins|is scheduled to begin) (?:on )?(.+)",
                ),
            ):
                match = re.fullmatch(pattern, clause, re.I)
                if match and (value := parse_value(field, match[1])) is not None:
                    yield field, value, sentence


class DocumentParser:
    def parse(self, data: bytes, name: str) -> ParsedDocument:
        if len(data) > 20 * 1024 * 1024:
            raise ValueError("PDF exceeds the 20 MB local intake limit.")
        if not data.startswith(b"%PDF-"):
            raise ValueError("Select a PDF document.")
        try:
            reader = PdfReader(BytesIO(data))
            if reader.is_encrypted:
                raise ValueError("Encrypted PDFs require an unlocked copy.")
            if len(reader.pages) > 100:
                raise ValueError("PDF exceeds the 100-page intake limit.")
            pages, warnings = [], []
            for i, page in enumerate(reader.pages, 1):
                try:
                    text = (
                        page.extract_text(
                            extraction_mode="layout", layout_mode_space_vertically=False
                        )
                        or page.extract_text()
                        or ""
                    )
                except Exception:
                    text = ""
                    warnings.append(
                        f"Page {i}: text extraction failed. Review the original page."
                    )
                pages.append(DocumentPage(page=i, text=text))
                if not re.search(r"[^\W\d_]{2}", text):
                    warnings.append(
                        f"Page {i}: no readable text. This page may be scanned or blank. Enter relevant facts manually."
                    )
                elif page.images.keys():
                    warnings.append(
                        f"Page {i}: contains images and text. Review image content manually."
                    )
            digest = hashlib.sha256(data).hexdigest()
            return ParsedDocument(
                document_id=digest,
                sha256=digest,
                name=name,
                pages=pages,
                warnings=warnings,
            )
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(
                "Could not parse PDF; use manual entry or an unlocked PDF."
            ) from exc


class FactExtractor:
    version = "aa-intake-4"

    @staticmethod
    def alternative_pages(document):
        # A section title can qualify a whole table, including rows on the next page.
        # Preserve those facts for review until the document identifies the current scope.
        result = set()
        alternative = False
        for page in document.pages:
            for line in page.text.splitlines():
                title = line.strip().rstrip(":")
                if re.fullmatch(
                    r"(?:rejected|superseded|previous) (?:scope|proposal|alternative).*|(?:alternative|option)(?:\s+[A-Z0-9]+)?(?:\s*[-:–].*)?",
                    title,
                    re.I,
                ):
                    alternative = True
                elif re.fullmatch(
                    r"(?:approved|selected|current) (?:scope|alternative|project|proposal)",
                    title,
                    re.I,
                ):
                    alternative = False
                if alternative and title:
                    result.add(page.page)
        return result

    def extract(self, document: ParsedDocument) -> list[EvidenceItem]:
        facts = []
        active_section = None
        for page in document.pages:
            # AA sections can continue across a page break. Keep separate quotes per page.
            body = page.text
            for match in re.finditer(
                r"(?im)^[ \t]*design (?:timing constraint|staging requirement)[ \t]*:[ \t]*([^\r\n]+)",
                body,
            ):
                if match[1].strip().casefold().rstrip(".") not in {
                    "none",
                    "n/a",
                    "tbd",
                    "unknown",
                }:
                    value = json.dumps(
                        dict(section="Design timing constraint", text=match[1].strip())
                    )
                    facts.append(
                        self._fact(
                            document,
                            page.page,
                            "aa_timing_constraints",
                            value,
                            match[0].strip(),
                            "proposed",
                        )
                    )
            for line in re.finditer(
                r"(?im)^[ \t]*(?:project[ \t]+)?(risk|critical[ \t]+path(?:[ \t]+driver)?)[ \t]*:[ \t]*([^\r\n]+)",
                body,
            ):
                description = line[2].strip()
                if description.casefold().rstrip(".") in (
                    "none",
                    "n/a",
                    "unknown",
                    "tbd",
                    "no known risks",
                    "none identified",
                ):
                    continue
                value = json.dumps(
                    dict(description=description, likelihood="", mitigation="")
                )
                field = (
                    "aa_risks" if line[1].casefold() == "risk" else "aa_critical_paths"
                )
                facts.append(
                    self._fact(
                        document, page.page, field, value, line[0].strip(), "proposed"
                    )
                )
            for field, value, quote in direct_statements(body):
                facts.append(
                    self._fact(document, page.page, field, value, quote, "proposed")
                )
                if field == "project_name":
                    voltages = re.findall(
                        r"(?<![\d./])(\d+(?:\.\d+)?)\s*kV\b", value, re.I
                    )
                    if (
                        len(set(voltages)) == 1
                        and "/" not in value
                        and float(voltages[0]) > 0
                    ):
                        facts.append(
                            self._fact(
                                document,
                                page.page,
                                "voltage_kv",
                                float(voltages[0]),
                                quote,
                                "proposed",
                                "kV",
                            )
                        )
            for match in re.finditer(
                r"(?im)^\s*(?:HFTD|high fire.threat district)[ \t:–-]*(?:tier[ \t-]*)?([123])\s*$",
                body,
            ):
                facts.append(
                    self._fact(
                        document,
                        page.page,
                        "hftd_tier",
                        match[1],
                        match[0].strip(),
                        "proposed",
                    )
                )
            # A numbered AA section and a plain narrative heading have the same
            # meaning. Split only at headings and keep the original page span.
            blocks = re.split(
                r"(?im)^[ \t]*((?:[a-z]\)[ \t]+[^\r\n]+)|"
                r"(?:(?:\d+[.)][ \t]+)?(?:full project scope|scope of work|project scope|work scope|"
                r"procurement|material procurement|submitted milestones|milestones|completion timeline|"
                r"issues and risks|project risks|assumptions))[ \t]*:?)[ \t]*\r?$",
                body,
            )
            for index in range(0, len(blocks), 2):
                if index:
                    heading = blocks[index - 1].casefold()
                    if any(
                        title in heading
                        for title in ("project scope", "scope of work", "work scope")
                    ):
                        active_section = "Full project scope"
                    elif "completion timeline" in heading or "milestone" in heading:
                        active_section = "Submitted milestones"
                    elif (
                        "procurement" in heading
                        or "long lead time materials risk" in heading
                    ):
                        active_section = "Procurement"
                    else:
                        active_section = None
                quote = blocks[index].strip()
                if active_section and quote:
                    value = json.dumps(dict(section=active_section, text=quote))
                    facts.append(
                        self._fact(
                            document, page.page, "aa_passages", value, quote, "proposed"
                        )
                    )
                    if index and active_section == "Full project scope":
                        facts.append(
                            self._fact(
                                document, page.page, "scope", quote, quote, "proposed"
                            )
                        )
            section = re.search(
                r"(?ims)^\s*(?:[A-Z]\)\s*)?(?:Issues and Risks|Project Risks|Risks)\s*:?\s*$(.*?)(?=^\s*[A-Z]\) |\Z)",
                page.text,
            )
            if section:
                for row in re.finditer(
                    r"(?ms)^\s*\d+[.)]\s+(.+?)\s+([HML])\s+(.+?)(?=^\s*\d+[.)]\s|\Z)",
                    section[1],
                ):
                    description, likelihood, mitigation = row.groups()
                    value = json.dumps(
                        dict(
                            description=" ".join(description.split()),
                            likelihood={"H": "High", "M": "Medium", "L": "Low"}[
                                likelihood
                            ],
                            mitigation=" ".join(mitigation.split()),
                        )
                    )
                    facts.append(
                        self._fact(
                            document,
                            page.page,
                            "aa_risks",
                            value,
                            row[0].strip(),
                            "proposed",
                        )
                    )
        return facts

    @staticmethod
    def _fact(doc, page, field, value, text, status, units=None):
        key = hashlib.sha256(
            f"{doc.document_id}:{page}:{field}:{value}:{text}".encode()
        ).hexdigest()[:24]
        return EvidenceItem(
            evidence_id=key,
            field=field,
            value=value,
            units=units,
            original_text=text,
            origin="document",
            document_id=doc.document_id,
            page=page,
            status=status,
        )


def apply_facts(project: ProjectRecord, facts):
    """Build a typed project without altering the original evidence."""
    values = project.model_dump()
    for fact in facts:
        if fact.field in (
            "aa_risks",
            "aa_critical_paths",
            "aa_timing_constraints",
            "aa_passages",
        ):
            field = {
                "aa_critical_paths": "aa_risks",
                "aa_timing_constraints": "aa_passages",
            }.get(fact.field, fact.field)
            if not any(row["evidence_id"] == fact.evidence_id for row in values[field]):
                values[field].append(
                    {**json.loads(fact.value), "evidence_id": fact.evidence_id}
                )
        elif fact.field == "materials":
            if not any(
                item["name"].casefold() == fact.value.casefold()
                for item in values["materials"]
            ):
                values["materials"].append({"name": fact.value})
        else:
            values[fact.field] = fact.value
    return type(project).model_validate(values)


def autofill_candidates(evidence):
    """Independent readers must agree before a scalar can be prefilled."""
    grouped = {}
    for fact in evidence:
        if (
            fact.origin == "document"
            and fact.status == "proposed"
            and fact.value is not None
        ):
            grouped.setdefault(fact.field, []).append(fact)
    rows = (
        grouped.pop("aa_risks", [])
        + grouped.pop("aa_critical_paths", [])
        + grouped.pop("aa_timing_constraints", [])
        + grouped.pop("aa_passages", [])
        + grouped.pop("materials", [])
    )
    return rows + [
        next((f for f in facts if not f.reason), facts[0])
        for field, facts in grouped.items()
        if len({fact.value for fact in facts}) == 1
    ]
