"""Builds the deliverables: clean + native tracked-changes Word files, change log, reports."""
from __future__ import annotations

import copy
import datetime as _dt
import re
from collections import Counter
from difflib import SequenceMatcher

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from docx.text.run import Run

AUTHOR = "Tobofry (AI-assisted)"
KEEP_TAGS = {qn("w:pPr"), qn("w:bookmarkStart"), qn("w:bookmarkEnd")}


# ======================================================================= tracked changes
class _Ids:
    def __init__(self, start=9000):
        self.n = start

    def next(self):
        self.n += 1
        return str(self.n)


def _date():
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _first_rpr(p_el):
    for r in p_el.iter(qn("w:r")):
        rpr = r.find(qn("w:rPr"))
        if rpr is not None:
            rpr = copy.deepcopy(rpr)
            for bad in (qn("w:ins"), qn("w:del"), qn("w:rPrChange")):
                for x in rpr.findall(bad):
                    rpr.remove(x)
            return rpr
    return None


def _run(text, rpr, deleted=False):
    r = OxmlElement("w:r")
    if rpr is not None:
        r.append(copy.deepcopy(rpr))
    t = OxmlElement("w:delText" if deleted else "w:t")
    t.set(qn("xml:space"), "preserve")
    t.text = text
    r.append(t)
    return r


def _mark(tag, ids, author, date):
    el = OxmlElement(tag)
    el.set(qn("w:id"), ids.next())
    el.set(qn("w:author"), author)
    el.set(qn("w:date"), date)
    return el


def _clear_runs(p_el):
    for child in list(p_el):
        if child.tag not in KEEP_TAGS:
            p_el.remove(child)


def _tokens(s):
    return re.findall(r"\s+|[^\s]+", s)


def tracked_replace(p_el, old, new, ids, author=AUTHOR, date=None, rpr=None):
    """Rewrite paragraph content as word-level w:ins / w:del revisions. Returns (n_ins, n_del)."""
    date = date or _date()
    rpr = rpr if rpr is not None else _first_rpr(p_el)
    _clear_runs(p_el)
    a, b = _tokens(old), _tokens(new)
    sm = SequenceMatcher(None, a, b, autojunk=False)
    n_ins = n_del = 0
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            p_el.append(_run("".join(a[i1:i2]), rpr))
            continue
        if op in ("delete", "replace"):
            d = _mark("w:del", ids, author, date)
            d.append(_run("".join(a[i1:i2]), rpr, deleted=True))
            p_el.append(d)
            n_del += 1
        if op in ("insert", "replace"):
            ins = _mark("w:ins", ids, author, date)
            ins.append(_run("".join(b[j1:j2]), rpr))
            p_el.append(ins)
            n_ins += 1
    return n_ins, n_del


def plain_replace(p_el, new):
    rpr = _first_rpr(p_el)
    _clear_runs(p_el)
    p_el.append(_run(new, rpr))


def _mark_paragraph(p_el, tag, ids, author, date):
    """Mark the paragraph mark itself as inserted/deleted."""
    ppr = p_el.find(qn("w:pPr"))
    if ppr is None:
        ppr = OxmlElement("w:pPr")
        p_el.insert(0, ppr)
    rpr = ppr.find(qn("w:rPr"))
    if rpr is None:
        rpr = OxmlElement("w:rPr")
        ppr.append(rpr)
    rpr.append(_mark(tag, ids, author, date))


def _new_para_after(anchor_el, template_el):
    p = OxmlElement("w:p")
    if template_el is not None:
        ppr = template_el.find(qn("w:pPr"))
        if ppr is not None:
            ppr = copy.deepcopy(ppr)
            for x in ppr.findall(qn("w:rPr")):
                ppr.remove(x)
            p.append(ppr)
    anchor_el.addnext(p)
    return p


def _comment(doc, paragraph, text):
    r_el = OxmlElement("w:r")
    paragraph._p.append(r_el)
    run = Run(r_el, paragraph)
    doc.add_comment(run, text=text[:4000], author=AUTHOR, initials="MR")


def write_docx_outputs(source_docx, clean_path, tracked_path, edits: dict, comments: dict,
                       new_refs: list[str], last_ref_idx):
    stats = {"insertions": 0, "deletions": 0, "comments": 0, "edited_paragraphs": len(edits)}
    date = _date()
    ids = _Ids()

    # ---- clean
    doc = Document(str(source_docx))
    paras = doc.paragraphs
    for idx, new in edits.items():
        plain_replace(paras[idx]._p, new)
    anchor = paras[last_ref_idx]._p if last_ref_idx is not None else paras[-1]._p
    template = anchor
    for t in new_refs:
        p = _new_para_after(anchor, template)
        p.append(_run(t, _first_rpr(template)))
        anchor = p
    doc.save(str(clean_path))

    # ---- tracked
    doc = Document(str(source_docx))
    paras = doc.paragraphs
    for idx, new in edits.items():
        old = paras[idx].text
        i, d = tracked_replace(paras[idx]._p, old, new, ids, date=date)
        stats["insertions"] += i
        stats["deletions"] += d
    anchor = paras[last_ref_idx]._p if last_ref_idx is not None else paras[-1]._p
    template = anchor
    rpr = _first_rpr(template)
    for t in new_refs:
        p = _new_para_after(anchor, template)
        _mark_paragraph(p, "w:ins", ids, AUTHOR, date)
        ins = _mark("w:ins", ids, AUTHOR, date)
        ins.append(_run(t, rpr))
        p.append(ins)
        stats["insertions"] += 1
        anchor = p
    for idx, msgs in comments.items():
        if 0 <= idx < len(paras):
            try:
                _comment(doc, paras[idx], "\n\n".join(msgs))
                stats["comments"] += 1
            except Exception:
                pass
    doc.save(str(tracked_path))
    return stats


def write_comparison_docx(prev_texts: list[str], new_texts: list[str], path):
    """Tracked-changes comparison of the previous revised version against the new draft."""
    doc = Document()
    doc.add_heading("Draft comparison: previous revised version -> new draft", 1)
    doc.add_paragraph("Deletions/insertions show how the new draft differs from the previous revision round. "
                      "Use Review > Track Changes in Word to navigate.")
    ids, date = _Ids(20000), _date()
    norm = lambda s: re.sub(r"\s+", " ", s).strip().lower()
    sm = SequenceMatcher(None, [norm(t) for t in prev_texts], [norm(t) for t in new_texts], autojunk=False)
    body = doc.element.body

    def add(text, mode, old=None):
        p = doc.add_paragraph()
        el = p._p
        if mode == "equal":
            el.append(_run(text, None))
        elif mode == "insert":
            _mark_paragraph(el, "w:ins", ids, AUTHOR, date)
            ins = _mark("w:ins", ids, AUTHOR, date)
            ins.append(_run(text, None))
            el.append(ins)
        elif mode == "delete":
            _mark_paragraph(el, "w:del", ids, AUTHOR, date)
            d = _mark("w:del", ids, AUTHOR, date)
            d.append(_run(text, None, deleted=True))
            el.append(d)
        else:
            tracked_replace(el, old, text, ids, date=date)

    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            for t in new_texts[j1:j2]:
                add(t, "equal")
        elif op == "delete":
            for t in prev_texts[i1:i2]:
                add(t, "delete")
        elif op == "insert":
            for t in new_texts[j1:j2]:
                add(t, "insert")
        else:
            olds, news = prev_texts[i1:i2], new_texts[j1:j2]
            for k in range(max(len(olds), len(news))):
                if k < len(olds) and k < len(news):
                    add(news[k], "replace", olds[k])
                elif k < len(olds):
                    add(olds[k], "delete")
                else:
                    add(news[k], "insert")
    _ = body
    doc.save(str(path))


# ======================================================================= report helpers
STATUS_COLOURS = {"Verified": "C6EFCE", "Partially verified": "FFEB9C", "Not verified": "E7E6E6",
                  "Incorrect": "FFC7CE", "Requires author confirmation": "FCE4D6"}


def _shade(cell, hex_fill):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill)
    tcPr.append(shd)


def _table(doc, header, rows, status_col=None, font=8.5):
    t = doc.add_table(rows=1, cols=len(header))
    t.style = "Table Grid"
    for i, h in enumerate(header):
        c = t.rows[0].cells[i]
        c.text = ""
        r = c.paragraphs[0].add_run(str(h))
        r.bold = True
        r.font.size = Pt(font)
        _shade(c, "D9E2F3")
    for row in rows:
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].text = ""
            r = cells[i].paragraphs[0].add_run(str(v if v is not None else ""))
            r.font.size = Pt(font)
            if status_col is not None and i == status_col and str(v) in STATUS_COLOURS:
                _shade(cells[i], STATUS_COLOURS[str(v)])
    doc.add_paragraph()
    return t


def _base_doc(title, ctx):
    from ..version import CREATOR
    doc = Document()
    doc.core_properties.author = f"Tobofry (created by {CREATOR})"
    doc.core_properties.comments = f"Generated by Tobofry, software created by {CREATOR}"
    st = doc.styles["Normal"]
    st.font.name = "Calibri"
    st.font.size = Pt(11)
    doc.add_heading(title, 0)
    meta = doc.add_paragraph()
    meta.add_run(f"Manuscript: {ctx['file']}\n").bold = True
    a = ctx["analysis"]
    meta.add_run(f"Field: {a.get('field')} {('/ ' + a['subfield']) if a.get('subfield') else ''}\n"
                 f"Manuscript type: {a.get('manuscript_type')}\n"
                 f"Generated: {ctx['date']} by Tobofry (software created by Dr. Gurumurthy) v{ctx['version']} using {ctx['model']}")
    return doc


def _note(doc, text, colour=(0x80, 0x30, 0x00)):
    p = doc.add_paragraph()
    r = p.add_run(text)
    r.italic = True
    r.font.color.rgb = RGBColor(*colour)
    return p


BASIS_TEXT = [
    ("Independent (Crossref/OpenAlex)", "The app looked the item up in an external bibliographic database."),
    ("Recent literature L# (OpenAlex)", "Support comes from a real 2024-2026 record found by the app; the AI judged it "
                                         "from title/abstract only, so confirm against the full text."),
    ("Model knowledge", "The AI model's own judgement. This is NOT independent verification."),
    ("Manuscript-internal", "Consistency checks within the uploaded file only (numbering, cross-references, "
                            "abstract vs results)."),
]


# ======================================================================= change log (xlsx)
def write_changelog_xlsx(path, ctx):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    head_fill = PatternFill("solid", fgColor="D9E2F3")

    def sheet(ws, header, rows, widths, status_col=None):
        ws.append(header)
        for c in ws[1]:
            c.font = Font(bold=True)
            c.fill = head_fill
        for r in rows:
            ws.append([str(x) if x is not None else "" for x in r])
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[ws.cell(1, i).column_letter].width = w
        for row in ws.iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")
            if status_col is not None:
                v = row[status_col].value
                if v in STATUS_COLOURS:
                    row[status_col].fill = PatternFill("solid", fgColor=STATUS_COLOURS[v])
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

    ws = wb.active
    ws.title = "Change log"
    sheet(ws, ["#", "Section", "Location", "Category", "Original issue", "Revision made", "Reason", "Evidence",
               "Status", "Original text", "Revised text"],
          [[i, r["section"], r["location"], r["category"], r["issue"], r["change"], r["reason"], r["evidence"],
            r["status"], r["original"], r["revised"]] for i, r in enumerate(ctx["changelog"], 1)],
          [5, 14, 26, 12, 35, 35, 35, 28, 22, 60, 60])
    ref_rows = [[r.label, r.status, "Yes" if r.retracted else "", "; ".join(r.issues), r.original, r.suggested,
                 r.url or (f"https://doi.org/{r.doi}" if r.doi else "")] for r in ctx["refs"]]
    ref_rows += [[f"NEW {nr['number'] or ''}".strip(), "Verified", "", "Added from OpenAlex (2024-2026)", "",
                  nr["text"], nr["item"]["url"]] for nr in ctx["new_refs"]]
    sheet(wb.create_sheet("References"), ["Ref", "Status", "Retracted", "Issues", "Original entry",
                                          "Suggested / corrected entry", "Link"], ref_rows,
          [8, 22, 9, 50, 60, 60, 35], status_col=1)
    sheet(wb.create_sheet("Claims"), ["Location", "Claim", "Status", "Basis", "Note", "Source"],
          [[c["location"], c["claim"], c["status"], c["basis"], c["note"], c["source"]] for c in ctx["claims"]],
          [26, 60, 22, 24, 50, 30], status_col=2)
    g = ctx["global"]
    ft = [[x["item"], "Code check", x["status"], x["note"], ""] for x in ctx["figtab_code"]]
    ft += [[x.get("item"), x.get("checks"), x["status"], x.get("note"), x.get("suggested_fix")] for x in g.get("figures_tables", [])]
    sheet(wb.create_sheet("Figures & Tables"), ["Item", "Checks", "Status", "Note", "Suggested fix"], ft,
          [16, 40, 22, 60, 50], status_col=2)
    sheet(wb.create_sheet("Unresolved"), ["#", "Location", "Issue", "Recommended action", "Found by"],
          [[i, u["location"], u["issue"], u["action"], u["source"]] for i, u in enumerate(ctx["unresolved"], 1)],
          [5, 26, 70, 50, 18])
    sheet(wb.create_sheet("Quality control"), ["Check", "Result", "Detail"], [list(q) for q in ctx["qc"]], [50, 10, 80])
    wb.save(str(path))


# ======================================================================= evidence report
def write_report_docx(path, ctx):
    doc = _base_doc("Scientific Verification and Evidence Report", ctx)
    refs, claims, g = ctx["refs"], ctx["claims"], ctx["global"]
    _note(doc, "Important: this report was produced with AI assistance. Bibliographic data were checked "
               "independently against Crossref/OpenAlex. Scientific claims were assessed by an AI model and are "
               "labelled by basis; model assessments are not independent verification. The manuscript must not "
               "be described as fully verified while items below remain open.")
    if ctx.get("offline"):
        _note(doc, "Online lookups were disabled for this run: no reference or literature was independently checked.")

    doc.add_heading("How to read the basis column", 1)
    _table(doc, ["Basis", "Meaning"], BASIS_TEXT)

    doc.add_heading("Summary", 1)
    rc = Counter(r.status for r in refs)
    cc = Counter(c["status"] for c in claims)
    fc = Counter(x["status"] for x in ctx["figtab_code"] + g.get("figures_tables", []))
    rows = [[s, rc.get(s, 0), cc.get(s, 0), fc.get(s, 0)] for s in
            ["Verified", "Partially verified", "Not verified", "Incorrect", "Requires author confirmation"]]
    _table(doc, ["Status", "References", "Claims (model-assessed)", "Figures/tables"], rows, status_col=0)
    applied = sum(1 for r in ctx["changelog"] if r["status"] == "Applied")
    doc.add_paragraph(f"Revisions applied: {applied}. Revisions proposed but not applied: "
                      f"{len(ctx['changelog']) - applied}. New references added: {len(ctx['new_refs'])}. "
                      f"Retracted references found: {sum(1 for r in refs if r.retracted)}. "
                      f"Open items: {len(ctx['unresolved'])}.")

    doc.add_heading("1. Claims independently verified", 1)
    ver = [r for r in refs if r.status == "Verified"]
    doc.add_paragraph(f"{len(ver)} of {len(refs)} reference entries were independently matched to their Crossref "
                      "record (title, authors, year, journal, volume, pages, DOI). Independent verification in this "
                      "app covers bibliographic data, DOIs and retraction status; it does not cover experimental "
                      "results, which only the authors' data can confirm.")
    ind = [c for c in claims if "literature" in c["basis"].lower()]
    if not ind:
        doc.add_paragraph("No scientific claim was independently verified against an external database.")

    doc.add_heading("2. Claims supported by recent publications", 1)
    rows = [[c["location"], c["claim"], c["status"], c["source"]] for c in ind]
    rows += [[r["location"], r["change"], "Applied", r["evidence"]] for r in ctx["changelog"]
             if "new ref" in r["evidence"] and r["status"] == "Applied"]
    if rows:
        _table(doc, ["Location", "Claim / update", "Status", "Source"], rows, status_col=2)
        _note(doc, "Support was judged from title/abstract. Confirm each against the full article.")
    else:
        doc.add_paragraph("None.")

    doc.add_heading("3. References checked and verification status", 1)
    if refs:
        _table(doc, ["Ref", "Status", "Issues", "DOI / link"],
               [[r.label, r.status, ("RETRACTED. " if r.retracted else "") + "; ".join(r.issues[:4]),
                 r.url or r.doi] for r in refs], status_col=1)
    else:
        doc.add_paragraph("No reference list was detected.")
    c = ctx["citations"]
    doc.add_paragraph(f"Citation style detected: {c['style']}. Cited but not listed: "
                      f"{', '.join(c['cited_not_listed'][:30]) or 'none'}. Listed but not cited: "
                      f"{', '.join(c['listed_not_cited'][:30]) or 'none'}. {c['order_note']}")

    doc.add_heading("4. Numerical data and statistical checks", 1)
    ms_rows = [[x.get("location"), x.get("issue"), x["status"], x.get("note")] for x in g.get("methods_stats", [])]
    ms_rows += [[x.get("location"), x.get("claim"), x["status"], x.get("note")] for x in g.get("consistency", [])]
    num_claims = [c for c in claims if re.search(r"\d", c["claim"])]
    ms_rows += [[c["location"], c["claim"], c["status"], f"{c['basis']}: {c['note']}"] for c in num_claims]
    if ms_rows:
        _table(doc, ["Location", "Item", "Status", "Note / basis"], ms_rows, status_col=2)
    doc.add_paragraph("Automatic safeguard: every proposed revision was compared number-by-number with the original; "
                      "revisions that changed numbers in the Results were not applied.")

    doc.add_heading("5. Tables and figures reviewed", 1)
    rows = [[x["item"], "numbering / in-text citation (code)", x["status"], x["note"]] for x in ctx["figtab_code"]]
    rows += [[x.get("item"), x.get("checks"), x["status"], x.get("note")] for x in g.get("figures_tables", [])]
    _table(doc, ["Item", "Checks", "Status", "Note"], rows, status_col=2) if rows else doc.add_paragraph("None found.")
    if ctx["kind"] == "pdf":
        _note(doc, "PDF input: figure images could not be inspected, only captions and extracted text.")

    doc.add_heading("6. Corrections made", 1)
    cat = Counter(r["category"] or "other" for r in ctx["changelog"] if r["status"] == "Applied")
    doc.add_paragraph(", ".join(f"{k}: {v}" for k, v in cat.most_common()) or "No text revisions applied.")
    doc.add_paragraph(f"Bibliographic corrections suggested for {sum(1 for r in refs if r.suggested and r.status != 'Verified')} "
                      "reference(s) (see the corrected reference list). Every change is listed in the change log.")

    doc.add_heading("7. Unresolved discrepancies", 1)
    disc = [u for u in ctx["unresolved"] if u["source"] in ("consistency check", "claim check", "safety check",
                                                              "model review", "figure/table check")]
    _table(doc, ["Location", "Issue", "Action"], [[u["location"], u["issue"], u["action"]] for u in disc]) \
        if disc else doc.add_paragraph("None recorded.")

    doc.add_heading("8. Information requiring author confirmation", 1)
    conf = [c for c in claims if c["status"] == "Requires author confirmation"]
    conf_rows = [[c["location"], c["claim"], c["note"]] for c in conf]
    conf_rows += [[r.label, "Reference entry", "; ".join(r.issues)] for r in refs if r.status == "Requires author confirmation"]
    _table(doc, ["Location", "Item", "Why"], conf_rows) if conf_rows else doc.add_paragraph("None.")

    doc.add_heading("9. Newly added references", 1)
    if ctx["new_refs"]:
        _table(doc, ["Reference", "Link", "Found with search"],
               [[nr["text"], nr["item"]["url"], nr["item"].get("query", "")] for nr in ctx["new_refs"]])
    else:
        doc.add_paragraph("None.")

    doc.add_heading("10. Limitations of the verification process", 1)
    lims = [
        "AI models can misjudge or miss errors; every applied change should be reviewed by the authors.",
        "Scientific claims labelled 'model knowledge' were not independently verified.",
        "Recent literature support was judged from titles/abstracts (OpenAlex), not full texts.",
        "Books, reports, websites, preprints and non-Crossref DOIs often cannot be matched and appear as 'Not verified'.",
        "Retraction status relies on Crossref update notices and OpenAlex flags, which can lag.",
        "Gene/protein/organism identifiers and database accessions were reviewed by the AI only, not looked up.",
        "Figure images and raw data were not available; only captions, table text and written results were compared.",
        "In-text citation matching is heuristic (bracket numbers or author + year).",
    ]
    if ctx["kind"] != "docx":
        lims.append("The input was not a Word file, so the revised documents were rebuilt from extracted text and "
                    "original formatting, figures and tables are not carried over.")
    if any("reference-manager" in r["status"] for r in ctx["changelog"]):
        lims.append("Paragraphs with reference-manager fields (EndNote/Zotero/Mendeley) were not rewritten; "
                    "suggestions were added as comments so the live citations keep working.")
    for l in lims:
        doc.add_paragraph(l, style="List Bullet")

    doc.add_heading("Quality control", 1)
    _table(doc, ["Check", "Result", "Detail"], [list(q) for q in ctx["qc"]])

    if g.get("research_gaps"):
        doc.add_heading("Research gaps identified", 1)
        for x in g["research_gaps"]:
            doc.add_paragraph(str(x), style="List Bullet")
    if ctx.get("previous"):
        doc.add_heading("Issues from the previous revision round", 1)
        rows = [[x.get("issue"), x.get("status"), x.get("note")] for x in g.get("previous_issues_status", [])]
        _table(doc, ["Issue", "Status", "Note"], rows) if rows else doc.add_paragraph("No assessment returned.")
    doc.save(str(path))


def write_references_docx(path, ctx):
    doc = _base_doc("Corrected Reference List", ctx)
    _note(doc, "Suggested entries are generated from Crossref metadata in a neutral format; adapt them to the "
               "journal's style. Entries that could not be matched are kept as written and flagged.")
    doc.add_heading("Reference list", 1)
    for r in ctx["refs"]:
        p = doc.add_paragraph()
        p.add_run(f"{r.label}  ").bold = True
        st = p.add_run(f"[{r.status}{' - RETRACTED' if r.retracted else ''}]")
        st.italic = True
        st.font.color.rgb = RGBColor(0x00, 0x70, 0x30) if r.status == "Verified" else RGBColor(0xC0, 0x00, 0x00)
        if r.suggested and r.status in ("Verified", "Partially verified"):
            doc.add_paragraph(re.sub(r"^\[\d+\]\s*", "", r.suggested))
        else:
            doc.add_paragraph(re.sub(r"^\s*\[?\d{1,3}[\].)]?\s+", "", r.original))
        if r.status != "Verified" and r.issues:
            _note(doc, "Note: " + " ".join(r.issues))
        if r.status != "Verified" and r.status != "Partially verified" and r.suggested:
            _note(doc, "Possible match (confirm before using): " + r.suggested, (0x40, 0x40, 0x40))
    if ctx["new_refs"]:
        doc.add_heading("New references added (2024-2026)", 1)
        for nr in ctx["new_refs"]:
            doc.add_paragraph(nr["text"])
    doc.save(str(path))


def write_figtab_docx(path, ctx):
    doc = _base_doc("Tables and Figures Review", ctx)
    g = ctx["global"]
    rows = [[x["item"], "numbering / in-text citation", x["status"], x["note"], ""] for x in ctx["figtab_code"]]
    rows += [[x.get("item"), x.get("checks"), x["status"], x.get("note"), x.get("suggested_fix")]
             for x in g.get("figures_tables", [])]
    doc.add_heading("Item-by-item review", 1)
    _table(doc, ["Item", "Checks", "Status", "Note", "Suggested fix"], rows, status_col=2) if rows \
        else doc.add_paragraph("No figures or tables were detected.")
    doc.add_heading("Recommended additional figures/tables", 1)
    sug = g.get("suggested_new_figures_tables", [])
    if sug:
        _table(doc, ["Title", "Rationale", "Data in manuscript that supports it"],
               [[s.get("title"), s.get("rationale"), s.get("data_source")] for s in sug if isinstance(s, dict)])
        _note(doc, "These are recommendations only. The app does not generate figures from data it does not have.")
    else:
        doc.add_paragraph("None recommended.")
    doc.save(str(path))


def write_unresolved_docx(path, ctx):
    doc = _base_doc("Unresolved Issues and Recommended Actions", ctx)
    items = ctx["unresolved"]
    if not items:
        doc.add_paragraph("No open items were recorded.")
    order = ["safety check", "claim check", "consistency check", "model review", "reference check",
             "citation check", "figure/table check"]
    for src in order + sorted({u["source"] for u in items} - set(order)):
        group = [u for u in items if u["source"] == src]
        if not group:
            continue
        doc.add_heading(src.capitalize() + f" ({len(group)})", 1)
        _table(doc, ["#", "Location", "Issue", "Recommended action"],
               [[i, u["location"], u["issue"], u["action"]] for i, u in enumerate(group, 1)])
    doc.save(str(path))
