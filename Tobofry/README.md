<p align="center"><img src="assets/tobofry_wordmark.png" alt="Tobofry" width="420"></p>

# Tobofry 1.0: AI research workstation

**Created by Dr. Gurumurthy.** © 2026 Dr. Gurumurthy.

Tobofry is a Windows desktop app with an Office-style interface. It covers the research cycle, from literature searches through peer review, IP drafts and daily monitoring. It updates itself from GitHub Releases.

**No phases, no limits.** All 30 sections are open all the time. The reference count, AI text length and search results have no limits by default (you can set your own limits in Settings). Every safety check and confirmation can be switched on or off.

## Sections
| Section | What it does |
| --- | --- |
| Home Dashboard | Counts, recent projects, tasks (add, edit, tick, delete), alerts (delete, clear) |
| Project Manager | Projects with read-only, checksummed manuscript versions; runs; a full project file browser (open, rename, new folder, delete to Recycle Bin); delete project |
| **AI Assistant** | Run any prompt or your own free command on any material: a manuscript version, the reference library, saved literature, open issues or extra files. Ask follow-ups, then save as Word or Markdown. History can be edited and deleted |
| **Prompt Library** | 42 built-in prompts, including your full Section 30 revision instructions and the full Tobofry specification, plus prompts for every task. Search, create, edit, duplicate, delete, restore, version history, import and export. Use any prompt in the Assistant or in Manuscript Studio |
| **Language Editor** | Separate window for line-by-line language review: approve or reject every suggestion. Offline grammar, spelling (British and American, scientific terms, your own dictionary), punctuation, conciseness, clarity, tone, numbers and units, consistency; paraphrasing; dictionary with synonyms and antonyms (WordNet); readability. Optional **LanguageTool offline pack** (one-time ~300 MB download) adds thousands of rules. **Evidence & references** review: finds statements that need a reference or are outdated, contradicted, overstated or cite retracted papers; grades each revision Critical / Major / Minor / Optional (colour-coded in the text); suggests new references from OpenAlex, PubMed and Crossref with DOI links verified against Crossref; shows a draft revised statement with a highlighted preview (optional AI drafting that may only cite the records found and cannot add unsupported numbers); approve, edit, add references only, delete or reject. New references are added to the reference list as tracked insertions. Saved as Word tracked changes plus a change log |
| **Systematic Review & Meta-analysis** | Protocol (PICO), database search and RIS/BibTeX/CSV import with de-duplication, title/abstract screening one record at a time (keys I/E/M, optional AI hints), full-text screening with reasons, PRISMA 2020 diagram, data extraction (optional AI pre-fill), risk of bias (RoB 2, ROBINS-I, Newcastle-Ottawa, QUADAS-2) with traffic-light plots, meta-analysis (MD, SMD/Hedges' g, OR, RR, RD, generic; fixed or DerSimonian-Laird random effects; I², τ², prediction interval, Egger's test, subgroups) with forest and funnel plots, and a Word report |
| **PDF Library** | All the project's papers with every page searchable (offline); ask questions and get answers with clickable page citations |
| **Version Comparison** | Any two versions: words and paragraphs changed, removed citations/numbers/DOIs flagged, and a Word file with tracked changes |
| **Lab Tools** | Sample size and power (t-tests, proportions, correlation, ANOVA, chi-square) with a methods sentence; tamper-evident lab notebook (SHA-256 chain, attachments, amendments, verify, export); protocols with step timers; inventory with expiry and low-stock alerts; plate-reader import with layouts and blank subtraction; qPCR 2^-ΔΔCt; offline transcription with Whisper (one-time speech pack) |
| **Word-style layout** (new in 1.5) | File / Home / Review / References / Research / Data & Lab / Submit / View / Help tabs like Microsoft Word. The **Document view** shows your manuscript as pages with a Navigation pane (headings, search) and a task pane: **Suggestions** (every tracked change, colour-coded by type, with Accept / Reject / Previous / Next / Accept all by type), **Comments** and **Workflow** (live progress). Show: colour-coded, Word markup, final or original. **Save as new version** keeps undecided changes tracked; **Approve final** accepts the rest and prepares the journal package. Typing and formatting happen in Microsoft Word (**Edit in Word** / **Bring back from Word**), so formatting, tables, equations and reference-manager fields are never damaged. **File** screen: New, Open (recent files first), Save As (Word or PDF), Print, Projects, Settings. Tools open in the centre with a **Back to document** bar. View › Classic brings back the sidebar layout |
| **Revision Workflow** (new in 1.4) | One step from start to finish, each step working on the clean result of the previous one: word level (spelling, grammar, word choice, terms; two passes) → sentence level (restructuring and clarity, AI or offline rules) → paragraph and content (verified scientific revision) → recent-literature update (recent studies for key statements, main findings, suggested revised statements and new paragraphs citing them) → reporting guideline chosen from the document type (PRISMA 2020 with flow numbers, diagram and a draft study-selection paragraph; CONSORT, STROBE, CARE, ARRIVE, STARD, SPIRIT; completeness checks for proposals, narrative reviews and theses) → references → integrity checks. Every step can be **Auto** or **Manual** (approve, edit or reject each change). A **live monitor window** shows each step, action and change word by word. Results: clean final, **colour-coded final** (each type of change its own colour, legend on page 1), tracked changes with one reviewer per type of change, change log, report. Nothing is final until you click **Approve** |
| **References** (in the workflow) | Extracts the list, matches every in-text citation, renumbers by first citation, converts between numbered and author-year styles (9 styles, any time), removes deleted and no-longer-cited references (and their citations), adds new ones, and exports RIS, BibTeX, EndNote XML, CSL-JSON, Word and text |
| **Journal submission package** | After approval: pick the journal (list with search, Journal Finder results and your own journals) and Tobofry applies its rules - citation style, line spacing, line and page numbers, font, figures as separate TIFF files with a legends file, tables at the end or as separate files, separate title page, highlights (e.g. Elsevier 3-5 × 85 characters), graphical abstract at the required size, cover letter, declarations (incl. generative-AI statement) and a checklist; also zipped |
| **File library** | Every file you open, upload or create is remembered, newest first; every "choose a file" button shows your recent and project files with search, plus Browse |
| **Web search without AI** | Wikipedia (free), your own SearXNG server (free), Brave Search or SerpAPI keys (Literature Intelligence). AI and search work together: search finds the sources, AI (if connected) judges them |
| **Free open-access similarity check** | Plagiarism Check tab: distinctive sentences searched as exact phrases in Europe PMC full texts, OpenAlex and Wikipedia, then compared phrase by phrase (open-access sources only) |
| **Writing & Submission Tools** | Submission pack, reviewer simulator, writing coach, title and abstract lab, plain-language summary and outreach, AI-use statement, reporting-guideline check (CONSORT, STROBE, PRISMA, ARRIVE, CARE and others) |
| **Integrity Checks** | Statistics recheck (p-values and GRIM), retraction and correction alerts for cited papers (Crossref), figure image duplication screening (including flipped or rotated copies), journal safety facts |
| **Plagiarism Check** | Free offline pre-check against saved literature and your other papers; Turnitin / iThenticate with your institution's key (not stored in the repository by default); DrillBit and Copyleaks hand-offs |
| Manuscript Studio | Verified revision. Outputs: clean manuscript, manuscript with native Word tracked changes, change log, evidence report, corrected references, figure/table review and unresolved issues |
| Journal Finder | Search journals or get suggestions; picking one sets the reference style automatically |
| Literature Intelligence | OpenAlex, PubMed, Europe PMC, Crossref, Semantic Scholar and DOAJ in one search, with all results paged |
| Data & Statistics Lab | CSV, Excel, SPSS, MATLAB and Word tables; recommends a test and gives effect sizes |
| Figures & Models Studio | 14 figure types at 300 dpi, exported as PNG, SVG or PDF |
| Editorial & Peer Review | Comment mapping, tracked revisions and a response letter |
| Proposal & IP Studio | Proposals, grants, invention disclosures, patent drafts (for attorney review) and prior-art searches |
| Presentation Studio | PowerPoint decks, graphical abstracts and video abstract scripts |
| Reference Manager | Extract, add, edit and delete references; RIS, BibTeX and EndNote; Zotero |
| Bioinformatics & Patents | UniProt, NCBI, PDB, AlphaFold, Reactome, STRING, ClinVar, GEO, PubChem, ChEMBL and Lens |
| Daily AI Monitor | Watch lists (add, edit, pause, delete), daily notes and Windows notifications |
| **IP Manager** | Copyright, trade mark, design and patent filings: numbers, status, deadlines with reminders; draft Form XIV and TM-A filled from your details |
| **Connectors** | Grammarly and Paperpal through Word (round trip with checks), AJE hand-off, LanguageTool (online, Premium or local), plug-ins |
| Collaboration | Shared-folder packages; shared notes (add, edit, delete) |
| Integrations | Zotero, Lens and NCBI keys; Word and Excel; R and Python scripts; Overleaf |
| Settings & Security | AI provider (or **No AI**), optional checks, limits, internet and proxy, display, updates, audit log |

## Working with the app
* **Search everything:** Ctrl+F, or the box in the title bar. Searches projects, prompts, references, literature, tasks, notes and history, with match case, whole word and regex options.
* **Command palette:** Ctrl+K runs any command or prompt by name.
* **Edit and delete everywhere:** right-click any list or table. Deleted files go to the Windows Recycle Bin. Deleted prompts can be restored.
* **Scale and layout:**
  * Ctrl+plus and Ctrl+minus zoom the whole app (70–200%). Ctrl+0 resets it.
  * Drag the sidebar edge to resize it. Ctrl+B hides the sidebar and Ctrl+F1 collapses the ribbon.
  * View > Window size offers presets. F11 switches to full screen.
  * Six colour themes are available, in light or dark.
* **Responsive:** long tasks run in the background with a busy cursor. Every button responds; if something is missing, it tells you what. An automatic test clicks every button on every page before each release.

## Internet and offline
* **Online:** the status bar shows **● Online** or **● Offline**. The app checks the connection every minute. **Settings > Internet connection** has:
  * proxy options (system, none or manual);
  * the Windows certificate store, for university and hospital networks;
  * a **Test internet connection** button that checks each service Tobofry uses.
* **Offline:** Tobofry keeps working. Projects, prompts, the Assistant (with a local AI such as Ollama or LM Studio, or **No AI**), revision checks, statistics, figures, references, documents and slides all work without internet.
  * Every web look-up is saved, so a repeated search or journal style works offline.
  * Common journals have a built-in style table.
  * Online-only actions say so clearly and work again once you reconnect.
  * You can also choose **Work offline** in Settings.

## Installing
Download **Tobofry-Setup.exe** from the newest release and run it. It installs for your Windows user only (no admin
rights needed), adds desktop and Start-menu shortcuts and, optionally, *Open with Tobofry* for Word and PDF files.
Tobofry updates itself after that. (The single-file **Tobofry.exe** still works without installing.)

## Getting Tobofry.exe (automatic)
1. Upload the files to the `Tobofry` folder of the repository (or commit any change to `main`).
2. GitHub Actions runs the tests, then builds `Tobofry.exe` with the Tobofry logo and "Dr. Gurumurthy" in its file details. It publishes a numbered release (v1.0.1, v1.0.2, …).
3. Download `Tobofry.exe` from the newest release. If SmartScreen warns, click **More info > Run anyway** (the app isn't code-signed).

## First use
1. **Settings & Security:** choose an AI provider and paste its key (stored in Windows Credential Manager), or pick **No AI**. Click **Test connection**, then **Save settings**.
2. Drag a `.docx` manuscript onto the window. A project is created and Manuscript Studio opens.
3. Click **Start verified revision**, or open the **AI Assistant** and run any prompt.

Data is stored in two places:
* **Projects:** `Documents\Tobofry\Projects\`
* **Database, settings, prompts and offline cache:** `%APPDATA%\Tobofry`

## Updating
Each copy checks for updates at start-up (or from Help > Check for updates). It downloads the new version in the background, verifies its SHA-256 checksum, replaces itself and restarts. Your projects and settings are kept.

## Running from source
```
pip install -r requirements.txt
python run_tobofry.py
set QT_QPA_PLATFORM=offscreen && python -m pytest -q
```

## Licence
© 2026 Dr. Gurumurthy. All rights reserved. See [LICENSE](LICENSE). You may use the official releases for personal, academic and research work. Copying, modifying or redistributing the source needs written permission.

Tobofry includes open-source components (Qt/PySide6, python-docx, NumPy, pandas, SciPy, Matplotlib and others), which remain under their own licences. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md), or **Help > About > Third-party notices** in the app.

---
Tobofry, software created by **Dr. Gurumurthy**.
