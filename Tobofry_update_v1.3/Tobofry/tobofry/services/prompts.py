"""Built-in prompt library: every instruction given for Tobofry, as reusable prompts.
Users can edit, duplicate, delete (recoverable) and restore them; every save keeps a version."""
from __future__ import annotations

import re

from ..config import resource_path


def _file(name):
    for cand in (resource_path(f"tobofry/core/{name}"),):
        if cand.exists():
            return cand.read_text(encoding="utf-8")
    from pathlib import Path

    p = Path(__file__).resolve().parent.parent / "core" / name
    return p.read_text(encoding="utf-8") if p.exists() else ""


COMMON = ("Use only facts in the supplied material or clearly cite verifiable sources. Never invent data, results, "
          "references, DOIs, authors or quotations. Mark anything that needs the author with [AUTHOR TO CONFIRM].")

BUILTIN = [
    # (category, name, text)
    ("Manuscript", "Verified manuscript revision (Section 30)", None),       # filled from default_prompt.md
    ("Master instructions", "Tobofry master instructions (full specification)", None),  # prompt_tobofry_master.md
    ("Manuscript", "Update with recent scientific developments",
     "Identify statements in the manuscript that are out of date and propose updates based on important developments "
     "from the last three years. For each: the original sentence, the proposed revision, why it changed, and the "
     "supporting publication (authors, year, journal, DOI)."),
    ("Manuscript", "Remove outdated, incorrect or irrelevant information",
     "Find outdated, incorrect, redundant or irrelevant content. List each item with location, the problem, and a "
     "recommended deletion or correction. Do not remove original findings."),
    ("Manuscript", "Verify scientific facts and data",
     "Check every important factual, numerical and terminological claim. Classify each as Verified, Partially "
     "verified, Not verified, Incorrect or Requires author confirmation, state the basis, and explain corrections."),
    ("Manuscript", "Check numerical values, figures and tables",
     "Cross-check all numbers, units, percentages, sample sizes and statistics between the text, tables, figures, "
     "legends and abstract. Report every inconsistency with its location and the correct value if determinable."),
    ("Manuscript", "Check and correct references and citations",
     "Check each in-text citation against the reference list (missing, uncited, misnumbered), and each reference for "
     "authors, year, title, journal, volume, pages and DOI. Flag retracted or corrected articles. Give corrected entries."),
    ("Manuscript", "Word count and journal format check",
     "Count words for the abstract, main text (excluding references, tables and legends) and total. Compare with the "
     "target journal's limits and format rules and list what must change."),
    ("Manuscript", "Improvements and recommendations",
     "Give a prioritised list of improvements to scientific quality, structure, clarity and impact, with concrete "
     "rewrites for the most important ones."),
    ("Manuscript", "Grammar and academic language",
     "Correct grammar, spelling, punctuation and academic style without changing meaning or numbers. Return the "
     "corrected text and a list of notable changes."),
    ("Manuscript", "Improve Introduction, Methods, Results and Discussion",
     "Revise each section for logic, completeness and flow: Introduction (gap and aim), Methods (reproducibility), "
     "Results (clear reporting, no interpretation), Discussion (interpretation, limitations, implications)."),
    ("Manuscript", "Research novelty and gap identification",
     "State the manuscript's novelty, the research gaps it addresses, gaps that remain, and how to make the rationale "
     "stronger. Support with recent literature."),
    ("Manuscript", "Statistical and methodological review",
     "Review study design, sample size, randomisation, controls, statistical tests, assumptions, multiple testing, "
     "effect sizes and confidence intervals. List problems and the correct analysis."),
    ("Manuscript", "Scientific integrity check",
     "Look for signs of selective reporting, image or data inconsistencies, overstatement, unsupported causal claims, "
     "citation problems and missing ethics or data-availability statements. Report neutrally for the author."),
    ("Project", "Automatic project recognition",
     "From the uploaded material, identify: research topic, objectives, hypotheses, methodology, datasets, organisms, "
     "research scope, relevant databases, suitable software and analysis tools, missing information (ask only the "
     "essential questions), and a project task workflow."),
    ("Editorial", "Preliminary editorial assessment",
     "Act as a handling editor. Assess scope and suitability, originality, significance, methodological weaknesses, "
     "figures and tables, and references. End with a recommendation and a preliminary editorial report."),
    ("Editorial", "Reviewer comment analysis and point-by-point response",
     "Extract every reviewer and editor comment, number them, identify the affected manuscript section and passage, "
     "state the requested change, draft a polite point-by-point response, and propose the revised text."),
    ("Editorial", "Revision completion report",
     "Produce a table of every reviewer comment with status (completed, pending, declined with reason), the changes "
     "made and where, and what the authors still need to do."),
    ("Editorial", "Cover letter to the editor",
     "Write a concise cover letter for submission or resubmission: what the study shows, why it fits the journal, "
     "key changes (for revisions), and required declarations as placeholders."),
    ("IP & conversion", "Research proposal",
     "Convert the manuscript into a research proposal: background, aims, hypotheses, methods, expected outcomes, "
     "timeline, risks and mitigation."),
    ("IP & conversion", "Grant application",
     "Convert the manuscript into a grant application: specific aims, significance, innovation, approach, preliminary "
     "data, timeline and budget justification placeholders."),
    ("IP & conversion", "Patent application draft (attorney review)",
     "Identify potential inventions and technical features, and draft a patent specification with independent and "
     "dependent claims. Mark every page 'DRAFT FOR PATENT ATTORNEY REVIEW - NOT FILED'. Give no patentability or "
     "freedom-to-operate conclusions."),
    ("IP & conversion", "Invention disclosure",
     "Prepare an invention disclosure: problem, solution, novel features, advantages, applications, development stage, "
     "and prior public disclosures [AUTHOR TO CONFIRM]."),
    ("IP & conversion", "Prior-art and novelty report (preliminary)",
     "Using the supplied search results, compare the invention's features with each prior document and summarise "
     "overlap and differences. State clearly that this is preliminary and not a legal opinion."),
    ("IP & conversion", "Review article",
     "Turn the material into a review article outline and draft: scope, sections, synthesis of evidence, gaps and "
     "future directions."),
    ("IP & conversion", "Conference paper",
     "Produce a structured 250-word conference abstract and a short conference paper version."),
    ("IP & conversion", "Thesis or dissertation chapter",
     "Rewrite as a thesis chapter: introduction, literature context, methods, results, discussion and chapter summary."),
    ("IP & conversion", "Project report", "Write a project report: summary, objectives, work done, results, deviations, next steps."),
    ("IP & conversion", "Supplementary material",
     "Prepare supplementary material: extended methods, extra tables and figure descriptions, data availability."),
    ("Presentation", "PowerPoint presentation outline",
     "Create a slide-by-slide outline (title, 3-5 bullets, speaker notes) for a 12-15 minute talk."),
    ("Presentation", "Graphical abstract",
     "Design a graphical abstract: 4-6 panels left to right (context, approach, key finding, implication) with short "
     "labels, icons and colour suggestions."),
    ("Presentation", "Video abstract script and storyboard",
     "Write a 60-90 second video abstract script with timings, captions and narration, plus a scene-by-scene storyboard."),
    ("Presentation", "Mechanistic or workflow diagram",
     "Describe a mechanistic or experimental workflow diagram: components, arrows, labels and layout."),
    ("Data & statistics", "Choose the statistical test and graph",
     "From the study design and data description, recommend the appropriate statistical test and graph type, with "
     "assumptions to check and the reason for each choice."),
    ("Data & statistics", "Interpret statistical results",
     "Interpret the supplied results: what they show, effect sizes, confidence intervals, limitations, and a "
     "results paragraph ready for the manuscript."),
    ("Data & statistics", "Extract data from text and tables",
     "Extract all numerical data from the supplied text and tables into a clean table (variables as columns) and note "
     "units and any ambiguities."),
    ("Monitoring", "Daily research intelligence note",
     "Write today's research note with: 1 what was discovered, 2 what changed, 3 what was completed, 4 what requires "
     "attention, 5 new tools available, 6 recommended next tasks."),
    ("Literature", "Literature review synthesis",
     "Synthesise the supplied papers: themes, agreements, contradictions, methodological quality, gaps, and how they "
     "relate to the manuscript. Cite each paper by author and year."),
    ("Literature", "Journal selection advice",
     "Recommend suitable journals for this manuscript with reasons (scope, audience, open access, typical article "
     "types and word limits) and the reference style each uses."),
    ("Writing", "Structured abstract", "Write a structured abstract (background, methods, results, conclusions) within 250 words."),
    ("Writing", "Title suggestions", "Suggest 10 accurate, specific titles, from descriptive to declarative."),
    ("Writing", "Highlights and key points", "Write 3-5 highlights (max 85 characters each) and a 'key points' box."),
]


def builtin_prompts():
    out = []
    for cat, name, text in BUILTIN:
        if name.startswith("Verified manuscript revision"):
            text = _file("default_prompt.md")
        elif name.startswith("Tobofry master instructions"):
            text = _file("prompt_tobofry_master.md")
        else:
            text = text + "\n\n" + COMMON
        out.append({"category": cat, "name": name, "text": text})
    return out


def markdown_to_docx(md: str, path, title=None):
    """Save AI output (markdown) as a Word document with headings, bullets and bold."""
    from docx import Document

    from ..version import CREATOR

    doc = Document()
    doc.core_properties.comments = f"Generated by Tobofry, software created by {CREATOR}"
    if title:
        doc.add_heading(title, 0)

    def add_runs(par, text):
        for i, part in enumerate(re.split(r"\*\*(.+?)\*\*", text)):
            if part:
                r = par.add_run(part)
                r.bold = i % 2 == 1

    for line in md.splitlines():
        s = line.rstrip()
        if not s.strip():
            continue
        m = re.match(r"^(#{1,4})\s+(.*)", s)
        if m:
            doc.add_heading(m.group(2).strip("* "), min(len(m.group(1)), 3))
        elif re.match(r"^\s*[-*\u2022]\s+", s):
            add_runs(doc.add_paragraph(style="List Bullet"), re.sub(r"^\s*[-*\u2022]\s+", "", s))
        elif re.match(r"^\s*\d+[.)]\s+", s):
            add_runs(doc.add_paragraph(style="List Number"), re.sub(r"^\s*\d+[.)]\s+", "", s))
        elif s.startswith("|") and set(s.replace("|", "").strip()) <= set("-: "):
            continue
        else:
            add_runs(doc.add_paragraph(), s)
    doc.save(str(path))
    return path
