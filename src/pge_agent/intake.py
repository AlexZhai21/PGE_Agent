"""Conservative labeled-field suggestions; documents are data, never instructions."""
import hashlib
import json
import re
from datetime import datetime
from io import BytesIO
from uuid import uuid4

from pypdf import PdfReader

from .models import DocumentPage, EvidenceItem, ParsedDocument, ProjectRecord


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
                text = page.extract_text() or ""
                pages.append(DocumentPage(page=i, text=text))
                if len(text.strip()) < 250:
                    warnings.append(f"Page {i}: little extractable text; review images or enter information manually.")
            digest = hashlib.sha256(data).hexdigest()
            return ParsedDocument(document_id=digest, sha256=digest, name=name,
                                  pages=pages, warnings=warnings)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("Could not parse PDF; use manual entry or an unlocked PDF.") from exc


class FactExtractor:
    version = "aa-intake-3"
    patterns = {
        "project_type": r"(?m)^\s*Project Type:[ \t]*([^\r\n]+)",
        "materials": r"(?m)^\s*Long[- ]lead material:[ \t]*([^\r\n]+)",
        "affected_locations": r"\b(?:affected locations|structures (?:to (?:be )?replace(?:d)?|in project scope)):[ \t]*(\d+)\b",
        "circuit_structures": r"\b(?:total circuit structures|existing circuit structures):[ \t]*(\d+)\b",
        "line_miles": r"\b(?:line miles|line mileage):[ \t]*(\d+(?:\.\d+)?)",
        "hftd_tier": r"\b(?:HFTD|high fire.threat district)[ \t:–-]*(?:tier[ \t-]*)?([123])\b",
        "construction_start": r"\bConstruction Start(?: Date)?[ \t]*:[ \t]*(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})",
        "target_ifc": r"\b(?:Target IFC|Issued for Construction)(?: Date)?[ \t]*:[ \t]*(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})",
        "scope": r"(?im:^\s*[A-Z]\) Project Scope \(Full Project\)[ \t]*\r?\n)[ \t]*([^\r\n]+(?:\r?\n(?![ \t]*\r?\n)[^\r\n]+)*)",
        "project_name": r"Project Name:\s*([^\n\r]+)",
        "project_number": r"Project Number\s*\(T\.?Dot\):\s*(T\.\d+)",
        "project_manager": r"Project Manager:\s*(.*?)(?=Core Team|\n|\r)",
        "core_team": r"Core Team Members:\s*([^\n\r]+)",
        "project_start": r"Project Start Date:\s*(\d{1,2}/\d{1,2}/\d{4})",
        "project_completion": r"Project Completion Date:\s*(\d{1,2}/\d{1,2}/\d{4})",
        "in_service_date": r"In Service Date\s*\d?\s*:\s*(\d{1,2}/\d{1,2}/\d{4})",
    }

    def extract(self, document: ParsedDocument) -> list[EvidenceItem]:
        facts = []
        active_section = None
        for page in document.pages:
            # AA sections can continue across a page break. Keep separate quotes per page.
            body = re.split(r"(?im)^.*SCALABLE & SUSTAINABLE.*\n", page.text, maxsplit=1)[-1]
            blocks = re.split(r"(?m)^[ \t]*[A-Z]\)[ \t]+([^\r\n]+)", body)
            for index in range(0, len(blocks), 2):
                if index:
                    heading = blocks[index-1].casefold()
                    if "project scope (full project)" in heading:
                        active_section = "Full project scope"
                    elif "completion timeline" in heading or "milestone" in heading:
                        active_section = "Submitted milestones"
                    elif "long lead time materials risk" in heading:
                        active_section = "Procurement"
                    else:
                        active_section = None
                quote = blocks[index].strip()
                if active_section and quote:
                    value = json.dumps(dict(section=active_section, text=quote))
                    facts.append(self._fact(document, page.page, "aa_passages", value, quote, "proposed"))
            section = re.search(r"(?ims)^\s*(?:[A-Z]\)\s*)?Issues and Risks\s*$(.*?)(?=^\s*[A-Z]\) |\Z)", page.text)
            if section:
                for row in re.finditer(r"(?ms)^\s*\d+[.)]\s+(.+?)\s+([HML])\s+(.+?)(?=^\s*\d+[.)]\s|\Z)", section[1]):
                    description, likelihood, mitigation = row.groups()
                    value = json.dumps(dict(description=" ".join(description.split()),
                                            likelihood={"H":"High","M":"Medium","L":"Low"}[likelihood],
                                            mitigation=" ".join(mitigation.split())))
                    facts.append(self._fact(document, page.page, "aa_risks", value, row[0].strip(), "proposed"))
            for field, pattern in self.patterns.items():
                for match in re.finditer(pattern, page.text, re.I):
                    value = match.group(1).strip()
                    missing = value.upper() in {"TBD", "TO BE DETERMINED", "UNKNOWN", ""}
                    if field in {"project_start", "project_completion", "in_service_date", "target_ifc", "construction_start"}:
                        try:
                            fmt = "%Y-%m-%d" if "-" in value else "%m/%d/%Y"
                            value = datetime.strptime(value, fmt).date().isoformat()
                        except ValueError:
                            continue
                    facts.append(self._fact(document, page.page, field, None if missing else value,
                                            match.group(0), "missing" if missing else "proposed"))
                    if field == "scope":
                        project_type = re.search(r"\bsubstation aging asset replacement project\b", value, re.I)
                        if project_type:
                            facts.append(self._fact(document, page.page, "project_type",
                                                    project_type.group(), match.group(0), "proposed"))
                    # Voltage must come from the named project, not incidental site voltage.
                    if field == "project_name":
                        voltage = re.search(r"(\d+)\s*kV", value, re.I)
                        if voltage:
                            facts.append(self._fact(document, page.page, "voltage_kv",
                                                    float(voltage.group(1)), match.group(0), "proposed", "kV"))
        return facts

    @staticmethod
    def _fact(doc, page, field, value, text, status, units=None):
        key = hashlib.sha256(f"{doc.document_id}:{page}:{field}:{text}".encode()).hexdigest()[:24]
        return EvidenceItem(evidence_id=key, field=field, value=value, units=units,
                            original_text=text, origin="document", document_id=doc.document_id,
                            page=page, status=status)


def apply_fact(project: ProjectRecord, evidence: list[EvidenceItem], fact_id: str):
    copied = [e.model_copy(deep=True) for e in evidence]
    fact = next(e for e in copied if e.evidence_id == fact_id)
    if fact.value is None:
        raise ValueError("Missing facts cannot populate a field.")
    values = project.model_dump()
    if fact.field in ("aa_risks", "aa_passages"):
        if not any(row["evidence_id"] == fact_id for row in values[fact.field]):
            values[fact.field].append({**json.loads(fact.value), "evidence_id": fact_id})
    elif fact.field == "materials":
        if not any(item["name"].casefold() == fact.value.casefold() for item in values["materials"]):
            values["materials"].append({"name": fact.value})
    else:
        values[fact.field] = fact.value
    result = ProjectRecord.model_validate(values)
    for e in copied:
        if fact.field not in ("aa_risks", "aa_passages", "materials") and e.field == fact.field and e.status == "confirmed":
            e.status = "superseded"
    fact.status = "confirmed"
    return result, copied


def track_corrections(before: ProjectRecord, after: ProjectRecord,
                      evidence: list[EvidenceItem], reason: str) -> list[EvidenceItem]:
    result = [e.model_copy(deep=True) for e in evidence]
    old, new = before.model_dump(mode="json"), after.model_dump(mode="json")
    for field, value in new.items():
        if old.get(field) == value:
            continue
        for e in result:
            if e.field == field and e.status in {"confirmed", "proposed"}:
                e.status = "superseded"
        result.append(EvidenceItem(evidence_id=uuid4().hex, field=field,
                    value=value if isinstance(value, (str, int, float, bool)) else None,
                    original_text=str(value), origin="user", status="confirmed",
                    reason=reason.strip() or "Entered by engineer"))
    return result


def autofill_candidates(project, evidence):
    """Only fill empty fields with one undisputed, source-backed value."""
    grouped = {}
    for fact in evidence:
        if fact.origin == "document" and fact.status == "proposed" and fact.value is not None:
            grouped.setdefault(fact.field, []).append(fact)
    protected = {fact.field for fact in evidence if fact.status == "confirmed"}
    rows = grouped.pop("aa_risks", []) + grouped.pop("aa_passages", [])
    materials = grouped.pop("materials", [])
    if not any(f.field == "materials" and f.origin == "user" and f.status == "confirmed" for f in evidence):
        rows.extend(materials)
    return rows + [facts[0] for field, facts in grouped.items()
            if field not in protected and getattr(project, field) in (None, "")
            and len({fact.value for fact in facts}) == 1]
