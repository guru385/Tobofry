"""Tracked changes in a Word file, as Word shows them: list them, show the document with them, and accept or reject
each one. Works with changes made by Tobofry (one reviewer per type of change) and by people in Word.

A change = one insertion, one deletion, or a deletion directly followed by an insertion from the same reviewer
(a replacement). A paragraph inserted or removed as a whole is one change.
"""
from __future__ import annotations

import html
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from .tracker import TYPES

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
NAME_TO_TYPE = {v[0]: k for k, v in TYPES.items()}


def type_of(author: str) -> str:
    """'Tobofry - Spelling' -> 'spelling'; anyone else -> 'manual'."""
    if author and author.startswith("Tobofry - "):
        return NAME_TO_TYPE.get(author[len("Tobofry - "):], "content")
    if author and author.startswith("Tobofry"):
        return "content"
    return "manual"


@dataclass
class Change:
    id: int
    para: int                    # index among body paragraphs (document order, tables excluded)
    kind: str                    # ins | del | replace | ins_para | del_para
    author: str
    type: str
    before: str = ""
    after: str = ""
    context: str = ""
    els: list = field(default_factory=list, repr=False)   # the w:ins / w:del elements (live document only)
    near: str = ""               # text just before the change (to describe spaces and punctuation)


def _text(el, deleted=False):
    out = []
    for t in el.iter(W + "t", W + "delText", W + "tab", W + "br"):
        if t.tag in (W + "t", W + "delText"):
            out.append(t.text or "")
        elif t.tag == W + "tab":
            out.append("\t")
        else:
            out.append("\n")
    return "".join(out)


def _para_mark(p, tag):
    ppr = p.find(W + "pPr")
    if ppr is None:
        return None
    rpr = ppr.find(W + "rPr")
    return rpr.find(W + tag) if rpr is not None else None


def _before(kids, k):
    """Up to 40 characters of the text just before a change (what the reader sees there), for its description."""
    t = "".join(_text(x) for x in kids[max(0, k - 6):k] if x.tag != W + "del")
    return t[-40:]


def collect(doc) -> list[Change]:
    """Changes of a python-docx Document, in document order (element references kept for applying)."""
    out = []
    for pi, p in enumerate(doc.paragraphs):
        el = p._p
        kids = [k for k in el if k.tag in (W + "ins", W + "del", W + "r", W + "hyperlink")]
        ins_mark, del_mark = _para_mark(el, "ins"), _para_mark(el, "del")
        content = [k for k in kids if _text(k).strip()]
        if ins_mark is not None and content and all(k.tag == W + "ins" for k in content):
            a = ins_mark.get(W + "author", "")
            out.append(Change(len(out), pi, "ins_para", a, type_of(a), "", "".join(_text(k) for k in kids),
                              "", [k for k in kids if k.tag == W + "ins"] + [ins_mark]))
            continue
        if del_mark is not None and content and all(k.tag == W + "del" for k in content):
            a = del_mark.get(W + "author", "")
            out.append(Change(len(out), pi, "del_para", a, type_of(a), "".join(_text(k) for k in kids), "",
                              "", [k for k in kids if k.tag == W + "del"] + [del_mark]))
            continue
        k = 0
        while k < len(kids):
            node = kids[k]
            if node.tag not in (W + "ins", W + "del"):
                k += 1
                continue
            a = node.get(W + "author", "")
            if node.tag == W + "del" and k + 1 < len(kids) and kids[k + 1].tag == W + "ins" and \
                    kids[k + 1].get(W + "author", "") == a:
                nxt = kids[k + 1]
                out.append(Change(len(out), pi, "replace", a, type_of(a), _text(node), _text(nxt), "", [node, nxt]))
                out[-1].near = _before(kids, k)
                k += 2
                continue
            kind = "ins" if node.tag == W + "ins" else "del"
            out.append(Change(len(out), pi, kind, a, type_of(a), _text(node) if kind == "del" else "",
                              _text(node) if kind == "ins" else "", "", [node]))
            out[-1].near = _before(kids, k)
            k += 1
    texts = None
    for c in out:
        if texts is None:
            texts = [_visible(p._p) for p in doc.paragraphs]
        t = texts[c.para]
        c.context = (t[:160] + "…") if len(t) > 160 else t
    return out


def _visible(p_el):
    return "".join(_text(k) for k in p_el if k.tag in (W + "r", W + "ins", W + "hyperlink"))


def list_changes(path) -> list[Change]:
    from docx import Document
    return collect(Document(str(path)))


def _unwrap(el):
    parent = el.getparent()
    i = parent.index(el)
    for ch in list(el):
        parent.insert(i, ch)
        i += 1
    parent.remove(el)


def _accept(c: Change):
    for el in c.els:
        if el.tag == W + "ins" and el.getparent() is not None and el.getparent().tag != W + "rPr":
            _unwrap(el)
        elif el.tag == W + "del" and el.getparent() is not None and el.getparent().tag != W + "rPr":
            el.getparent().remove(el)
        elif el.getparent() is not None and el.getparent().tag == W + "rPr":   # paragraph mark
            mark_parent = el.getparent()
            mark_parent.remove(el)
            if el.tag == W + "del":
                p = mark_parent.getparent().getparent()
                if p is not None and p.getparent() is not None and not _visible(p).strip():
                    p.getparent().remove(p)          # a paragraph removed as a whole disappears


def _edit(c: Change, text: str):
    """Accept a change with your own wording in place of the inserted text."""
    ins = [el for el in c.els if el.tag == W + "ins" and el.getparent() is not None and el.getparent().tag != W + "rPr"]
    if not ins:
        return False
    first = ins[0]
    runs = [r for r in first.iter(W + "r")]
    keep = runs[0] if runs else None
    for r in runs[1:]:
        r.getparent().remove(r)
    for el in ins[1:]:
        el.getparent().remove(el)
    if keep is not None:
        for t in list(keep):
            if t.tag in (W + "t", W + "tab", W + "br", W + "delText"):
                keep.remove(t)
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        t = OxmlElement("w:t")
        t.set(qn("xml:space"), "preserve")
        t.text = text
        keep.append(t)
    _accept(c)
    return True


def _reject(c: Change):
    for el in c.els:
        if el.getparent() is None:
            continue
        if el.getparent().tag == W + "rPr":          # paragraph mark
            mark_parent = el.getparent()
            mark_parent.remove(el)
            if el.tag == W + "ins":
                p = mark_parent.getparent().getparent()
                if p is not None and p.getparent() is not None and not _visible(p).strip():
                    p.getparent().remove(p)          # an added paragraph is taken out
            continue
        if el.tag == W + "ins":
            el.getparent().remove(el)
        elif el.tag == W + "del":
            for t in el.iter(W + "delText"):
                t.tag = W + "t"
            _unwrap(el)


def apply(src, out, decisions: dict, rest: str | None = None) -> dict:
    """decisions: change id -> 'accept' | 'reject'. rest: what to do with undecided changes (None = keep tracked).
    Returns counts."""
    from docx import Document
    doc = Document(str(src))
    ch = collect(doc)
    n = {"accepted": 0, "rejected": 0, "kept": 0}
    for c in reversed(ch):                       # from the end, so element positions stay valid
        d = decisions.get(c.id, rest)
        if isinstance(d, tuple) and d and d[0] == "edit":
            if _edit(c, d[1]):
                n["accepted"] += 1
            continue
        if d == "accept":
            _accept(c)
            n["accepted"] += 1
        elif d == "reject":
            _reject(c)
            n["rejected"] += 1
        else:
            n["kept"] += 1
    doc.save(str(out))
    return n


def comments(path) -> list[dict]:
    """Comments in the file: author, date, text and the paragraph they are attached to."""
    from lxml import etree
    out = []
    try:
        with zipfile.ZipFile(str(path)) as z:
            if "word/comments.xml" not in z.namelist():
                return []
            root = etree.fromstring(z.read("word/comments.xml"))
            docx_root = etree.fromstring(z.read("word/document.xml"))
    except Exception:  # noqa: BLE001
        return []
    where = {}
    for pi, p in enumerate(docx_root.iter(W + "p")):
        for s in p.iter(W + "commentRangeStart", W + "commentReference"):
            where.setdefault(s.get(W + "id"), pi)
    for c in root.iter(W + "comment"):
        cid = c.get(W + "id")
        out.append({"id": cid, "author": c.get(W + "author", ""), "date": (c.get(W + "date") or "")[:10],
                    "text": " ".join(_text(p) for p in c.iter(W + "p")).strip(), "para": where.get(cid)})
    return out


def add_comment(src, out, para_index: int, text: str, author="Dr. Gurumurthy"):
    from docx import Document
    doc = Document(str(src))
    paras = doc.paragraphs
    p = paras[max(0, min(para_index, len(paras) - 1))]
    try:
        doc.add_comment(p.runs if p.runs else [p.add_run(" ")], text=text, author=author)
    except Exception:  # noqa: BLE001 - older python-docx: use the built-in helper
        from ..core.outputs import _comment
        _comment(doc, p, text)
    doc.save(str(out))


# ----------------------------------------------------------------------------- showing the document
HEAD_STYLE = re.compile(r"^(Title|Heading\s*\d|Subtitle)", re.I)
HEAD_TEXT = re.compile(r"^\s*(abstract|keywords?|introduction|background|methods?|materials and methods|results?|"
                       r"discussion|conclusions?|references|acknowledg\w*|funding|limitations|supplementary)\b", re.I)


def render(path, mode="colour", decisions: dict | None = None, current: int | None = None):
    """HTML pages of the document and its outline.
    mode: colour (changes coloured by type) | tracked (Word-style markup) | final (all changes accepted)
          | original (all rejected). decisions apply on top (accepted/rejected changes shown as such)."""
    from docx import Document
    doc = Document(str(path))
    ch = collect(doc)
    decisions = decisions or {}
    by_el = {}
    for c in ch:
        for el in c.els:
            by_el[id(el)] = c
    parts, outline = [], []
    for pi, p in enumerate(doc.paragraphs):
        el = p._p
        try:
            style = p.style.name if p.style is not None else ""
        except Exception:  # noqa: BLE001
            style = ""
        segs = []
        para_change = None
        for m in ("ins", "del"):
            mk = _para_mark(el, m)
            if mk is not None and id(mk) in by_el:
                para_change = by_el[id(mk)]
        for k in el:
            if k.tag == W + "r" or k.tag == W + "hyperlink":
                segs.append(_runs_html(k))
            elif k.tag in (W + "ins", W + "del"):
                c = by_el.get(id(k))
                shown = _show(k.tag, c, mode, decisions)
                if shown is None:
                    continue
                d = decisions.get(c.id) if c is not None else None
                if isinstance(d, tuple) and k.tag == W + "ins":
                    if c.els and k is not [e for e in c.els if e.tag == W + "ins"][0]:
                        continue
                    segs.append(f"<span style='background:#cfd8dc'>{html.escape(d[1])}</span>")
                    continue
                inner = _runs_html(k, deleted=(k.tag == W + "del" and shown != "plain"))
                if shown == "plain":
                    segs.append(inner)
                else:
                    segs.append(_mark(k.tag, c, inner, mode, current))
        body = "".join(segs)
        if para_change is not None:
            shown = _show(W + ("ins" if para_change.kind == "ins_para" else "del"), para_change, mode, decisions)
            if shown is None:
                continue
        text = p.text.strip()
        if el.findall(".//" + W + "drawing"):
            body += "<div style='margin:6px 0;padding:18px;border:1px dashed #9aa6b8;color:#56627a;" \
                    "font-family:Segoe UI,sans-serif;font-size:10pt;text-align:center'>[Figure]</div>"
        is_head = bool(HEAD_STYLE.match(style)) or (len(text) < 70 and HEAD_TEXT.match(text) and not text.endswith(".")
                                                     and len(text.split()) <= 4 and ":" not in text)
        if is_head and text:
            outline.append((pi, text, 1 if style.lower().startswith(("title", "heading 1")) or HEAD_TEXT.match(text) else 2))
            size = "17pt" if style.lower().startswith("title") else "13.5pt"
            parts.append(f"<a name='p{pi}'></a><p style='font-family:Segoe UI,sans-serif;font-weight:600;"
                         f"font-size:{size};color:#1d3f6e;margin:18px 0 8px'>{body or html.escape(text)}</p>")
        else:
            parts.append(f"<a name='p{pi}'></a><p style='margin:0 0 10px;line-height:160%'>{body or '&nbsp;'}</p>")
    page = ("<table width='100%' cellspacing='0' cellpadding='0' style='background:#e9edf2'><tr><td align='center' "
            "style='padding:24px 0'><table width='700' cellspacing='0' cellpadding='56' style='background:#ffffff'>"
            "<tr><td style=\"font-family:'Cambria','Georgia',serif;font-size:12pt;color:#111827\">"
            + "".join(parts) + "</td></tr></table></td></tr></table>")
    return page, outline, ch


def _show(tag, c, mode, decisions):
    """None = hide, 'plain' = normal text, 'mark' = show as a change."""
    d = decisions.get(c.id) if c is not None else None
    if isinstance(d, tuple):
        d = "accept"
    is_ins = tag == W + "ins"
    if d == "accept" or mode == "final":
        return "plain" if is_ins else None
    if d == "reject" or mode == "original":
        return None if is_ins else "plain"
    return "mark"


def _runs_html(el, deleted=False):
    out = []
    for r in el.iter(W + "r"):
        t = html.escape(_text(r)).replace("\t", "&emsp;").replace("\n", "<br>")
        if not t:
            continue
        rpr = r.find(W + "rPr")
        if rpr is not None:
            if rpr.find(W + "i") is not None:
                t = f"<i>{t}</i>"
            if rpr.find(W + "b") is not None:
                t = f"<b>{t}</b>"
            va = rpr.find(W + "vertAlign")
            if va is not None and va.get(W + "val") in ("superscript", "subscript"):
                t = f"<{'sup' if va.get(W + 'val') == 'superscript' else 'sub'}>{t}</{'sup' if va.get(W + 'val') == 'superscript' else 'sub'}>"
        out.append(t)
    return "".join(out)


def _mark(tag, c, inner, mode, current):
    name, col, bg = TYPES.get(c.type if c else "manual", TYPES["manual"])
    outline = "border:2px solid #f9a825;" if (c is not None and c.id == current) else ""
    anchor = f"<a name='c{c.id}'></a>" if c is not None else ""
    # a change is a link (chg:<id>): clicking it in Tobofry offers Accept, Reject or Edit
    a0 = f"<a href='chg:{c.id}' style='color:#{col};text-decoration:none'>" if c is not None else ""
    a1 = "</a>" if c is not None else ""
    if mode == "tracked":
        if tag == W + "ins":
            return f"{anchor}{a0}<span style='color:#{col};text-decoration:underline;{outline}'>{inner}</span>{a1}"
        return f"{anchor}{a0}<span style='color:#{col};text-decoration:line-through;{outline}'>{inner}</span>{a1}"
    if tag == W + "ins":
        return f"{anchor}{a0}<span style='background:#{bg};color:#{col};{outline}'>{inner}</span>{a1}"
    return (f"{anchor}{a0}<span style='background:#{bg};color:#{col};text-decoration:line-through;{outline}'>{inner}"
            f"</span>{a1}")


def edit_paragraph(src, out, para_index: int, new_text: str, decisions: dict | None = None,
                   label: str = "manual"):
    """Your own edit of one paragraph, saved as a tracked change (other paragraphs and their changes untouched)."""
    import tempfile
    from docx import Document
    from .tracker import ChangeTracker
    tmp = Path(tempfile.mkdtemp()) / "base.docx"
    apply(src, tmp, decisions or {})
    doc = Document(str(tmp))
    ch = collect(doc)
    para_changes = {c.id: "accept" for c in ch if c.para == para_index}
    if para_changes:
        apply(tmp, tmp, para_changes)
        doc = Document(str(tmp))
    texts = [p.text for p in doc.paragraphs]
    tr = ChangeTracker(texts)
    if para_index >= len(tr.slots):
        raise ValueError("No such paragraph.")
    tr.set_text(tr.slots[para_index], new_text, label, "Your edit", "Edited in Tobofry")
    tr.write_docx(tmp, out, "tracked")
    return out
