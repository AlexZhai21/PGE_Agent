"""Regenerate the workflow diagram using Pillow. Run from any directory."""
from pathlib import Path
from math import atan2, cos, sin, pi

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parent
SIZE = (1840, 1040)
INK, MUTED, GREEN = "#173530", "#3C5751", "#246C5C"
PAPER, LINE = "#F7F8F4", "#B7C9BD"
canvas = Image.new("RGB", SIZE, PAPER)
draw = ImageDraw.Draw(canvas)


def font(size, bold=False):
    family = "Arial Bold.ttf" if bold else "Arial.ttf"
    fallback = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    for candidate in (Path("/System/Library/Fonts/Supplemental") / family, fallback):
        try:
            return ImageFont.truetype(str(candidate), size)
        except OSError:
            continue
    raise RuntimeError("Install Arial or DejaVu Sans to regenerate the diagram.")


def label(x, y, words, size=23, fill=INK, bold=False):
    draw.text((x, y), words, font=font(size, bold), fill=fill, anchor="lt")


def arrow(points):
    draw.line(points, fill=GREEN, width=4, joint="curve")
    x, y = points[-1]
    x0, y0 = points[-2]
    a = atan2(y-y0, x-x0)
    tip = [(x, y)] + [(x + 14*cos(a + pi + s), y + 14*sin(a + pi + s)) for s in (-0.53, 0.53)]
    draw.polygon(tip, fill=GREEN)


def card(x, y, width, title, lines, style="plain"):
    colors = {"plain": ("#FFFFFF", INK, MUTED), "calculation": ("#EAF2E9", INK, MUTED),
              "review": ("#1B5146", "#FFFFFF", "#E4F2E7")}
    bg, title_fill, body_fill = colors[style]
    draw.rounded_rectangle((x, y, x+width, y+163), radius=15, fill=bg, outline=LINE, width=2)
    label(x+22, y+21, title, 30, title_fill, True)
    for i, body in enumerate(lines):
        if draw.textlength(body, font=font(22)) > width-43:
            raise ValueError(f"Card text exceeds available width: {body}")
        label(x+22, y+70+i*27, body, 22, body_fill)


def main():
    label(68, 52, "How a project forecast reaches the engineer", 55, bold=True)
    label(70, 130, "Group 2  /  Transmission line engineering, scheduling and risk assessment", 26, MUTED)
    draw.line((70,188,1770,188), fill=LINE, width=2)
    starts = [70, 685, 1297]
    widths = [475, 475, 473]
    titles = ["PROJECT INPUTS", "CALCULATIONS", "RESULTS & REVIEW"]
    for x, t in zip(starts, titles):
        label(x, 224, t, 22, GREEN, True)
    rows = [273, 465, 657]
    inputs = [
        ("Submitted project plan", ["PM dates, construction start and scope", "Candidate risks from the AA or business", "case, with cited evidence"]),
        ("Engineering and operations", ["Manual stakeholder and contractor inputs", "Task effort, staffing, permits and outages", "Item leads, shipping and supplier dates"]),
        ("Rules and project evidence", ["v2 or Nov. 13 policy, rates and offsets", "22 benchmarks, verified actuals if supplied", "Engineer-reviewed conductor selection"])]
    calculations = [
        ("Calculate required dates", ["Work back from IFC and construction.", "Set design and permit targets, material", "need-by dates and order deadlines."]),
        ("Forecast from the work plan", ["Follow dependencies, actual progress,", "staff, vendor, crew and outage windows.", "Track what controls each finish."]),
        ("Estimate engineering hours", ["Apply interface rates and material adders.", "Count tasks separately. Compare with", "benchmarks and identify unallocated hours."])]
    results = [
        ("Check feasibility and risks", ["Compare targets with achievable dates.", "Identify missed buffers, date gaps and", "missing confirmations. Suggest actions."]),
        ("Issue a reviewable report", ["Preserve PM, required, projected and", "actual dates. Include hours, evidence,", "risk owners and the policy applied."]),
        ("Engineer reviews and edits", ["Acknowledge conflicts, add risks or edit", "an input. Record who changed it and", "why, then recalculate and review."])]
    for i,y in enumerate(rows):
        card(starts[0], y, widths[0], *inputs[i])
        card(starts[1], y, widths[1], *calculations[i], style="calculation")
        card(starts[2], y, widths[2], *results[i], style="review" if i==2 else "plain")
    centers = [y+81 for y in rows]
    for y in centers:
        draw.line((545,y,603,y), fill=GREEN, width=4)
        arrow([(603,y), (677,y)])
    draw.line((603, centers[0],603,centers[-1]), fill=GREEN, width=4)
    for y in centers[:2]:
        draw.line((1160,y,1201,y), fill=GREEN, width=4)
    draw.line((1201,centers[0],1201,centers[1]), fill=GREEN, width=4)
    arrow([(1201,centers[0]),(1289,centers[0])])
    arrow([(1160,centers[2]),(1241,centers[2]),(1241,centers[1]),(1289,centers[1])])
    for y1,y2 in zip(rows,rows[1:]):
        arrow([(1532,y1+163),(1532,y2-6)])
    arrow([(1532,820),(1532,889),(603,889),(603,748)])
    label(681, 855, "Revised inputs and decisions create a new run", 23, GREEN, True)
    draw.line((70,939,1770,939), fill=LINE, width=2)
    label(70,970,"PM = project manager     •     IFC = Issued for Construction     •     AA or business case = source of project risk evidence",
          20,MUTED)
    canvas.save(ROOT.parent / "forecasting-workflow.png", optimize=True)


if __name__ == "__main__":
    main()
