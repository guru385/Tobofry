"""Proposal & IP Studio and Presentation Studio: turn a manuscript into other documents with the AI."""
from __future__ import annotations

import json
import re
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor

from ..core.extract import read_manuscript
from ..core.providers import chat_json

IP_LABEL = "DRAFT FOR PATENT ATTORNEY REVIEW — NOT FILED — CONFIDENTIAL — NOT LEGAL ADVICE"

TARGETS = {
    "Research proposal": "Background, aims and hypotheses, preliminary data (from the manuscript only), methods, "
                         "expected outcomes, timeline, risks and mitigation.",
    "Grant application": "Specific aims page, significance, innovation, approach, preliminary data (from the manuscript "
                         "only), timeline, budget justification headings with [AUTHOR TO COMPLETE] placeholders.",
    "Invention disclosure": "Title, inventors [AUTHOR TO COMPLETE], problem solved, technical description, novel features, "
                            "advantages over existing solutions, possible applications, public disclosures to date "
                            "[AUTHOR TO CONFIRM], stage of development.",
    "Patent application draft": "Title, field, background, summary, detailed description with embodiments, "
                                "independent and dependent claims, abstract. Every claim must be supported by the "
                                "description. Mark uncertain points [ATTORNEY TO REVIEW].",
    "Technical invention disclosure": "Technical problem, solution, components and steps, parameters and ranges stated in "
                                      "the manuscript, variations, test results.",
    "Review article outline": "Title, abstract, sections with key points and which manuscript findings belong where, "
                              "gaps for future research.",
    "Conference paper / abstract": "250-word structured abstract (background, methods, results, conclusion) and a "
                                   "4-page short paper outline.",
    "Project report": "Executive summary, objectives, work done, results, deviations, next steps.",
    "Thesis chapter": "Chapter introduction, literature context, methods, results, discussion, chapter summary.",
    "Supplementary material": "Supplementary methods detail, extra tables/figure descriptions already in the manuscript, "
                              "data availability statement.",
    "Video abstract script": "60-90 second narration script with timings, and a storyboard of 6-10 scenes "
                             "(visual, on-screen text, narration).",
    "Graphical abstract plan": "4-6 panels left to right (context, approach, key finding, implication) with short labels "
                               "and suggested icons.",
}

WRITING = {
    "Submission pack": "Cover letter to the editor (journal name [AUTHOR TO COMPLETE]); title page (title, short title, "
                       "authors and affiliations [AUTHOR TO COMPLETE], corresponding author, word counts); 3-5 "
                       "highlights (each under 85 characters); CRediT author contribution statement with roles "
                       "[AUTHOR TO CONFIRM]; declarations of interest, funding, ethics approval, consent, data "
                       "availability and AI use, each with [AUTHOR TO CONFIRM] where the manuscript is silent.",
    "Reviewer simulator": "Three independent peer reviews in different voices: (1) a methods and statistics reviewer, "
                          "(2) a subject expert, (3) a strict handling editor. Each: summary, major concerns, minor "
                          "concerns, and a recommendation (accept / minor / major / reject) with reasons. Then a "
                          "prioritised list of what to fix before submission.",
    "Writing coach": "Section-by-section assessment: Title, Abstract, Introduction (gap and aim clear?), Methods "
                     "(reproducible?), Results (match methods, no interpretation?), Discussion (limitations, over-claiming?), "
                     "Conclusion (supported?). For each: score out of 10, what works, what to fix, an example rewrite of "
                     "one weak sentence.",
    "Abstract and title lab": "Five alternative titles (informative, declarative, question, short, keyword-rich) with a "
                              "note on each; two structured abstracts (250 words and 150 words) using only manuscript "
                              "facts; 6 keywords.",
    "Plain-language summary and outreach": "Plain-language summary (about 200 words, reading age 12-14); a short press "
                                           "release with a headline and two quotable lines marked [AUTHOR TO APPROVE]; "
                                           "a 5-post social media thread; one tweet-length summary.",
    "AI-use disclosure statement": "A journal-style statement of how AI tools were used in preparing the manuscript: "
                                   "which tools [AUTHOR TO COMPLETE], for what (language editing, literature search, "
                                   "analysis), and that the authors checked all output and take responsibility. Give a "
                                   "short and a detailed version.",
    "Reporting guideline check": "Pick the reporting guideline that fits the study design (CONSORT for randomised "
                                 "trials, STROBE for observational studies, PRISMA for systematic reviews, ARRIVE for "
                                 "animal research, CARE for case reports, STARD for diagnostic accuracy, SRQR/COREQ for "
                                 "qualitative research) and say which one and why. Then go item by item: reported "
                                 "(quote where), partly reported, or missing, and what to add.",
}
TARGETS.update(WRITING)

RULES = """Use ONLY facts in the manuscript. Never invent data, results, inventors, dates, funding or citations.
Where information is missing, write [AUTHOR TO COMPLETE]. Return JSON:
{"title": str, "sections": [{"heading": str, "paragraphs": [str], "bullets": [str]}],
 "missing_information": [str], "claims": [{"number": int, "text": str, "depends_on": int|null}]}
("claims" only for patent drafts; otherwise an empty list.)"""


def manuscript_text(path, limit=None):
    from ..core import cut
    ms = read_manuscript(path)
    return cut("\n".join(p.text for p in ms.paras if p.text.strip()))


def convert(client, path, target, notes="", log=None):
    text = manuscript_text(path)
    sys_ = ("You convert research manuscripts into professional documents for researchers. "
            "You never present drafts as final, filed or legally approved.")
    msg = (f"Convert this manuscript into: {target}.\nRequired structure: {TARGETS[target]}\n"
           f"Extra instructions from the author: {notes or 'none'}\n{RULES}\n\nMANUSCRIPT:\n<<<\n{text}\n>>>")
    return chat_json(client, sys_, msg, log=log)


def write_docx(data, target, out_path):
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)
    is_ip = "patent" in target.lower() or "invention" in target.lower()
    if is_ip:
        for sec in doc.sections:
            hp = sec.header.paragraphs[0]
            hp.text = IP_LABEL
            hp.alignment = WD_ALIGN_PARAGRAPH.CENTER
            for r in hp.runs:
                r.font.bold = True
                r.font.size = Pt(9)
                r.font.color.rgb = RGBColor(0xB0, 0x00, 0x00)
    doc.add_heading(data.get("title") or target, 0)
    p = doc.add_paragraph()
    r = p.add_run(f"{target} generated by Tobofry from the manuscript. AI-generated draft: the authors must check "
                  "every statement" + (" and a registered patent attorney must review it before any filing." if is_ip else "."))
    r.italic = True
    for s in data.get("sections", []):
        doc.add_heading(s.get("heading", ""), 1)
        for para in s.get("paragraphs", []) or []:
            doc.add_paragraph(str(para))
        for b in s.get("bullets", []) or []:
            doc.add_paragraph(str(b), style="List Bullet")
    claims = data.get("claims") or []
    if claims:
        doc.add_heading("Claims", 1)
        for c in claims:
            dep = f" (depends on claim {c['depends_on']})" if c.get("depends_on") else ""
            doc.add_paragraph(f"{c.get('number')}. {c.get('text')}{dep}")
    miss = data.get("missing_information") or []
    if miss:
        doc.add_heading("Information the authors must supply", 1)
        for m in miss:
            doc.add_paragraph(str(m), style="List Bullet")
    doc.save(str(out_path))
    return out_path


# ------------------------------------------------------------------ slides
def slides(client, path, n=10, audience="conference", log=None):
    text = manuscript_text(path)
    msg = (f"Create a {n}-slide presentation of this manuscript for a {audience} audience. Use only manuscript facts. "
           'Return JSON {"title": str, "subtitle": str, "slides": [{"title": str, "bullets": [str], "notes": str}]}. '
           f"Max 5 bullets per slide, max 12 words per bullet.\n<<<\n{text}\n>>>")
    return chat_json(client, "You build clear scientific slide decks.", msg, log=log)


def write_pptx(data, out_path):
    from pptx import Presentation
    from pptx.util import Pt as PPt

    prs = Presentation()
    prs.slide_width, prs.slide_height = 12192000, 6858000  # 16:9
    s = prs.slides.add_slide(prs.slide_layouts[0])
    s.shapes.title.text = data.get("title", "Presentation")
    if len(s.placeholders) > 1:
        s.placeholders[1].text = data.get("subtitle", "")
    for sl in data.get("slides", []):
        x = prs.slides.add_slide(prs.slide_layouts[1])
        x.shapes.title.text = sl.get("title", "")
        body = x.placeholders[1].text_frame
        body.clear()
        for i, b in enumerate(sl.get("bullets", [])[:6]):
            p = body.paragraphs[0] if i == 0 else body.add_paragraph()
            p.text = str(b)
            p.font.size = PPt(22)
        if sl.get("notes"):
            x.notes_slide.notes_text_frame.text = sl["notes"]
    prs.save(str(out_path))
    return out_path


def graphical_abstract_png(data, out_path):
    """Draw a simple left-to-right graphical abstract layout from a 'Graphical abstract plan'."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyBboxPatch

    panels = [s for s in data.get("sections", []) if s.get("heading")][:6] or [{"heading": data.get("title", "")}]
    fig, ax = plt.subplots(figsize=(3.2 * len(panels), 3.4))
    ax.set_xlim(0, len(panels))
    ax.set_ylim(0, 1)
    ax.axis("off")
    cols = ["#dbe9f4", "#fde5d2", "#dff1e3", "#f6dde2", "#e8e1f1", "#eee8d5"]
    for i, s in enumerate(panels):
        ax.add_patch(FancyBboxPatch((i + 0.06, 0.08), 0.88, 0.84, boxstyle="round,pad=0.02", fc=cols[i % 6], ec="#555"))
        ax.text(i + 0.5, 0.82, s["heading"][:40], ha="center", va="center", fontsize=11, weight="bold", wrap=True)
        body = " ".join((s.get("paragraphs") or []) + (s.get("bullets") or []))[:180]
        ax.text(i + 0.5, 0.45, re.sub(r"(.{1,26})(\s|$)", r"\1\n", body), ha="center", va="center", fontsize=8.5)
        if i < len(panels) - 1:
            ax.annotate("", (i + 1.06, 0.5), (i + 0.94, 0.5), arrowprops=dict(arrowstyle="->", lw=2))
    fig.savefig(out_path, dpi=300, bbox_inches="tight")
    plt.close(fig)
    return out_path


def save_json(data, path):
    Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
