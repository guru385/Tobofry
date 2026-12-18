"""Journal submission package: turns the approved final version into the files a journal asks for.

Manuscript in the journal's layout (line spacing, line and page numbers, font, figure legends after the references,
tables at the end or separate), figures as separate files with a captions file, tables as separate files, highlights,
graphical abstract, cover letter, declarations, and a checklist that compares the package with the journal's rules.

Publisher rules below come from the publishers' author guides (checked December 2026). Individual journals often add
their own rules: open the journal's guide for authors and adjust the settings - every rule can be changed in the
window, and your own journals can be saved.
"""
from __future__ import annotations

import copy
import datetime as _dt
import json
import re
import zipfile
from pathlib import Path

from .. import config
from . import styles as S

# Rules: None = not specified by the publisher (no check).
PROFILES = {
    "Generic (check the journal's guide)": {
        "style": None, "abstract_max": None, "keywords": None, "highlights": None, "highlight_chars": None,
        "graphical_abstract": None, "spacing": "double", "line_numbers": True, "page_numbers": True,
        "font": "Times New Roman", "size": 12, "figures": "separate", "figure_format": "TIFF", "dpi": 300,
        "legends_after_refs": True, "tables": "end", "title_page": "in manuscript", "cover_letter": True,
        "notes": "General layout most journals accept for a first submission."},
    "Elsevier": {
        "style": None, "abstract_max": None, "keywords": (1, 7), "highlights": (3, 5), "highlight_chars": 85,
        "graphical_abstract": {"w": 1328, "h": 531, "dpi": 300, "required": False},
        "spacing": "double", "line_numbers": True, "page_numbers": True, "font": "Times New Roman", "size": 12,
        "figures": "separate", "figure_format": "TIFF", "dpi": 300, "legends_after_refs": True, "tables": "end",
        "title_page": "in manuscript", "cover_letter": True, "ai_declaration": True,
        "notes": "Highlights: 3-5 bullet points, each at most 85 characters including spaces, in a separate Word "
                 "file. Graphical abstract: at least 1328 x 531 pixels (w x h) at 300 dpi, separate file. Many "
                 "Elsevier journals accept 'Your Paper Your Way' (any layout) for the first submission."},
    "Cell Press": {
        "style": "Cell", "abstract_max": None, "keywords": None, "highlights": (3, 4), "highlight_chars": 85,
        "graphical_abstract": {"w": 1200, "h": 1200, "dpi": 300, "required": True},
        "spacing": "double", "line_numbers": True, "page_numbers": True, "font": "Arial", "size": 12,
        "figures": "separate", "figure_format": "TIFF", "dpi": 300, "legends_after_refs": True, "tables": "end",
        "title_page": "in manuscript", "cover_letter": True, "ai_declaration": True,
        "notes": "Highlights: 3-4 bullet points of at most 85 characters. Graphical abstract required; check the "
                 "journal's size rules (square layout shown here as a starting point)."},
    "MDPI": {
        "style": "ACS", "abstract_max": 200, "keywords": (3, 10), "highlights": None, "highlight_chars": None,
        "graphical_abstract": {"w": 1200, "h": 600, "dpi": 300, "required": False},
        "spacing": "single", "line_numbers": True, "page_numbers": True, "font": "Palatino Linotype", "size": 10,
        "figures": "in text", "figure_format": "original", "dpi": 300, "legends_after_refs": False,
        "tables": "in text", "title_page": "in manuscript", "cover_letter": True,
        "notes": "Abstract: one paragraph of about 200 words maximum. Keywords: three to ten. References numbered "
                 "in order of appearance in square brackets placed before punctuation, e.g. [1], [1-3] or [1,3]. "
                 "MDPI provides a Word template - use it for the final layout."},
    "PLOS": {
        "style": "Vancouver", "abstract_max": 300, "keywords": None, "highlights": None, "highlight_chars": None,
        "graphical_abstract": None, "spacing": "double", "line_numbers": True, "page_numbers": True,
        "font": "Times New Roman", "size": 12, "figures": "separate", "figure_format": "TIFF", "dpi": 300,
        "legends_after_refs": True, "tables": "end", "title_page": "in manuscript", "cover_letter": True,
        "cover_letter_pages": 1,
        "notes": "Double-spaced, continuous line numbers and page numbers. Abstract at most 300 words. Figures as "
                 "separate TIFF or EPS files at 300-600 ppi, at most 10 MB each; figure legends after the "
                 "references. Cover letter at most one page. Title in title case plus a short title."},
    "Springer Nature / BMC": {
        "style": "Vancouver", "abstract_max": None, "keywords": None, "highlights": None, "highlight_chars": None,
        "graphical_abstract": None, "spacing": "double", "line_numbers": True, "page_numbers": True,
        "font": "Times New Roman", "size": 12, "figures": "separate", "figure_format": "TIFF", "dpi": 300,
        "legends_after_refs": True, "tables": "end", "title_page": "in manuscript", "cover_letter": True,
        "notes": "Rules differ by journal (Nature journals use their own numeric style; BMC journals Vancouver). "
                 "Set the abstract limit and style from the journal's submission guidelines."},
    "Frontiers": {
        "style": "Harvard", "abstract_max": None, "keywords": None, "highlights": None, "highlight_chars": None,
        "graphical_abstract": None, "spacing": "single", "line_numbers": True, "page_numbers": True,
        "font": "Times New Roman", "size": 12, "figures": "separate", "figure_format": "TIFF", "dpi": 300,
        "legends_after_refs": True, "tables": "in text", "title_page": "in manuscript", "cover_letter": True,
        "notes": "Frontiers uses an author-date (Harvard-type) style. Check the journal page for article-type word "
                 "and abstract limits."},
    "Wiley": {
        "style": None, "abstract_max": None, "keywords": None, "highlights": None, "highlight_chars": None,
        "graphical_abstract": None, "spacing": "double", "line_numbers": True, "page_numbers": True,
        "font": "Times New Roman", "size": 12, "figures": "separate", "figure_format": "TIFF", "dpi": 300,
        "legends_after_refs": True, "tables": "end", "title_page": "separate", "cover_letter": True,
        "notes": "Many Wiley journals use a separate title page for anonymous review. Check the journal's guide."},
    "Taylor & Francis": {
        "style": None, "abstract_max": None, "keywords": None, "highlights": None, "highlight_chars": None,
        "graphical_abstract": None, "spacing": "double", "line_numbers": False, "page_numbers": True,
        "font": "Times New Roman", "size": 12, "figures": "separate", "figure_format": "TIFF", "dpi": 300,
        "legends_after_refs": True, "tables": "end", "title_page": "separate", "cover_letter": True,
        "notes": "Many T&F journals accept 'any reasonable format' for the first submission and use anonymous "
                 "review (separate title page)."},
}

PUBLISHER_HINTS = [("elsevier", "Elsevier"), ("cell press", "Cell Press"), ("mdpi", "MDPI"),
                   ("multidisciplinary digital publishing", "MDPI"), ("public library of science", "PLOS"),
                   ("plos", "PLOS"), ("springer", "Springer Nature / BMC"), ("nature", "Springer Nature / BMC"),
                   ("biomed central", "Springer Nature / BMC"), ("bmc", "Springer Nature / BMC"),
                   ("frontiers", "Frontiers"), ("wiley", "Wiley"), ("taylor", "Taylor & Francis"),
                   ("routledge", "Taylor & Francis")]

# A starting list of journals (name -> profile). Journal Finder results and your own journals are added to it.
JOURNALS = {
    "PLOS ONE": "PLOS", "PLOS Medicine": "PLOS", "PLOS Biology": "PLOS", "PLOS Pathogens": "PLOS",
    "Scientific Reports": "Springer Nature / BMC", "Nature Communications": "Springer Nature / BMC",
    "BMC Infectious Diseases": "Springer Nature / BMC", "BMC Microbiology": "Springer Nature / BMC",
    "BMC Medicine": "Springer Nature / BMC", "Antibiotics": "MDPI", "Microorganisms": "MDPI",
    "International Journal of Molecular Sciences": "MDPI", "Pharmaceutics": "MDPI", "Viruses": "MDPI",
    "Frontiers in Microbiology": "Frontiers", "Frontiers in Immunology": "Frontiers",
    "Frontiers in Pharmacology": "Frontiers", "Frontiers in Cellular and Infection Microbiology": "Frontiers",
    "Heliyon": "Elsevier", "International Journal of Antimicrobial Agents": "Elsevier",
    "Journal of Infection": "Elsevier", "Biomedicine & Pharmacotherapy": "Elsevier", "Microbial Pathogenesis": "Elsevier",
    "Journal of Global Antimicrobial Resistance": "Elsevier", "Cell Reports": "Cell Press", "iScience": "Cell Press",
    "Journal of Applied Microbiology": "Wiley", "MicrobiologyOpen": "Wiley",
    "Journal of Medical Microbiology": "Generic (check the journal's guide)",
    "Indian Journal of Medical Research": "Generic (check the journal's guide)",
    "Indian Journal of Medical Microbiology": "Elsevier",
}


def _user_file():
    return config.app_dir() / "my_journals.json"


def user_journals() -> dict:
    try:
        return json.loads(_user_file().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def save_user_journal(name, rules: dict):
    d = user_journals()
    d[name] = rules
    _user_file().write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")


def all_journals(db=None) -> list[str]:
    names = set(JOURNALS) | set(user_journals())
    if db is not None:
        try:
            for r in db.conn.execute("SELECT DISTINCT name FROM journals").fetchall():
                names.add(r[0])
        except Exception:  # noqa: BLE001
            pass
    return sorted(names, key=str.lower)


def profile_for(journal: str, publisher: str = "") -> tuple[str, dict]:
    uj = user_journals()
    if journal in uj:
        return journal, dict(uj[journal])
    if journal in JOURNALS:
        k = JOURNALS[journal]
        return k, dict(PROFILES[k])
    low = (publisher or journal or "").lower()
    for hint, k in PUBLISHER_HINTS:
        if hint in low:
            return k, dict(PROFILES[k])
    return "Generic (check the journal's guide)", dict(PROFILES["Generic (check the journal's guide)"])


# ----------------------------------------------------------------------------- Word helpers
def _paras_text(doc):
    return [p.text for p in doc.paragraphs]


def _find(texts, rx, start=0):
    for i in range(start, len(texts)):
        if re.match(rx, texts[i] or "", re.I):
            return i
    return None


def _set_layout(doc, rules):
    from docx.enum.text import WD_LINE_SPACING
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt
    spacing = {"double": 2.0, "1.5": 1.5, "single": 1.0}.get(str(rules.get("spacing")), 2.0)
    for st in doc.styles:
        try:
            if st.type == 1 and st.name in ("Normal", "Body Text", "List Paragraph"):
                st.font.name = rules.get("font") or "Times New Roman"
                st.font.size = Pt(rules.get("size") or 12)
                rpr = st.element.get_or_add_rPr()
                fonts = rpr.find(qn("w:rFonts"))
                if fonts is None:
                    fonts = OxmlElement("w:rFonts")
                    rpr.insert(0, fonts)
                for a in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
                    fonts.set(qn(a), rules.get("font") or "Times New Roman")
        except Exception:  # noqa: BLE001
            pass
    for p in doc.paragraphs:
        pf = p.paragraph_format
        pf.line_spacing_rule = {2.0: WD_LINE_SPACING.DOUBLE, 1.5: WD_LINE_SPACING.ONE_POINT_FIVE,
                                1.0: WD_LINE_SPACING.SINGLE}[spacing]
    for sec in doc.sections:
        for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
            setattr(sec, side, Cm(2.54))
        sp = sec._sectPr
        for x in sp.findall(qn("w:lnNumType")):
            sp.remove(x)
        if rules.get("line_numbers"):
            ln = OxmlElement("w:lnNumType")
            ln.set(qn("w:countBy"), "1")
            ln.set(qn("w:restart"), "continuous")
            # lnNumType must come before pgNumType/cols/... : put it right after pgMar/pgSz when present
            anchor = sp.find(qn("w:pgMar"))
            (anchor.addnext(ln) if anchor is not None else sp.insert(0, ln))
        if rules.get("page_numbers"):
            ft = sec.footer
            ft.is_linked_to_previous = False
            p = ft.paragraphs[0] if ft.paragraphs else ft.add_paragraph()
            if not p._p.findall(".//" + qn("w:fldSimple")):
                p.alignment = 1
                fld = OxmlElement("w:fldSimple")
                fld.set(qn("w:instr"), "PAGE")
                r = OxmlElement("w:r")
                t = OxmlElement("w:t")
                t.text = "1"
                r.append(t)
                fld.append(r)
                p._p.append(fld)


def _page_break_before(p):
    p.paragraph_format.page_break_before = True


def _images_in_order(docx_path):
    """(index, name, bytes) of every embedded picture, in document order."""
    from docx import Document
    from docx.oxml.ns import qn
    doc = Document(str(docx_path))
    rels = doc.part.rels
    out = []
    for p_i, p in enumerate(doc.paragraphs):
        for blip in p._p.findall(".//" + qn("a:blip")):
            rid = blip.get(qn("r:embed"))
            if rid in rels and "image" in rels[rid].reltype:
                part = rels[rid].target_part
                out.append((p_i, Path(part.partname).name, part.blob))
    return out


CAPTION_FIG = re.compile(r"^\s*(fig(?:ure)?\.?)\s*(S?\d+)[.:]?\s*", re.I)
CAPTION_TAB = re.compile(r"^\s*(table)\s*(S?\d+)[.:]?\s*", re.I)


# ----------------------------------------------------------------------------- the builder
def build(final_docx, out_dir, journal, rules: dict, meta: dict | None = None, client=None, log=None,
          ga_source: str | None = None) -> dict:
    """Build the package. meta: title, article_type, editor, corresponding, email, affiliation, reviewers, funding,
    coi, data, ethics, ai_use. Returns {"folder", "files", "checks"}."""
    from docx import Document
    from docx.shared import Pt
    log = log or (lambda m: None)
    meta = dict(meta or {})
    safe = re.sub(r"[^A-Za-z0-9 _-]", "", journal).strip().replace(" ", "_")[:50] or "Journal"
    out = Path(out_dir) / f"Submission_{safe}_{_dt.datetime.now():%Y%m%d_%H%M}"
    (out / "Figures").mkdir(parents=True, exist_ok=True)
    files, checks = [], []

    # 1. citation style
    src = Path(final_docx)
    if rules.get("style"):
        try:
            from . import workflow as W
            o = W.default_options()
            o["steps"] = {k: {"on": k == "references", "mode": "auto"} for k, _, _ in W.STEPS}
            o["target_style"] = rules["style"]
            o["verify_refs"] = False
            wf = W.Workflow(src, out / "_style", {}, options=o, events=lambda ev: None)
            wf.run()
            src = wf.final
            log(f"Citations converted to {rules['style']}.")
        except Exception as e:  # noqa: BLE001
            log(f"Citation style not changed ({e}); the manuscript keeps its own style.")

    doc = Document(str(src))
    texts = _paras_text(doc)
    title = meta.get("title") or next((t for t in texts if t.strip()), "Manuscript")
    meta["title"] = title

    # 2. figures out of the manuscript, captions collected
    imgs = _images_in_order(src)
    fig_caps, tab_caps = [], []
    for i, t in enumerate(texts):
        if CAPTION_FIG.match(t or "") and len(t) < 1500:
            fig_caps.append((i, t.strip()))
        elif CAPTION_TAB.match(t or "") and len(t) < 600:
            tab_caps.append((i, t.strip()))
    fig_files = []
    for k, (_, name, blob) in enumerate(imgs, 1):
        ext = Path(name).suffix.lower() or ".png"
        target_fmt = (rules.get("figure_format") or "original").upper()
        p = out / "Figures" / f"Figure_{k}{ext}"
        p.write_bytes(blob)
        if target_fmt in ("TIFF", "PNG") and ext not in (".emf", ".wmf", ".svg"):
            try:
                from PIL import Image
                im = Image.open(p)
                dpi = int(rules.get("dpi") or 300)
                new = p.with_suffix(".tif" if target_fmt == "TIFF" else ".png")
                if im.mode in ("RGBA", "P") and target_fmt == "TIFF":
                    im = im.convert("RGB")
                im.save(new, dpi=(dpi, dpi), **({"compression": "tiff_lzw"} if target_fmt == "TIFF" else {}))
                if new != p:
                    p.unlink()
                p = new
                if min(im.size) < 1000:
                    checks.append(("Figure %d resolution" % k, "check",
                                   f"{im.size[0]} x {im.size[1]} pixels - may be too small for print at {dpi} dpi; "
                                   "export the original figure at higher resolution."))
            except Exception as e:  # noqa: BLE001
                log(f"Figure {k}: kept in its original format ({e}).")
        fig_files.append(p)
    if fig_files:
        log(f"{len(fig_files)} figure(s) saved as separate files.")
    if fig_caps:
        d = Document()
        d.add_heading("Figure legends", 1)
        for _, c in fig_caps:
            d.add_paragraph(c)
        d.save(str(out / "Figure_legends.docx"))
        files.append(out / "Figure_legends.docx")

    # 3. tables as separate files (with their caption)
    tab_files = []
    for k, tbl in enumerate(doc.tables, 1):
        d = Document()
        cap = tab_caps[k - 1][1] if k - 1 < len(tab_caps) else f"Table {k}"
        d.add_paragraph(cap).runs[0].bold = True
        d.element.body.insert(len(d.element.body) - 1, copy.deepcopy(tbl._tbl))
        p = out / f"Table_{k}.docx"
        d.save(str(p))
        tab_files.append(p)
    files += tab_files

    # 4. the manuscript layout
    body = doc.element.body
    from docx.oxml.ns import qn
    if rules.get("figures") == "separate":
        for p in doc.paragraphs:
            drs = p._p.findall(".//" + qn("w:drawing")) + p._p.findall(".//" + qn("w:pict"))
            for dr in drs:
                r = dr.getparent()
                if r is not None and r.getparent() is not None:
                    r.getparent().remove(r)
            if drs and not p.text.strip() and not p._p.findall(".//" + qn("w:drawing")) and p._p.getparent() is not None \
                    and not p._p.findall(".//" + qn("w:sectPr")):
                body.remove(p._p)              # the empty line the picture left behind
    caption_paras = {i for i, _ in fig_caps}
    paras = list(doc.paragraphs)
    moved_caps = []
    if rules.get("legends_after_refs") and fig_caps:
        for i in sorted(caption_paras, reverse=True):
            el = paras[i]._p
            moved_caps.insert(0, el)
            body.remove(el)
    moved_tabs = []
    if rules.get("tables") in ("end", "separate"):
        tab_cap_idx = {i for i, _ in tab_caps}
        for i in sorted(tab_cap_idx, reverse=True):
            el = paras[i]._p
            if el.getparent() is not None:
                body.remove(el)
        for k, tbl in enumerate(list(doc.tables)):
            body.remove(tbl._tbl)
            cap = tab_caps[k][1] if k < len(tab_caps) else f"Table {k + 1}"
            moved_tabs.append((cap, tbl._tbl))
    sect = body.find(qn("w:sectPr"))

    def append_par(text, bold=False, page_break=False):
        p = doc.add_paragraph()
        r = p.add_run(text)
        r.bold = bold
        if page_break:
            _page_break_before(p)
        if sect is not None:
            body.remove(p._p)
            sect.addprevious(p._p)
        return p
    if moved_caps:
        append_par("Figure legends", bold=True, page_break=True)
        for el in moved_caps:
            (sect.addprevious(el) if sect is not None else body.append(el))
    if rules.get("tables") == "end" and moved_tabs:
        for k, (cap, el) in enumerate(moved_tabs):
            append_par(cap, bold=True, page_break=True)
            (sect.addprevious(el) if sect is not None else body.append(el))

    # separate title page (anonymous review): everything before the Abstract
    texts = _paras_text(doc)
    ab = _find(texts, r"^\s*abstract\b")
    if rules.get("title_page") == "separate" and ab:
        tp = Document()
        for p in list(doc.paragraphs)[:ab]:
            tp.add_paragraph(p.text, style=None)
        tp.save(str(out / "Title_page.docx"))
        files.append(out / "Title_page.docx")
        for p in list(doc.paragraphs)[:ab]:
            if p._p.getparent() is not None:
                body.remove(p._p)
        if title:
            first = doc.paragraphs[0]
            first.insert_paragraph_before(title)
    _set_layout(doc, rules)
    man = out / f"Manuscript_{safe}.docx"
    doc.save(str(man))
    files.insert(0, man)

    # 5. measurements and checks
    texts = _paras_text(doc)
    abstract = _section_text(texts, r"^\s*abstract\b")
    aw = len(abstract.split())
    if rules.get("abstract_max"):
        checks.append(("Abstract length", "ok" if aw <= rules["abstract_max"] else "fix",
                       f"{aw} words (limit {rules['abstract_max']})"))
    else:
        checks.append(("Abstract length", "info", f"{aw} words"))
    kw = _keywords(texts)
    if rules.get("keywords"):
        lo, hi = rules["keywords"]
        checks.append(("Keywords", "ok" if lo <= len(kw) <= hi else "fix", f"{len(kw)} (needs {lo}-{hi})"))
    words = sum(len(t.split()) for t in texts)
    checks.append(("Total words in the manuscript file", "info", str(words)))
    checks.append(("Line spacing", "ok", str(rules.get("spacing"))))
    checks.append(("Line numbers", "ok" if rules.get("line_numbers") else "info",
                   "continuous" if rules.get("line_numbers") else "off"))
    checks.append(("Figures", "ok", f"{len(fig_files)} separate file(s)" if rules.get("figures") == "separate"
                   else f"{len(fig_files)} kept in the text"))
    checks.append(("Tables", "ok", f"{len(tab_files)} table(s); placed: {rules.get('tables')}"))
    if len(fig_caps) != len(fig_files) and fig_files:
        checks.append(("Figure legends", "check", f"{len(fig_caps)} legend(s) for {len(fig_files)} figure(s)"))

    # 6. highlights
    if rules.get("highlights"):
        hl = make_highlights(texts, rules, client, log)
        d = Document()
        d.add_heading("Highlights", 1)
        for h in hl:
            d.add_paragraph(h, style="List Bullet")
        d.save(str(out / "Highlights.docx"))
        files.append(out / "Highlights.docx")
        lo, hi = rules["highlights"]
        mx = rules.get("highlight_chars") or 85
        bad = [h for h in hl if len(h) > mx]
        checks.append(("Highlights", "ok" if lo <= len(hl) <= hi and not bad else "fix",
                       f"{len(hl)} bullet(s); {len(bad)} longer than {mx} characters"))

    # 7. graphical abstract
    ga = rules.get("graphical_abstract")
    if ga:
        p = out / "Graphical_abstract.tif"
        make_graphical_abstract(p, ga, title, ga_source, _section_text(texts, r"^\s*(conclusions?)\b") or abstract)
        files.append(p)
        checks.append(("Graphical abstract", "check" if not ga_source else "ok",
                       f"{ga['w']} x {ga['h']} px at {ga['dpi']} dpi" + ("" if ga_source else
                                                                          " - draft layout: replace it with your own picture")))

    # 8. cover letter and declarations
    cl = out / "Cover_letter.docx"
    write_cover_letter(cl, journal, meta, abstract, client, log, one_page=rules.get("cover_letter_pages") == 1)
    files.append(cl)
    dc = out / "Declarations.docx"
    write_declarations(dc, meta, ai=rules.get("ai_declaration"))
    files.append(dc)

    # 9. checklist and read-me
    ck = out / "Submission_checklist.docx"
    d = Document()
    d.add_heading(f"Submission checklist - {journal}", 0)
    d.add_paragraph(rules.get("notes", ""))
    t = d.add_table(rows=1, cols=3)
    t.style = "Table Grid"
    for c, h in zip(t.rows[0].cells, ("Item", "Status", "Detail")):
        c.text = h
    for item, st, det in checks:
        r = t.add_row().cells
        r[0].text, r[1].text, r[2].text = item, {"ok": "OK", "fix": "FIX", "check": "CHECK", "info": "-"}[st], det
    d.add_paragraph("Before submitting: read the journal's guide for authors; confirm the article type, word limits, "
                    "reference style and figure rules; complete the reporting-guideline checklist if required.")
    for p in d.paragraphs:
        for r in p.runs:
            r.font.size = Pt(10)
    d.save(str(ck))
    files.append(ck)
    readme = out / "README - upload order.txt"
    readme.write_text("Upload in this order (names may differ in the journal's system):\n"
                      + "\n".join(f"{k}. {f.name}" for k, f in enumerate(files + fig_files, 1))
                      + "\n\nAlso upload: the reporting-guideline checklist (e.g. PRISMA) if the journal asks for it.\n",
                      encoding="utf-8")
    zp = out.with_suffix(".zip")
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for f in out.rglob("*"):
            if f.is_file() and "_style" not in f.parts:
                z.write(f, f.relative_to(out))
    return {"folder": out, "zip": zp, "files": files + fig_files, "checks": checks}


def _section_text(texts, head_rx):
    i = _find(texts, head_rx)
    if i is None:
        return ""
    out = []
    for t in texts[i + 1:]:
        if t.strip() and len(t) < 60 and re.match(r"^\s*(keywords?|introduction|background|methods?|results?|"
                                                  r"discussion|references|acknowledg|1\.?\s)", t, re.I):
            break
        out.append(t)
    return " ".join(out).strip()


def _keywords(texts):
    for t in texts:
        m = re.match(r"^\s*key\s*words?\s*[:.\-–]?\s*(.*)$", t or "", re.I)
        if m:
            return [k.strip() for k in re.split(r"[;,·]", m.group(1)) if k.strip()]
    return []


def make_highlights(texts, rules, client=None, log=None):
    lo, hi = rules["highlights"]
    mx = rules.get("highlight_chars") or 85
    abstract = _section_text(texts, r"^\s*abstract\b")
    concl = _section_text(texts, r"^\s*conclusions?\b")
    if client is not None:
        try:
            from ..core.providers import chat_json
            data = chat_json(client, "You write journal highlights. JSON only.",
                             f"Write {hi} highlights (each at most {mx} characters including spaces, no abbreviations, "
                             f"no numbers that are not in the text) for this paper.\nABSTRACT: {abstract}\n"
                             f"CONCLUSIONS: {concl}\nReturn {{\"highlights\": [..]}}", log=log) or {}
            hl = [re.sub(r"\s+", " ", h).strip() for h in data.get("highlights", []) if h.strip()]
            if hl:
                return hl[:hi]
        except Exception:  # noqa: BLE001
            pass
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", abstract + " " + concl) if len(s.split()) > 5]
    keep = [s for s in sents if re.search(r"\b(show|found|reduc|increas|improv|reveal|demonstrat|identif|associat|"
                                          r"effective|novel|first)\w*", s, re.I)] or sents
    out = []
    for s in keep:
        s = re.sub(r"\s*\[[\d,–-]+\]|\s*\([^)]*\d{4}[^)]*\)", "", s).rstrip(".")
        if len(s) > mx:
            cut = s[:mx - 1].rsplit(" ", 1)[0]
            s = cut.rstrip(",;:") + "…"
        out.append(s)
        if len(out) >= hi:
            break
    return out[:hi] if len(out) >= lo else out + ["(add a highlight)"] * (lo - len(out))


def make_graphical_abstract(path, ga, title, source=None, message=""):
    """From a chosen figure (fitted onto the required canvas) or a clean draft layout to replace."""
    from PIL import Image, ImageDraw, ImageFont
    w, h, dpi = ga["w"], ga["h"], ga.get("dpi", 300)
    canvas = Image.new("RGB", (w, h), "white")
    if source and Path(source).exists():
        im = Image.open(source).convert("RGB")
        im.thumbnail((w - 40, h - 40))
        canvas.paste(im, ((w - im.width) // 2, (h - im.height) // 2))
    else:
        d = ImageDraw.Draw(canvas)
        try:
            font = ImageFont.truetype("arial.ttf", max(18, h // 14))
            small = ImageFont.truetype("arial.ttf", max(14, h // 20))
        except Exception:  # noqa: BLE001
            font = small = ImageFont.load_default()
        d.rectangle([4, 4, w - 5, h - 5], outline="#1f4e79", width=4)
        d.text((24, 18), title[:90], fill="#1f4e79", font=font)
        bw = (w - 96) // 3
        for k, lab in enumerate(("Problem", "What we did", "Key finding")):
            x0 = 24 + k * (bw + 24)
            d.rounded_rectangle([x0, h // 3, x0 + bw, h - 40], radius=18, outline="#2e7d32", width=3, fill="#f1f8e9")
            d.text((x0 + 16, h // 3 + 14), lab, fill="#1b5e20", font=small)
        d.text((24, h - 34), "Draft layout - replace with your own picture", fill="#9e9e9e", font=small)
    canvas.save(path, dpi=(dpi, dpi), compression="tiff_lzw")
    return path


def write_cover_letter(path, journal, meta, abstract, client=None, log=None, one_page=False):
    from docx import Document
    from docx.shared import Pt
    today = _dt.date.today().strftime("%d %B %Y")
    summary = ""
    if client is not None and abstract:
        try:
            from ..core.providers import chat_json
            data = chat_json(client, "You write concise, factual cover letters for journal submissions. JSON only.",
                             f"Journal: {journal}. Title: {meta.get('title')}. Abstract: {abstract}\nWrite two short "
                             "paragraphs: (1) what the study did and found, (2) why it suits this journal's readers. "
                             "No claims beyond the abstract. Return {\"text\": \"...\"}", log=log) or {}
            summary = (data.get("text") or "").strip()
        except Exception:  # noqa: BLE001
            summary = ""
    if not summary:
        sents = re.split(r"(?<=[.!?])\s+", abstract or "")
        summary = (" ".join(sents[:2]) + ("\n\n" + " ".join(sents[-2:]) if len(sents) > 3 else "")).strip() or \
            "[Two or three sentences: what you studied, what you found, and why it matters.]"
    d = Document()
    st = d.styles["Normal"]
    st.font.name, st.font.size = "Times New Roman", Pt(11 if one_page else 12)
    d.add_paragraph(today)
    d.add_paragraph(f"{meta.get('editor') or 'The Editor-in-Chief'}\n{journal}")
    d.add_paragraph(f"Dear {meta.get('editor') or 'Editor'},")
    d.add_paragraph(f"We are pleased to submit our {meta.get('article_type') or 'original research article'} entitled "
                    f"\"{meta.get('title')}\" for consideration for publication in {journal}.")
    for para in summary.split("\n\n"):
        d.add_paragraph(para)
    d.add_paragraph("This manuscript has not been published and is not under consideration elsewhere. All authors "
                    "have read and approved the manuscript and agree with its submission. "
                    + (meta.get("coi") or "The authors declare no competing interests."))
    if meta.get("reviewers"):
        d.add_paragraph("Suggested reviewers: " + meta["reviewers"])
    d.add_paragraph("Thank you for considering our work. We look forward to hearing from you.")
    d.add_paragraph(f"Sincerely,\n\n{meta.get('corresponding') or '[Corresponding author]'}"
                    f"\n{meta.get('affiliation') or '[Affiliation]'}\n{meta.get('email') or '[Email]'}")
    d.save(str(path))


def write_declarations(path, meta, ai=False):
    from docx import Document
    d = Document()
    d.add_heading("Declarations", 1)
    items = [("Funding", meta.get("funding") or "[Funder name and grant number, or: This research received no "
                                                "specific grant from any funding agency.]"),
             ("Competing interests", meta.get("coi") or "The authors declare no competing interests."),
             ("Ethics approval and consent", meta.get("ethics") or "[Committee name, approval number and date; "
                                                                   "consent statement - or 'Not applicable'.]"),
             ("Data availability", meta.get("data") or "[Where the data can be accessed, or 'available from the "
                                                       "corresponding author on reasonable request'.]"),
             ("Author contributions (CRediT)", meta.get("credit") or "[Name: Conceptualization, Methodology, "
                                                                     "Investigation, Formal analysis, Writing - original "
                                                                     "draft, Writing - review & editing, Supervision.]")]
    if ai:
        items.append(("Declaration of generative AI and AI-assisted technologies in the writing process",
                      meta.get("ai_use") or "During the preparation of this work the author(s) used [tool name] in "
                      "order to [reason]. After using this tool/service, the author(s) reviewed and edited the content "
                      "as needed and take(s) full responsibility for the content of the publication."))
    for h, t in items:
        d.add_heading(h, 2)
        d.add_paragraph(t)
    d.save(str(path))
