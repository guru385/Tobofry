<p align="center"><img src="assets/tobofry_wordmark.png" alt="Tobofry" width="420"></p>

# Tobofry 1.0: AI research workstation

**Created by Dr. Gurumurthy.** © 2026 Dr. Gurumurthy.

Tobofry is a Windows desktop app with an Office-style interface. It covers the research cycle, from literature searches through peer review, IP drafts and daily monitoring. It updates itself from GitHub Releases.

**No phases, no limits.** All 18 sections are open all the time. The reference count, AI text length and search results have no limits by default (you can set your own limits in Settings). Every safety check and confirmation can be switched on or off.

## Sections
| Section | What it does |
| --- | --- |
| Home Dashboard | Counts, recent projects, tasks (add, edit, tick, delete), alerts (delete, clear) |
| Project Manager | Projects with read-only, checksummed manuscript versions; runs; a full project file browser (open, rename, new folder, delete to Recycle Bin); delete project |
| **AI Assistant** | Run any prompt or your own free command on any material: a manuscript version, the reference library, saved literature, open issues or extra files. Ask follow-ups, then save as Word or Markdown. History can be edited and deleted |
| **Prompt Library** | 42 built-in prompts, including your full Section 30 revision instructions and the full Tobofry specification, plus prompts for every task. Search, create, edit, duplicate, delete, restore, version history, import and export. Use any prompt in the Assistant or in Manuscript Studio |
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

---
Tobofry, software created by **Dr. Gurumurthy**.
