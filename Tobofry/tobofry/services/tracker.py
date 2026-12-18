"""Change tracking across every revision step.

Each paragraph is a sequence of tokens. Every token remembers whether it is original text, inserted by a step, or
deleted by a step, and which TYPE of change made it. Steps hand over the full new text of a paragraph (or insert /
delete whole paragraphs); the tracker works out the word-level difference itself. At the end the same record gives:

* the clean final text,
* a colour-coded copy (each change type its own colour, legend on the first page),
* a tracked-changes copy where each change type is a separate reviewer (Word colours reviewers differently),
* a change log with step, type, location, before and after.

Formatting of unchanged words (italics, bold, superscript...) is kept by mapping every original character back
to the Word run it came from.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

TOKEN_RX = re.compile(r"\w+|[^\w\s]|\s+")

# type: (label shown to the user, font colour, background colour)
TYPES = {
    "content": ("Content / scientific revision", "1B5E20", "C8E6C9"),
    "citation": ("New citation or new reference", "4A148C", "E1BEE7"),
    "grammar": ("Grammar and punctuation", "0D47A1", "BBDEFB"),
    "spelling": ("Spelling", "B71C1C", "FFCDD2"),
    "style": ("Style, clarity and conciseness", "E65100", "FFE0B2"),
    "reference": ("Reference list and citation format", "4E342E", "D7CCC8"),
    "format": ("Journal formatting", "006064", "B2EBF2"),
    "manual": ("Your own edits", "37474F", "CFD8DC"),
}

LANG_TYPE = {"Spelling": "spelling", "Grammar": "grammar", "Punctuation": "grammar"}


def lang_type(category: str) -> str:
    return LANG_TYPE.get(category, "style")


def tokens(s: str) -> list[str]:
    return TOKEN_RX.findall(s or "")


@dataclass
class Item:
    text: str
    kind: str = "keep"        # keep | ins | del
    label: str | None = None  # change type for ins/del
    orig: int | None = None   # character offset in the original paragraph (keep/del items from the original)


@dataclass
class Slot:
    orig_idx: int | None                 # paragraph index in the original Word file; None = inserted paragraph
    items: list = field(default_factory=list)
    anchor: int | None = None            # for inserted paragraphs: original paragraph it follows
    deleted: bool = False
    del_label: str | None = None
    ins_label: str | None = None         # for inserted paragraphs
    like: int | None = None              # original paragraph whose formatting an inserted paragraph copies

    @property
    def text(self) -> str:
        return "".join(i.text for i in self.items if i.kind != "del")

    @property
    def changed(self) -> bool:
        return self.orig_idx is None or self.deleted or any(i.kind != "keep" for i in self.items)


class ChangeTracker:
    def __init__(self, paragraphs: list[str], on_change=None):
        self.slots: list[Slot] = []
        for i, t in enumerate(paragraphs):
            items, off = [], 0
            for tok in tokens(t):
                items.append(Item(tok, "keep", None, off))
                off += len(tok)
            self.slots.append(Slot(i, items))
        self.original = list(paragraphs)
        self.on_change = on_change or (lambda ev: None)
        self.log: list[dict] = []        # every change: step, type, paragraph, before, after, reason

    # ------------------------------------------------------------------ views
    def texts(self) -> list[str]:
        """Current text of every live paragraph, in document order."""
        return [s.text for s in self.slots if not s.deleted]

    def live(self) -> list[Slot]:
        return [s for s in self.slots if not s.deleted]

    def number(self, slot: Slot) -> int:
        """1-based position of a slot among live paragraphs (what the user sees)."""
        n = 0
        for s in self.slots:
            if not s.deleted:
                n += 1
            if s is slot:
                return n
        return n

    # ------------------------------------------------------------------ edits
    def set_text(self, slot: Slot, new: str, label: str, step: str = "", reason: str = "") -> bool:
        old = slot.text
        if new == old or slot.deleted:
            return False
        vis = [k for k, it in enumerate(slot.items) if it.kind != "del"]
        a = [slot.items[k].text for k in vis]
        b = tokens(new)
        # deleted items sitting before each visible item (kept in place)
        before = {}
        last = -1
        for k in vis:
            before[k] = slot.items[last + 1:k]
            last = k
        trailing = slot.items[last + 1:]
        out = []
        ins_label = slot.ins_label if slot.orig_idx is None else None
        sm = SequenceMatcher(None, a, b, autojunk=False)
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op == "equal":
                for k in vis[i1:i2]:
                    out += before[k]
                    out.append(slot.items[k])
                continue
            for k in vis[i1:i2]:                     # delete / replace: remove old tokens
                out += before[k]
                it = slot.items[k]
                if it.kind == "keep":
                    out.append(Item(it.text, "del", label, it.orig))
                # an earlier step's insertion that is changed again simply disappears
            for tok in b[j1:j2]:                     # insert / replace: add new tokens
                out.append(Item(tok, "ins", ins_label or label, None))
        out += trailing
        slot.items = _group(out)
        self._record(slot, step, label, old, slot.text, reason)
        return True

    def insert_after(self, anchor: Slot | None, text: str, label: str, step: str = "", reason: str = "",
                     like: Slot | None = None) -> Slot:
        s = Slot(None, [Item(t, "ins", label) for t in tokens(text)], like=(like.orig_idx if like is not None else None),
                 anchor=(anchor.orig_idx if anchor is not None and anchor.orig_idx is not None
                         else (anchor.anchor if anchor is not None else None)), ins_label=label)
        pos = (self.slots.index(anchor) + 1) if anchor is not None else len(self.slots)
        self.slots.insert(pos, s)
        self._record(s, step, label, "", text, reason or "New paragraph")
        return s

    def delete(self, slot: Slot, label: str, step: str = "", reason: str = ""):
        if slot.deleted:
            return
        old = slot.text
        if slot.orig_idx is None:                  # inserted earlier and now removed: drop it completely
            self.slots.remove(slot)
        else:
            slot.items = [Item(i.text, "del", i.label if i.kind == "del" else label, i.orig)
                          for i in slot.items if i.kind != "ins"]
            slot.deleted, slot.del_label = True, label
        self._record(slot, step, label, old, "", reason or "Paragraph removed")

    def relabel(self, slot: Slot, pattern: re.Pattern, from_label: str, to_label: str):
        """Give inserted tokens that form a match of `pattern` (e.g. a new citation) another type."""
        text, pos, spans = "", [], []
        for k, it in enumerate(slot.items):
            if it.kind == "del":
                continue
            pos.append((len(text), k))
            text += it.text
        for m in pattern.finditer(text):
            spans.append((m.start(), m.end()))
        for st, en in spans:
            for off, k in pos:
                it = slot.items[k]
                if st <= off < en and it.kind == "ins" and it.label == from_label:
                    it.label = to_label

    def _record(self, slot, step, label, before, after, reason):
        ev = {"step": step, "type": label, "type_name": TYPES.get(label, (label,))[0], "paragraph": self.number(slot),
              "before": before, "after": after, "reason": reason}
        self.log.append(ev)
        try:
            self.on_change(ev)
        except Exception:  # noqa: BLE001 - a display problem must never stop the work
            pass

    # ------------------------------------------------------------------ summary
    def counts(self) -> dict:
        c = {}
        for s in self.slots:
            seen = set()
            for it in s.items:
                if it.kind != "keep" and it.label and (it.label, it.kind) not in seen:
                    seen.add((it.label, it.kind))
                    c[it.label] = c.get(it.label, 0) + 1
        return c

    # ------------------------------------------------------------------ Word output
    def write_docx(self, source_docx, out_path, mode="clean", show_deleted=True, title_note=""):
        """mode: clean | colour | tracked."""
        from docx import Document
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn

        from ..core.outputs import _Ids, _date, _mark, _mark_paragraph, _new_para_after

        doc = Document(str(source_docx))
        paras = list(doc.paragraphs)
        ids, date = _Ids(), _date()
        anchors = {}
        for s in self.slots:
            if s.orig_idx is not None and s.orig_idx < len(paras):
                p_el = paras[s.orig_idx]._p
                anchors[id(s)] = p_el
                if not s.changed:
                    continue
                if s.deleted and mode == "clean":
                    p_el.getparent().remove(p_el)
                    continue
                if s.deleted and mode == "colour" and not show_deleted:
                    p_el.getparent().remove(p_el)
                    continue
                rmap, keep_els = _run_map(p_el, self.original[s.orig_idx])
                _clear(p_el)
                _emit(p_el, s.items, rmap, mode, ids, date, show_deleted, OxmlElement, qn, _mark)
                _merge_runs(p_el)
                for el in keep_els:
                    p_el.append(el)
                if s.deleted and mode == "tracked":
                    _mark_paragraph(p_el, "w:del", ids, _author(s.del_label), date)
            else:
                # inserted paragraph: after the previous slot's element
                k = self.slots.index(s)
                prev_el = None
                for j in range(k - 1, -1, -1):
                    prev_el = anchors.get(id(self.slots[j]))
                    if prev_el is not None and prev_el.getparent() is not None:
                        break
                if prev_el is None:
                    prev_el = paras[-1]._p
                template = paras[s.like]._p if s.like is not None and s.like < len(paras) else prev_el
                p_el = _new_para_after(prev_el, template)
                anchors[id(s)] = p_el
                rmap = {"default": _template_rpr(template)}
                _emit(p_el, s.items, rmap, mode, ids, date, show_deleted, OxmlElement, qn, _mark)
                _merge_runs(p_el)
                if mode == "tracked":
                    _mark_paragraph(p_el, "w:ins", ids, _author(s.ins_label), date)
        if mode == "colour":
            _legend(doc, self.counts(), title_note)
        doc.save(str(out_path))
        return out_path


def _group(items):
    """Within each run of changed tokens, put deletions before insertions (one replacement per edit)."""
    out, buf = [], []

    def flush():
        if buf:
            out.extend([x for x in buf if x.kind == "del"] + [x for x in buf if x.kind == "ins"])
            buf.clear()
    for it in items:
        if it.kind == "keep":
            flush()
            out.append(it)
        else:
            buf.append(it)
    flush()
    return out


def _merge(items):
    out = []
    for it in items:
        if out and out[-1].kind == it.kind == "ins" and out[-1].label == it.label and not it.text.isspace() \
                and False:
            out[-1].text += it.text
        else:
            out.append(it)
    return out


def _author(label):
    return "Tobofry - " + TYPES.get(label or "content", (label or "change",))[0]


def _template_rpr(p_el):
    from ..core.outputs import _first_rpr
    return _first_rpr(p_el)


def _run_map(p_el, original_text):
    """Map character offsets of the original paragraph to the run properties they were written with.
    Also returns elements to keep at the end (pictures, fields we must not lose)."""
    from docx.oxml.ns import qn
    from ..core.outputs import _first_rpr
    rmap = {"default": _first_rpr(p_el), "spans": []}
    keep = []
    pos = 0
    for r in p_el.iter(qn("w:r")):
        anc = r.getparent()
        inside_del = False
        while anc is not None and anc is not p_el:
            if anc.tag in (qn("w:del"), qn("w:moveFrom")):
                inside_del = True
                break
            anc = anc.getparent()
        if inside_del:
            continue
        if r.findall(".//" + qn("w:drawing")) or r.findall(".//" + qn("w:pict")) or r.findall(qn("w:object")):
            keep.append(copy.deepcopy(r))
        txt = ""
        for ch in r:
            if ch.tag == qn("w:t"):
                txt += ch.text or ""
            elif ch.tag == qn("w:tab"):
                txt += "\t"
            elif ch.tag in (qn("w:br"), qn("w:cr")):
                txt += "\n"
            elif ch.tag == qn("w:noBreakHyphen"):
                txt += "-"
        if not txt:
            continue
        rpr = r.find(qn("w:rPr"))
        if rpr is not None:
            rpr = copy.deepcopy(rpr)
            for bad in (qn("w:ins"), qn("w:del"), qn("w:rPrChange")):
                for x in rpr.findall(bad):
                    rpr.remove(x)
        rmap["spans"].append((pos, pos + len(txt), rpr))
        pos += len(txt)
    if pos != len(original_text):
        rmap["spans"] = []          # could not align (fields, symbols): fall back to the first run's look
    return rmap, keep


def _rpr_at(rmap, off):
    if off is not None:
        for a, b, rpr in rmap.get("spans", []):
            if a <= off < b:
                return rpr
    return rmap.get("default")


def _clear(p_el):
    from ..core.outputs import _clear_runs
    _clear_runs(p_el)


def _emit(p_el, items, rmap, mode, ids, date, show_deleted, OxmlElement, qn, _mark):
    last_rpr = rmap.get("default")
    open_wrap, open_key = None, None
    for it in items:
        if it.kind == "keep" or it.orig is not None:
            rpr = _rpr_at(rmap, it.orig)
            last_rpr = rpr
        else:
            rpr = last_rpr
        if it.kind == "keep":
            if open_wrap is not None and it.text.isspace() and mode == "tracked":
                pass                                  # a space between two changed words stays inside the change
            open_wrap, open_key = None, None
            p_el.append(_mk_run(it.text, rpr, OxmlElement, qn))
            continue
        if mode == "clean":
            if it.kind == "ins":
                p_el.append(_mk_run(it.text, rpr, OxmlElement, qn))
            continue
        if mode == "colour":
            if it.kind == "del" and not show_deleted:
                continue
            col, bg = TYPES.get(it.label or "content", ("", "000000", "FFFFFF"))[1:]
            r = _mk_run(it.text, _coloured(rpr, col, bg, strike=it.kind == "del", OxmlElement=OxmlElement, qn=qn),
                        OxmlElement, qn)
            p_el.append(r)
            continue
        # tracked: neighbouring tokens of the same change go into one w:ins / w:del
        key = (it.kind, it.label)
        if open_wrap is None or open_key != key or open_wrap.getparent() is not p_el or p_el[-1] is not open_wrap:
            open_wrap = _mark("w:ins" if it.kind == "ins" else "w:del", ids, _author(it.label), date)
            open_key = key
            p_el.append(open_wrap)
        open_wrap.append(_mk_run(it.text, rpr, OxmlElement, qn, deleted=it.kind == "del"))


def _merge_runs(p_el):
    """Join neighbouring runs with identical formatting (keeps the Word file tidy)."""
    from docx.oxml.ns import qn
    from lxml import etree
    prev, prev_key = None, None
    for el in list(p_el):
        if el.tag != qn("w:r"):
            prev = None
            continue
        kids = list(el)
        rpr = el.find(qn("w:rPr"))
        if any(k.tag not in (qn("w:rPr"), qn("w:t")) for k in kids):
            prev = None
            continue
        key = etree.tostring(rpr) if rpr is not None else b""
        if prev is not None and key == prev_key:
            pt = prev.find(qn("w:t"))
            for t in el.findall(qn("w:t")):
                pt.text = (pt.text or "") + (t.text or "")
            p_el.remove(el)
            continue
        prev, prev_key = el, key


def _mk_run(text, rpr, OxmlElement, qn, deleted=False):
    r = OxmlElement("w:r")
    if rpr is not None:
        r.append(copy.deepcopy(rpr))
    parts = re.split(r"(\t|\n)", text)
    for part in parts:
        if part == "\t":
            r.append(OxmlElement("w:tab"))
        elif part == "\n":
            r.append(OxmlElement("w:br"))
        elif part:
            t = OxmlElement("w:delText" if deleted else "w:t")
            t.set(qn("xml:space"), "preserve")
            t.text = part
            r.append(t)
    return r


def _coloured(rpr, colour, fill, strike, OxmlElement, qn):
    rpr = copy.deepcopy(rpr) if rpr is not None else OxmlElement("w:rPr")
    for tag in ("w:color", "w:shd", "w:strike", "w:highlight"):
        for x in rpr.findall(qn(tag)):
            rpr.remove(x)
    c = OxmlElement("w:color")
    c.set(qn("w:val"), colour)
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    if strike:
        _rpr_insert(rpr, OxmlElement("w:strike"), qn)
    _rpr_insert(rpr, c, qn)
    _rpr_insert(rpr, shd, qn)
    return rpr


RPR_ORDER = ["rStyle", "rFonts", "b", "bCs", "i", "iCs", "caps", "smallCaps", "strike", "dstrike", "outline", "shadow",
             "emboss", "imprint", "noProof", "snapToGrid", "vanish", "webHidden", "color", "spacing", "w", "kern",
             "position", "sz", "szCs", "highlight", "u", "effect", "bdr", "shd", "fitText", "vertAlign", "rtl", "cs",
             "em", "lang", "eastAsianLayout", "specVanish", "oMath"]


def _rpr_insert(rpr, el, qn):
    """Insert a run property where the Word schema expects it (Word rejects files with properties out of order)."""
    name = el.tag.split("}")[1]
    rank = RPR_ORDER.index(name)
    for k, child in enumerate(list(rpr)):
        cname = child.tag.split("}")[1]
        if cname in RPR_ORDER and RPR_ORDER.index(cname) > rank:
            child.addprevious(el)
            return
    rpr.append(el)


def _legend(doc, counts, note):
    """A small legend table at the very top of the colour-coded copy."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt
    body = doc.element.body
    first = body[0] if len(body) else None
    rows = [(k, v) for k, v in TYPES.items() if counts.get(k)] or list(TYPES.items())[:6]
    tbl = doc.add_table(rows=len(rows) + 1, cols=2)
    tbl.style = doc.styles["Table Grid"] if "Table Grid" in [s.name for s in doc.styles] else tbl.style
    hdr = tbl.rows[0].cells
    hdr[0].text = "Colour key - type of change"
    hdr[1].text = "Places changed"
    for r, (k, (name, col, bg)) in enumerate(rows, 1):
        c0, c1 = tbl.rows[r].cells
        c0.text = ""
        run = c0.paragraphs[0].add_run(name)
        rpr = run._r.get_or_add_rPr()
        cc = OxmlElement("w:color")
        cc.set(qn("w:val"), col)
        rpr.append(cc)
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), bg)
        rpr.append(shd)
        c1.text = str(counts.get(k, 0))
    for row in tbl.rows:
        for c in row.cells:
            for p in c.paragraphs:
                for rr in p.runs:
                    rr.font.size = Pt(9)
    title = doc.add_paragraph()
    t = title.add_run("Final version - all changes colour-coded by type" + (f" ({note})" if note else "")
                      + ". Struck-through text was removed. This page is not part of the manuscript.")
    t.bold = True
    t.font.size = Pt(10)
    brk = doc.add_paragraph()
    br = OxmlElement("w:br")
    br.set(qn("w:type"), "page")
    r = OxmlElement("w:r")
    r.append(br)
    brk._p.append(r)
    # move the three new elements to the top, in this order: title, table, page break
    for el in (title._p, tbl._tbl, brk._p):
        body.remove(el)
        if first is not None:
            first.addprevious(el)
        else:
            body.append(el)
