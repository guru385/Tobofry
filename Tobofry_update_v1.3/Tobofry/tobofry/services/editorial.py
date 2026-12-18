"""Editorial & Peer Review: split reviewer letters, map comments to passages, revise, write the response letter."""
from __future__ import annotations

import json
import re
from pathlib import Path

from docx import Document
from docx.shared import Pt, RGBColor

from ..core import outputs
from ..core.extract import read_manuscript
from ..core.pipeline import _numbers
from ..core.providers import chat_json
from ..core import cut

SYSTEM = ("You are an experienced academic editor helping authors respond to peer review. Be accurate and polite. "
          "Never invent data or results; when a comment needs new experiments or data, say so and mark it for the author.")


def read_letter(path_or_text: str) -> str:
    p = Path(path_or_text)
    if len(path_or_text) < 400 and p.exists():
        if p.suffix.lower() in (".docx", ".pdf", ".txt", ".md"):
            return "\n".join(x.text for x in read_manuscript(p).paras if x.text.strip())
        return p.read_text(encoding="utf-8", errors="replace")
    return path_or_text


def split_comments(client, letter: str, log=None) -> dict:
    msg = f"""Split this decision letter / reviewer report into individual comments.
Return JSON {{"decision": "accept|minor revision|major revision|reject and resubmit|reject|unclear",
"editor_summary": str,
"reviewers": [{{"name": "Editor|Reviewer 1|...", "comments": [{{"id": "R1.1", "text": "verbatim comment",
  "type": "major|minor|editorial|praise", "section_hint": "which manuscript section it concerns"}}]}}]}}
Keep each comment's text verbatim. Number ids per reviewer (E.1, R1.1, R1.2, R2.1 ...).
LETTER:
<<<
{cut(letter)}
>>>"""
    return chat_json(client, SYSTEM, msg, log=log)


def _index(ms):
    return [p for p in ms.paras if p.editable and p.section != "references"]


def map_comments(client, comments, ms, log=None) -> dict:
    paras = _index(ms)
    idx = cut("\n".join(f"P{p.idx} [{p.section}] {p.text[:240]}" for p in paras))
    lst = "\n".join(f"{c['id']}: {c['text']}" for c in comments)
    msg = f"""For each reviewer comment, list the manuscript paragraphs (ids) it refers to (max 4), or [] if it is general.
Return JSON {{"map": {{"R1.1": [12, 13], ...}}}}
COMMENTS:
{lst}
PARAGRAPH INDEX (id, section, start of text):
{idx}"""
    m = chat_json(client, SYSTEM, msg, log=log).get("map", {})
    valid = {p.idx for p in paras}
    return {k: [int(i) for i in v if str(i).isdigit() and int(i) in valid] for k, v in m.items()}


def respond(client, comment, targets, current, ms, log=None) -> dict:
    by = {p.idx: p for p in ms.paras}
    ptxt = "\n\n".join(f"<<P{i} | section={by[i].section}>>\n{current.get(i, by[i].text)}" for i in targets) or "(none)"
    msg = f"""Reviewer comment {comment['id']} ({comment.get('type')}): {comment['text']}

Relevant manuscript paragraphs:
{ptxt}

Decide the action and draft the reply. Return JSON {{"action": "revised|clarified|rebutted|needs_author",
"response": "polite point-by-point reply to the reviewer, saying exactly what changed and where",
"edits": [{{"id": int, "revised_text": "full revised paragraph"}}],
"author_todo": "what the authors must do themselves (new data, analyses, confirmations) or empty"}}
Rules: only edit the listed paragraphs; do not change numbers or results; do not add citations."""
    return chat_json(client, SYSTEM, msg, log=log)


def process(client, manuscript_path, letter_src, out_dir, log=print, progress=None, cancel=None):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ms = read_manuscript(manuscript_path)
    letter = read_letter(letter_src)
    log("Splitting the letter into comments...")
    split = split_comments(client, letter, log=log)
    comments = [dict(c, reviewer=r.get("name", "")) for r in split.get("reviewers", []) for c in r.get("comments", [])]
    comments = [c for c in comments if c.get("text")]
    log(f"{len(comments)} comments found (decision: {split.get('decision')}).")
    actionable = [c for c in comments if c.get("type") != "praise"]
    mapping = map_comments(client, actionable, ms, log=log) if actionable else {}
    by = {p.idx: p for p in ms.paras}
    current, notes, rows = {}, {}, []
    for i, c in enumerate(comments, 1):
        if cancel and cancel.is_set():
            raise RuntimeError("Cancelled")
        if progress:
            progress(i / max(1, len(comments)), f"Comment {c['id']}")
        if c.get("type") == "praise":
            rows.append(dict(c, action="acknowledged", response="We thank the reviewer for this positive comment.",
                             changes=[], author_todo="", status="completed", targets=[]))
            continue
        targets = mapping.get(c["id"], [])
        r = respond(client, c, targets, current, ms, log=log)
        changes = []
        for e in r.get("edits", []) or []:
            try:
                pid = int(e.get("id"))
            except Exception:
                continue
            new = re.sub(r"\s+", " ", str(e.get("revised_text") or "")).strip()
            if pid not in targets or not new:
                continue
            old = current.get(pid, by[pid].text)
            if by[pid].section == "results" and _numbers(old) != _numbers(new):
                r["author_todo"] = (r.get("author_todo") or "") + f" Proposed change to Results paragraph {pid + 1} " \
                                   "altered numbers and was not applied."
                continue
            current[pid] = new
            changes.append(f"{by[pid].section.title()}, paragraph {pid + 1}")
            notes.setdefault(pid, []).append(f"{c['id']} ({c.get('reviewer')}): {c['text'][:300]}")
        status = "pending (author)" if (r.get("action") == "needs_author" or r.get("author_todo")) else "completed"
        rows.append(dict(c, action=r.get("action", ""), response=r.get("response", ""), changes=changes,
                         author_todo=(r.get("author_todo") or "").strip(), status=status, targets=targets))
    stats = outputs.write_docx_outputs(manuscript_path if ms.kind == "docx" else _as_docx(ms, out_dir),
                                       out_dir / "revised_manuscript_clean.docx",
                                       out_dir / "revised_manuscript_tracked_changes.docx", current, notes, [], None)
    write_response_letter(split, rows, out_dir / "response_to_reviewers.docx")
    write_report(rows, out_dir / "revision_completion_report.xlsx")
    (out_dir / "editorial.json").write_text(json.dumps({"decision": split.get("decision"), "rows": rows},
                                                       indent=2, ensure_ascii=False), encoding="utf-8")
    log(f"Done: {sum(r['status'] == 'completed' for r in rows)} completed, "
        f"{sum(r['status'] != 'completed' for r in rows)} need the authors; {stats['insertions']} insertions.")
    return rows, split


def _as_docx(ms, out_dir):
    from ..core.extract import manuscript_to_docx

    return manuscript_to_docx(ms, Path(out_dir) / "_source.docx")


def write_response_letter(split, rows, path):
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)
    doc.add_heading("Response to reviewers", 0)
    doc.add_paragraph("Dear Editor,")
    doc.add_paragraph("We thank the editor and reviewers for their careful reading and constructive comments. "
                      "Below we respond point by point; reviewer comments are in italics and changes are shown with "
                      "tracked changes in the revised manuscript.")
    reviewer = None
    for r in rows:
        if r.get("reviewer") != reviewer:
            reviewer = r.get("reviewer")
            doc.add_heading(reviewer or "Comments", 1)
        p = doc.add_paragraph()
        p.add_run(f"Comment {r['id']}: ").bold = True
        p.add_run(r["text"]).italic = True
        resp = doc.add_paragraph()
        resp.add_run("Response: ").bold = True
        resp.add_run(r.get("response") or "")
        if r.get("changes"):
            doc.add_paragraph("Changes: " + "; ".join(r["changes"]) + ".")
        if r.get("author_todo"):
            t = doc.add_paragraph()
            run = t.add_run("[AUTHORS TO COMPLETE] " + r["author_todo"])
            run.font.color.rgb = RGBColor(0xC0, 0x00, 0x00)
    doc.add_paragraph("Sincerely,\n[Corresponding author]")
    doc.save(str(path))


def write_report(rows, path):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Revision status"
    ws.append(["Comment", "Reviewer", "Type", "Status", "Action", "Changed passages", "Response", "Authors to do",
               "Comment text"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append([r["id"], r.get("reviewer"), r.get("type"), r["status"], r.get("action"), "; ".join(r.get("changes", [])),
                   r.get("response"), r.get("author_todo"), r["text"]])
    for i, w in enumerate([9, 12, 10, 16, 12, 30, 60, 40, 60], 1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    wb.save(str(path))
