"""Read .docx / .pdf / .txt / .md manuscripts into numbered paragraphs with sections."""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

SECTION_PATTERNS = [
    ("abstract", r"abstract|summary"),
    ("keywords", r"key\s*words?"),
    ("introduction", r"introduction|background"),
    ("methods", r"(materials?\s+and\s+)?methods?|methodology|experimental(\s+section|\s+procedures)?|study\s+design"),
    ("results", r"results(\s+and\s+discussion)?|findings"),
    ("discussion", r"discussion"),
    ("conclusion", r"conclusions?|concluding\s+remarks|future\s+(directions|perspectives)"),
    ("references", r"references|bibliography|literature\s+cited|works\s+cited"),
    ("back_matter", r"acknowledge?ments?|funding|conflicts?\s+of\s+interest|competing\s+interests?|"
                    r"author\s+contributions?|data\s+availability|supplementary\s+material|abbreviations"),
]
CAPTION_RE = re.compile(r"^\s*(fig(?:ure)?\.?|table|supplementary\s+(?:fig(?:ure)?|table))\s*(S?\d+)", re.I)


@dataclass
class Para:
    idx: int            # index in document.paragraphs (docx) or sequential (other)
    text: str
    style: str = ""
    section: str = "front_matter"
    is_heading: bool = False
    page: int | None = None
    has_drawing: bool = False
    has_field: bool = False   # reference-manager / Word fields

    @property
    def editable(self) -> bool:
        return bool(self.text.strip()) and not self.is_heading and not self.has_drawing


@dataclass
class Manuscript:
    path: Path
    kind: str                       # docx | pdf | txt
    paras: list[Para] = field(default_factory=list)
    tables: list[tuple[str, str]] = field(default_factory=list)   # (label, text)
    captions: list[tuple[int, str, str]] = field(default_factory=list)  # (para idx, label, text)

    def by_section(self, name):
        return [p for p in self.paras if p.section == name]

    def body_paras(self):
        return [p for p in self.paras if p.section not in ("references",) and p.editable]

    def text_of(self, sections) -> str:
        return "\n".join(p.text for p in self.paras if p.section in sections and p.text.strip())

    def full_text(self) -> str:
        return "\n".join(p.text for p in self.paras if p.text.strip())


def classify_heading(text: str) -> str | None:
    t = re.sub(r"^\s*(\d+(\.\d+)*\.?|[IVX]+\.)\s*", "", text.strip()).strip(" :.").lower()
    if not t or len(t) > 60:
        return None
    for name, pat in SECTION_PATTERNS:
        if re.fullmatch(pat, t):
            return name
    return None


def _looks_like_heading(text: str, style: str) -> bool:
    s = style.lower()
    if s.startswith("heading") or s == "title":
        return True
    t = text.strip()
    return bool(t) and len(t) < 80 and not t.endswith(".") and classify_heading(t) is not None


def _assign_sections(paras: list[Para]) -> None:
    current = "front_matter"
    for p in paras:
        if _looks_like_heading(p.text, p.style):
            p.is_heading = True
            sec = classify_heading(p.text)
            if sec:
                current = sec
        else:
            # "Abstract: text..." inline
            m = re.match(r"^\s*(abstract|summary)\s*[:.—-]\s+\S", p.text, re.I)
            if m and current == "front_matter":
                current = "abstract"
        p.section = current


def _captions(ms: Manuscript):
    for p in ms.paras:
        m = CAPTION_RE.match(p.text)
        if m and len(p.text) < 1500:
            kind = "Table" if "table" in m.group(1).lower() else "Figure"
            ms.captions.append((p.idx, f"{kind} {m.group(2)}", p.text.strip()))


def read_docx(path: Path) -> Manuscript:
    doc = Document(str(path))
    ms = Manuscript(path=path, kind="docx")
    for i, p in enumerate(doc.paragraphs):
        el = p._p
        has_drawing = bool(el.findall(".//" + qn("w:drawing"))) or bool(el.findall(".//" + qn("w:pict")))
        has_field = bool(el.findall(".//" + qn("w:fldChar"))) or bool(el.findall(".//" + qn("w:fldSimple")))
        try:
            style = p.style.name if p.style is not None else ""
        except Exception:
            style = ""
        ms.paras.append(Para(idx=i, text=p.text, style=style, has_drawing=has_drawing, has_field=has_field))
    for t_i, table in enumerate(doc.tables, 1):
        rows = []
        for row in table.rows:
            cells = []
            for c in row.cells:
                txt = c.text.strip().replace("\n", " ")
                if not cells or cells[-1] != txt:  # merged cells repeat
                    cells.append(txt)
            rows.append(" | ".join(cells))
        ms.tables.append((f"Table object {t_i}", "\n".join(rows)))
    _assign_sections(ms.paras)
    _captions(ms)
    return ms


def _pdf_paragraphs(page_text: str) -> list[str]:
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", page_text)
    blocks = [b for b in re.split(r"\n\s*\n", text) if b.strip()]
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(blocks) >= max(2, len(lines) // 12):
        return [re.sub(r"\s*\n\s*", " ", b).strip() for b in blocks]
    # no blank lines: break where a line is clearly short (end of paragraph) or a heading
    med = statistics.median([len(ln) for ln in lines]) if lines else 0
    paras, cur = [], []
    for ln in lines:
        s = ln.strip()
        if classify_heading(s):
            if cur:
                paras.append(" ".join(cur))
                cur = []
            paras.append(s)
            continue
        cur.append(s)
        if len(s) < 0.7 * med and s.endswith((".", ":", "?", "!")):
            paras.append(" ".join(cur))
            cur = []
    if cur:
        paras.append(" ".join(cur))
    return paras


def read_pdf(path: Path) -> Manuscript:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    ms = Manuscript(path=path, kind="pdf")
    idx = 0
    for pno, page in enumerate(reader.pages, 1):
        try:
            txt = page.extract_text() or ""
        except Exception:
            txt = ""
        for para in _pdf_paragraphs(txt):
            ms.paras.append(Para(idx=idx, text=para, page=pno))
            idx += 1
    if not ms.paras:
        raise ValueError("No text could be extracted from this PDF (it may be scanned). "
                         "Run OCR first or use the Word version.")
    _assign_sections(ms.paras)
    _captions(ms)
    return ms


def read_text(path: Path) -> Manuscript:
    raw = path.read_text(encoding="utf-8", errors="replace")
    ms = Manuscript(path=path, kind="txt")
    blocks = [b for b in re.split(r"\n\s*\n", raw) if b.strip()]
    if len(blocks) < 3:
        blocks = [ln for ln in raw.splitlines() if ln.strip()]
    for i, b in enumerate(blocks):
        b = b.strip()
        style = ""
        if b.startswith("#"):
            style = "Heading 1"
            b = b.lstrip("#").strip()
        ms.paras.append(Para(idx=i, text=re.sub(r"\s*\n\s*", " ", b), style=style))
    _assign_sections(ms.paras)
    _captions(ms)
    return ms


def read_manuscript(path) -> Manuscript:
    path = Path(path)
    ext = path.suffix.lower()
    if ext == ".docx":
        return read_docx(path)
    if ext == ".pdf":
        return read_pdf(path)
    if ext in (".txt", ".md"):
        return read_text(path)
    if ext == ".doc":
        raise ValueError("Old .doc format: please save it as .docx in Word first.")
    raise ValueError(f"Unsupported file type: {ext}")


def manuscript_to_docx(ms: Manuscript, out_path: Path) -> Path:
    """Convert a PDF/TXT manuscript to a .docx whose paragraph order matches ms.paras."""
    doc = Document()
    # Document() starts with no paragraphs; keep a 1:1 mapping idx -> paragraph
    for p in ms.paras:
        if p.is_heading:
            doc.add_paragraph(p.text, style="Heading 1")
        else:
            doc.add_paragraph(p.text)
    doc.save(str(out_path))
    return out_path
