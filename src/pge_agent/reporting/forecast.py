"""Render the expandable, landscape PG&E v2 template from a validated revision."""

from html import escape
from io import BytesIO
from pathlib import Path

import reportlab
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    CondPageBreak,
    LongTable,
    Paragraph,
    SimpleDocTemplate,
    TableStyle,
)

from .template import hours_rows, material_rows, milestone_rows, risk_rows, value

for name, filename in (("Forecast", "Vera.ttf"), ("ForecastBold", "VeraBd.ttf")):
    pdfmetrics.registerFont(
        TTFont(name, str(Path(reportlab.__file__).parent / "fonts" / filename))
    )

NAVY = colors.HexColor("#204f78")
INK = colors.HexColor("#182733")
PALE = colors.HexColor("#f2f5f9")
LINE = colors.HexColor("#9aa8b3")
BODY = ParagraphStyle(
    "body", fontName="Forecast", fontSize=9, leading=12, textColor=INK, spaceAfter=5
)
TITLE = ParagraphStyle(
    "title",
    parent=BODY,
    fontName="ForecastBold",
    fontSize=19,
    leading=23,
    textColor=NAVY,
    alignment=TA_CENTER,
    spaceAfter=4,
)
SUBTITLE = ParagraphStyle("subtitle", parent=BODY, alignment=TA_CENTER, spaceAfter=9)
SECTION = ParagraphStyle(
    "section",
    parent=BODY,
    fontName="ForecastBold",
    fontSize=12.5,
    leading=16,
    textColor=NAVY,
    spaceBefore=6,
    spaceAfter=5,
)
CELL = ParagraphStyle("cell", parent=BODY, fontSize=8.3, leading=10.5, spaceAfter=0)
HEADER = ParagraphStyle(
    "header", parent=CELL, textColor=colors.white, fontName="ForecastBold"
)
ITEM = ParagraphStyle("item", parent=BODY, leftIndent=12, bulletIndent=1, spaceAfter=3)
CAVEAT = "This forecast is a planning baseline. Confirm actual material lead times with Supply Chain, permitting dates with applicable agencies, outage timing with Outage Planning, and project-specific scope with the assigned engineering team."


def para(v, style=BODY, **kwargs):
    return Paragraph(escape(value(v, "—")).replace("\n", "<br/>"), style, **kwargs)


def build_pdf(context, plan, filename):
    p, g, hrs = context["project"], context["guardrails"], context["hours"]
    schedule = plan["schedule"]
    history, materials = context["history"], context["materials"]
    title = p["project_name"] or filename
    revision = context["revision"]
    stream = BytesIO()
    doc = SimpleDocTemplate(
        stream,
        pagesize=landscape(letter),
        leftMargin=32,
        rightMargin=32,
        topMargin=29,
        bottomMargin=35,
        title=f"{title} | T-Line Project Forecast Report | Revision {revision}",
    )
    story = [
        para("T-Line Project Forecast Report", TITLE),
        para(f"{title}  ·  Revision {revision}  ·  {context['as_of']}", SUBTITLE),
    ]

    def heading(name):
        story.append(CondPageBreak(72))
        story.append(para(name, SECTION))

    def bullets(lines):
        for s in dict.fromkeys(s for s in lines if s):
            story.append(para(s, ITEM, bulletText="•"))

    def table(headers, rows, widths, row_padding=3):
        cells = [[para(h, HEADER) for h in headers]]
        cells.extend([para(x, CELL) for x in row] for row in rows)
        result = LongTable(
            cells,
            colWidths=[(doc.width - 12) * w for w in widths],
            repeatRows=1,
            splitInRow=1,
            hAlign="LEFT",
            spaceAfter=4,
        )
        result.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, PALE]),
                    ("GRID", (0, 0), (-1, -1), 0.4, LINE),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 5),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                    ("TOPPADDING", (0, 0), (-1, -1), row_padding),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), row_padding),
                ]
            )
        )
        story.append(result)

    def unit(v, suffix):
        return value(v) + suffix if v is not None else "Not supplied"

    release, external = schedule["forecast_ifc"], p["target_ifc"]
    verdict = schedule.get("material_verdict") or context["material_verdict"]
    table(
        ["Field", "Value"],
        [
            ("Version", f"PG&E report template v2.0 · Forecast revision {revision}"),
            ("Date", context["as_of"]),
            ("Owner", "T-Line Engineering South (template owner)"),
            ("Use", "Transmission-line project forecasting and engineer review"),
        ],
        [0.28, 0.72],
        row_padding=2,
    )
    heading("1. Executive Summary")
    summary = plan.get("summary", {})
    bullets(
        [
            summary.get("engineering_plan")
            or f"Requested construction {p['confirmed_start']}. Forecast IFC {value(release, 'pending dated design and QC')}.",
            summary.get("engineering_hours")
            or f"Expected engineering effort is {hrs['total']:g} hours across {hrs['affected_locations']} affected locations.",
            summary.get("material_action") or verdict,
            summary.get("review_focus")
            or schedule["review_action"]
            or schedule["staffing"],
        ]
    )

    heading("2. Project Snapshot")
    table(
        ["Field", "Value"],
        [
            ("Project Name", title),
            ("Project Number", value(p["project_number"])),
            ("Project Type", value(p["project_type"])),
            ("Voltage", unit(p["voltage_kv"], " kV")),
            (
                "Structures",
                f"{hrs['affected_locations']} affected locations; circuit inventory {value(p['circuit_structures'], 'not supplied')}.",
            ),
            ("Line Miles", unit(p["line_miles"], " miles")),
            ("Terrain", value(p["terrain"])),
            ("HFTD Tier", value(p["hftd_tier"])),
            ("Permitting", value(p["permitting"])),
            (
                "Outage Required / Phases",
                f"{value(p['outage_required'])} / {value(p.get('outage_phases'), 'phases not supplied')}",
            ),
            (
                "Interface Complexity",
                value(p.get("interface_complexity"), "Not supplied by the engineer"),
            ),
            ("Long-Lead Materials", ", ".join(m["name"] for m in materials) or verdict),
            ("Target IFC Date", value(external, "External target not supplied")),
        ],
        [0.28, 0.72],
        row_padding=2,
    )

    story.append(CondPageBreak(230))
    heading("3. Schedule Control Dashboard")
    reserve = context["rules"]["reserve_weeks"]
    status = (
        "Review required"
        if schedule["findings"] or not release
        else "Conditional forecast"
        if schedule["assumptions"]
        or any(m["status"] == "conditional" for m in materials)
        else "Validated"
    )
    chain = schedule["critical_path"]
    material_controls = [
        r["material"]
        for r in schedule["material_assessment"]["materials"]
        if r["margin_days"] is not None and r["margin_days"] <= 0
    ]
    driver = (
        "Engineering release: " + chain[-1] + "."
        if chain
        else "Engineering release path pending."
    )
    if material_controls:
        driver += (
            " Construction readiness: "
            + ", ".join(material_controls)
            + " (no positive delivery margin)."
        )
    for item in schedule["risk_register"]:
        if item.get("kind") == "critical_path" and item["source"] == "AA":
            driver += f" AA page {item['page']}: {item['driver']}"
    table(
        ["Dashboard Item", "Agent Output"],
        [
            ("Target IFC Date", value(external, "External target not supplied")),
            (
                "Buffered IFC Date",
                "Undetermined. The applicable IFC-specific buffer has not been established.",
            ),
            (
                "Schedule Buffer",
                f"{reserve:g} weeks between the internal 30% and 60% targets and their respective latest dates. IFC-specific allowance unresolved.",
            ),
            (
                "Project Classification",
                g["complexity"].replace("_", " ").title()
                + (" (provisional)" if g["provisional"] else " (reviewed)"),
            ),
            (
                "Critical Path Driver",
                driver,
            ),
            (
                "Schedule Status",
                f"{status}. Forecast IFC {value(release, 'pending')}. Requested construction {p['confirmed_start']}.",
            ),
            (
                "Current Recovery Need",
                schedule["review_action"]
                or (
                    schedule["findings"][0]
                    if schedule["findings"]
                    else "No calculated schedule miss under the stated assumptions."
                ),
            ),
        ],
        [0.28, 0.72],
    )
    heading("4. Required Milestone Dates")
    table(
        ["Milestone", "Required Date", "Status", "Notes"],
        milestone_rows(context, plan),
        [0.265, 0.145, 0.17, 0.42],
    )

    story.append(CondPageBreak(180))
    heading("5. Long-Lead Material Schedule")
    mat_rows = material_rows(context, plan)
    table(
        [
            "Material",
            "Need-By",
            "Lead Wks",
            "Order-By",
            "Buffered Order-By",
            "Engineering Action",
            "Status",
            "Notes",
        ],
        mat_rows
        or [
            (
                "No items listed",
                None,
                None,
                None,
                None,
                None,
                "Scope reviewed" if p["material_scope_confirmed"] else "Unconfirmed",
                verdict,
            )
        ],
        [0.125, 0.094, 0.082, 0.095, 0.107, 0.148, 0.105, 0.244],
    )
    heading("6. Engineering Hours Forecast")
    table(["Category", "Hours"], hours_rows(context, plan), [0.34, 0.66])
    adjustment = "".join(
        f" + {value(n)} h ({name})" for name, n in hrs["adjustments"].items()
    )
    story.append(
        para(
            f"{hrs['affected_locations']} affected locations × {hrs['rate']:g} h/location{adjustment} = {hrs['total']:g} h. "
            f"{value(schedule['unallocated'])} h unallocated. Task estimates and their rationale are available in the saved forecast."
        )
    )
    heading("7. Critical Path and Risks")
    table(
        ["Rank", "Driver", "Date", "Impact", "Required Action"],
        risk_rows(context, plan)
        or [
            (
                None,
                "No dated driver identified",
                None,
                "Insufficient evidence to rank a schedule risk.",
                "Review the project scope and dates.",
            )
        ],
        [0.06, 0.20, 0.11, 0.32, 0.31],
    )

    story.append(CondPageBreak(150))
    heading("8. Assumptions and Source Basis")
    bullets(
        [
            f"Forecast prepared using {plan['mode']}. Rules pinned to this revision: {context['rules']['version']}.",
            f"Materials are required on site {context['rules']['readiness_weeks']:g} weeks before construction or by an earlier specified site date. Buffered Order-By is the initiation deadline and includes the provisional {context['rules']['allowance_weeks']:g}-week procurement allowance once.",
            *schedule["assumptions"],
            schedule["staffing"],
            hrs.get("basis"),
            (hrs.get("conductor_allowance") or {}).get("basis"),
            context.get("conductor_finding")
            if context["conductor"]["applicable"]
            else None,
            *[
                f"Design reserve used at {r['task']}: {r['days']} calendar days."
                for r in schedule["reserve_used"]
            ],
        ]
    )
    if p["contracted_engineering"] and schedule.get("internal_baseline_ifc"):
        bullets(
            [
                f"Internal baseline IFC before the contractor allowance: {schedule['internal_baseline_ifc']}."
            ]
        )
    stakeholders = [name for name, involved in p["stakeholders"].items() if involved]
    if stakeholders:
        bullets(["Stakeholders recorded for coordination: " + ", ".join(stakeholders)])
    if c := context["conductor"].get("financial_preference"):
        bullets(
            [
                f"Workbook financial preference: {c}. Engineer-approved specification: {value(context['conductor'].get('selected'), 'none')}."
            ]
        )
    reviewed = context.get("engineer_review", {})
    bullets(
        [
            f"Engineer confirmed {key.replace('_', ' ')} = {reviewed[key]['value']} in revision {reviewed[key]['revision']}."
            for key in (
                "construction_start",
                "affected_locations",
                "complexity",
                "interface",
            )
            if key in reviewed
        ]
    )
    pages = {}
    for e in context["evidence"]:
        if e.get("page") and e["field"] not in (
            "aa_passages",
            "aa_risks",
            "aa_critical_paths",
        ):
            pages.setdefault(e["page"], set()).add(e["field"].replace("_", " "))
    bullets(
        [
            f"{filename}, page {pg} — {', '.join(sorted(fields))}."
            for pg, fields in sorted(pages.items())
        ]
    )
    bullets(
        [
            f"Historical comparison: {history['status']}.",
            *history["limitations"],
            *[
                f"{h['project_id']} ({h['basis']}): {h['rationale']}"
                for h in history["comparables"]
            ],
            "Operational reference files: "
            + ", ".join(context["rules"]["digests"])
            + "."
            if context["rules"]["digests"]
            else None,
            f"Reviewed outage cost estimate: ${p['ice_cost_usd']:,.2f}. {p['ice_basis']}"
            if p.get("ice_cost_usd") is not None
            else None,
        ]
    )
    heading("Final Report Caveat")
    story.append(para(CAVEAT))

    def footer(canvas, document):
        canvas.setFont("Forecast", 7.5)
        canvas.setFillColor(INK)
        canvas.drawString(
            38, 18, f"Forecast revision {revision}  ·  {context['as_of']}"
        )
        canvas.drawCentredString(doc.pagesize[0] / 2, 18, "Internal")
        canvas.drawRightString(doc.pagesize[0] - 38, 18, f"Page {document.page}")

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return stream.getvalue()
