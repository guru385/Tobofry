"""Document types, reporting guidelines and completeness checks.

The workflow first decides what kind of document it is (the user can override), then uses the matching checklist:
PRISMA 2020 for systematic reviews, CONSORT for randomised trials, STROBE for observational studies, CARE for case
reports, ARRIVE for animal studies, STARD for diagnostic accuracy, SPIRIT for trial protocols, and completeness
checklists for project/grant proposals, narrative reviews and theses.

Checks are text searches: they tell you where an item seems to be missing, they do not judge quality. Items marked
"key items" lists are the main items of that guideline, not the full official checklist - always finish with the
official checklist from the guideline's website (EQUATOR Network).
"""
from __future__ import annotations

import re

DOC_TYPES = {
    "research": "Original research article",
    "systematic": "Systematic review / meta-analysis",
    "review": "Narrative or scoping review",
    "proposal": "Project / grant proposal",
    "thesis": "Thesis or dissertation (chapter)",
    "case": "Case report / case series",
    "trial": "Randomised clinical trial report",
    "protocol": "Study protocol",
    "other": "Other document (report, book chapter, essay)",
}


def detect_type(texts: list[str]) -> tuple[str, str]:
    """(type, reason) from the title, abstract and headings."""
    head = " ".join(t for t in texts[:15] if t)[:4000].lower()
    heads = " | ".join(t.lower() for t in texts if t and len(t) < 80)
    allt = " ".join(texts).lower()
    if re.search(r"systematic review|meta-analys|meta analys|prisma", head):
        return "systematic", "the title/abstract mentions a systematic review or meta-analysis"
    if re.search(r"\bstudy protocol\b|\bprotocol for\b|\btrial protocol\b", head):
        return "protocol", "the title mentions a protocol"
    if re.search(r"randomi[sz]ed (controlled )?(clinical )?trial", head) or "consort" in allt:
        return "trial", "the abstract describes a randomised trial"
    if re.search(r"\bcase report\b|\bcase series\b|case presentation", head + heads):
        return "case", "it is presented as a case report"
    if re.search(r"specific aims|work ?plan|deliverables|budget( justification)?|expected outcomes?|milestones|"
                 r"gantt|project duration|principal investigator", heads) or re.search(r"\bproposal\b", head[:300]):
        return "proposal", "it has proposal sections (aims, work plan, budget or deliverables)"
    if re.search(r"\bchapter \d|\bthesis\b|\bdissertation\b", head[:600]):
        return "thesis", "it is described as a thesis or chapter"
    if re.search(r"\b(narrative|scoping|literature|critical|integrative|state[- ]of[- ]the[- ]art|mini[- ]?)\s*review\b|"
                 r"\ba review\b|: a review", head[:600]):
        return "review", "the title describes a review"
    if re.search(r"\bmethods?\b", heads) and re.search(r"\bresults?\b", heads):
        return "research", "it has Methods and Results sections"
    return "other", "no specific structure was recognised"


def guideline_for(doc_type: str, texts: list[str]) -> str:
    allt = " ".join(texts[:60]).lower()
    if doc_type == "systematic":
        return "PRISMA 2020"
    if doc_type == "trial":
        return "CONSORT (key items)"
    if doc_type == "case":
        return "CARE (key items)"
    if doc_type == "protocol":
        return "SPIRIT (key items)"
    if doc_type == "proposal":
        return "Proposal completeness"
    if doc_type == "review":
        return "Narrative review completeness"
    if doc_type == "thesis":
        return "Thesis completeness"
    if doc_type == "research":
        if re.search(r"\b(mice|mouse|rats?|murine|zebrafish|rabbits?|animal model|in vivo)\b", allt):
            return "ARRIVE Essential 10"
        if re.search(r"sensitivity and specificity|diagnostic accuracy|area under the (roc )?curve|\bauc\b", allt):
            return "STARD (key items)"
        if re.search(r"cohort|case-control|cross-sectional|observational|retrospective|prospective", allt):
            return "STROBE (key items)"
        return "Research article completeness"
    return "General completeness"


# (id, section, item, regex that shows the item is present)
CHECKLISTS = {
    "PRISMA 2020": [
        ("1", "Title", "Identify the report as a systematic review", r"systematic review|meta-analys"),
        ("2", "Abstract", "Structured abstract (PRISMA 2020 for Abstracts)", r"background|objective|methods|results|conclusion"),
        ("3", "Introduction", "Rationale in the context of existing knowledge", r"rationale|however|gap|unclear|remains|little is known"),
        ("4", "Introduction", "Explicit objective(s) or question(s) (e.g. PICO)", r"objective|aim|we aimed|research question|pico|population.*intervention"),
        ("5", "Methods", "Eligibility criteria and how studies were grouped", r"eligibility|inclusion criteria|exclusion criteria|were included if|were eligible"),
        ("6", "Methods", "Information sources with the date last searched", r"pubmed|medline|embase|scopus|web of science|cochrane|cinahl|psycinfo|google scholar"),
        ("7", "Methods", "Full search strategy for all databases", r"search strategy|search terms|boolean|mesh|search string|supplementary.*search"),
        ("8", "Methods", "Selection process (reviewers, independence, automation tools)", r"two (independent )?reviewers|independently screened|screened independently|rayyan|covidence|disagreements? (were )?resolved"),
        ("9", "Methods", "Data collection process", r"data (were )?extracted|data extraction|extraction form"),
        ("10", "Methods", "Data items (outcomes and other variables sought)", r"outcomes? (of interest|sought|extracted)|primary outcome|data items|variables extracted"),
        ("11", "Methods", "Risk of bias assessment tool and process", r"risk of bias|rob[ -]?2|robins|newcastle|quadas|jbi|quality assessment"),
        ("12", "Methods", "Effect measures (e.g. risk ratio, mean difference)", r"risk ratio|odds ratio|mean difference|standardi[sz]ed mean difference|hazard ratio|effect size"),
        ("13", "Methods", "Synthesis methods (model, heterogeneity, sensitivity analyses)", r"random[- ]effects|fixed[- ]effect|heterogeneity|i2|i²|subgroup|sensitivity analys|narrative synthesis"),
        ("14", "Methods", "Reporting bias assessment", r"publication bias|funnel plot|egger|reporting bias|small[- ]study"),
        ("15", "Methods", "Certainty assessment (e.g. GRADE)", r"\bgrade\b|certainty of (the )?evidence|quality of (the )?evidence"),
        ("16", "Results", "Study selection with numbers and a flow diagram", r"flow diagram|prisma flow|records (were )?identified|records screened|full[- ]text"),
        ("17", "Results", "Study characteristics", r"characteristics of (the )?(included )?studies|study characteristics|table 1"),
        ("18", "Results", "Risk of bias in studies", r"risk of bias|low risk|high risk|some concerns"),
        ("19", "Results", "Results of individual studies", r"forest plot|individual studies|each study"),
        ("20", "Results", "Results of syntheses (pooled estimate, CI, heterogeneity)", r"pooled|95% ?ci|confidence interval|i2|i²|heterogeneity"),
        ("21", "Results", "Reporting biases", r"publication bias|funnel|egger"),
        ("22", "Results", "Certainty of evidence", r"\bgrade\b|certainty|quality of evidence"),
        ("23", "Discussion", "Interpretation, limitations of evidence and of review, implications", r"limitation|implication|future research"),
        ("24", "Other", "Registration and protocol (e.g. PROSPERO number)", r"prospero|crd\d|registered|registration|protocol"),
        ("25", "Other", "Support / funding", r"funding|funded|grant|support"),
        ("26", "Other", "Competing interests", r"competing interest|conflicts? of interest|declare"),
        ("27", "Other", "Availability of data, code and other materials", r"data availability|available (from|on|upon)|supplementary|repository|github|osf"),
    ],
    "CONSORT (key items)": [
        ("1a", "Title", "Identified as a randomised trial in the title", r"randomi[sz]ed"),
        ("2", "Introduction", "Background, rationale and objectives/hypotheses", r"objective|hypothes|aim"),
        ("3", "Methods", "Trial design and allocation ratio", r"parallel|crossover|allocation ratio|1:1|factorial"),
        ("4", "Methods", "Eligibility criteria and settings", r"eligib|inclusion criteria|exclusion criteria"),
        ("5", "Methods", "Interventions in enough detail to replicate", r"intervention|received|administered|dose"),
        ("6", "Methods", "Pre-specified primary and secondary outcomes", r"primary outcome|secondary outcome|endpoint"),
        ("7", "Methods", "Sample size calculation", r"sample size|power calculation|80% power|90% power"),
        ("8-10", "Methods", "Randomisation: sequence, concealment, implementation", r"random(i[sz]ation)? sequence|computer[- ]generated|block|concealment|sealed|envelope"),
        ("11", "Methods", "Blinding (who was blinded)", r"blind|mask"),
        ("12", "Methods", "Statistical methods", r"statistical analys|intention[- ]to[- ]treat|per[- ]protocol"),
        ("13", "Results", "Participant flow (diagram) and losses", r"flow diagram|consort diagram|lost to follow|withdrew|discontinued"),
        ("15", "Results", "Baseline characteristics table", r"baseline characteristics|table 1"),
        ("17", "Results", "Outcome estimates with effect size and precision", r"95% ?ci|confidence interval|difference"),
        ("19", "Results", "Harms / adverse events", r"adverse event|harm|side effect|safety"),
        ("20-22", "Discussion", "Limitations, generalisability and interpretation", r"limitation|generali[sz]ab"),
        ("23", "Other", "Trial registration number and registry", r"nct\d|ctri|isrctn|registered|registration"),
        ("24", "Other", "Where the full protocol can be accessed", r"protocol"),
        ("25", "Other", "Funding", r"funding|funded|grant"),
    ],
    "STROBE (key items)": [
        ("1", "Title/Abstract", "Study design named in title or abstract", r"cohort|case-control|cross-sectional|observational"),
        ("3", "Introduction", "Specific objectives and hypotheses", r"objective|aim|hypothes"),
        ("4-5", "Methods", "Study design, setting, dates of recruitment and follow-up", r"setting|between (19|20)\d\d|recruited|period"),
        ("6", "Methods", "Participants: eligibility, sources, selection", r"eligib|inclusion|exclusion|participants"),
        ("7", "Methods", "Variables: outcomes, exposures, confounders", r"outcome|exposure|confound|covariate"),
        ("9", "Methods", "Efforts to address bias", r"bias"),
        ("10", "Methods", "How the study size was arrived at", r"sample size|study size|power"),
        ("12", "Methods", "Statistical methods incl. confounding and missing data", r"statistical|regression|adjusted|missing data|imputation"),
        ("13", "Results", "Numbers at each stage (flow diagram)", r"flow|excluded|eligible|enrolled"),
        ("14", "Results", "Descriptive data of participants", r"characteristics|table 1|demograph"),
        ("16", "Results", "Unadjusted and adjusted estimates with precision", r"adjusted|95% ?ci|confidence interval"),
        ("19", "Discussion", "Limitations, including bias and imprecision", r"limitation"),
        ("22", "Other", "Funding", r"funding|funded|grant"),
    ],
    "CARE (key items)": [
        ("1", "Title", "The words 'case report' in the title", r"case report|case series"),
        ("2", "Keywords", "Key words", r"keywords?|key words"),
        ("3", "Abstract", "Abstract: introduction, case, conclusion", r"abstract"),
        ("5", "Patient information", "De-identified patient information and history", r"year[- ]old|presented|history"),
        ("6", "Clinical findings", "Clinical findings", r"examination|findings|on examination"),
        ("7", "Timeline", "Timeline of the episode of care", r"timeline|day \d|week \d|month"),
        ("8", "Diagnostic assessment", "Diagnostic methods and reasoning", r"diagnos|differential"),
        ("9", "Therapeutic intervention", "Treatment given", r"treat|therapy|administered|surgery"),
        ("10", "Follow-up and outcomes", "Follow-up and outcomes", r"follow[- ]up|outcome|recovered"),
        ("11", "Discussion", "Strengths, limitations, literature, take-away lessons", r"discussion|limitation|literature|lesson"),
        ("12", "Patient perspective", "Patient perspective (when possible)", r"patient(?:'s)? perspective|the patient (said|reported|felt)"),
        ("13", "Informed consent", "Informed consent", r"consent"),
    ],
    "ARRIVE Essential 10": [
        ("1", "Study design", "Groups, controls and experimental unit", r"control group|experimental unit|groups?"),
        ("2", "Sample size", "Number of animals and how it was decided", r"sample size|power|n ?= ?\d+ (mice|rats|animals)"),
        ("3", "Inclusion/exclusion", "Criteria and animals excluded", r"inclusion|exclusion|excluded"),
        ("4", "Randomisation", "Randomisation method", r"random"),
        ("5", "Blinding", "Who was aware of group allocation", r"blind"),
        ("6", "Outcome measures", "Outcome measures defined", r"outcome|measured"),
        ("7", "Statistical methods", "Statistical methods", r"statistical|anova|t-test|regression"),
        ("8", "Experimental animals", "Species, strain, sex, age, weight", r"strain|male|female|weeks old|weigh"),
        ("9", "Procedures", "Experimental procedures in detail", r"procedure|anaesthe|anesthe|euthan"),
        ("10", "Results", "Results for each analysis with precision", r"95% ?ci|mean|sd|sem"),
        ("E", "Ethics", "Ethical approval statement", r"ethic|approved by|iacuc|cpcsea"),
    ],
    "STARD (key items)": [
        ("1", "Title", "Identified as a diagnostic accuracy study", r"diagnostic accuracy|sensitivity|specificity"),
        ("3", "Introduction", "Clinical background and intended use of the test", r"intended use|clinical role|background"),
        ("6-9", "Methods", "Participants, setting, enrolment", r"participants|enrol|consecutive"),
        ("10", "Methods", "Index test and reference standard in detail", r"index test|reference standard|gold standard"),
        ("12", "Methods", "Positivity cut-offs", r"cut[- ]?off|threshold"),
        ("13", "Methods", "Blinding of test readers", r"blind"),
        ("14", "Methods", "Methods for estimating accuracy", r"sensitivity|specificity|roc|auc"),
        ("19", "Results", "Flow of participants (diagram)", r"flow|excluded"),
        ("23", "Results", "Cross tabulation of index test vs reference standard", r"2 ?x ?2|cross[- ]tab|true positive|false negative"),
        ("24", "Results", "Accuracy estimates with 95% CI", r"95% ?ci|confidence interval"),
        ("27", "Other", "Registration", r"registered|registration"),
    ],
    "SPIRIT (key items)": [
        ("1", "Title", "Descriptive title with design, population, interventions", r"protocol|randomi|trial"),
        ("2", "Registration", "Trial identifier and registry", r"registered|registration|nct\d|ctri|isrctn"),
        ("6", "Introduction", "Background and rationale", r"rationale|background"),
        ("7", "Objectives", "Specific objectives or hypotheses", r"objective|hypothes"),
        ("10", "Methods", "Eligibility criteria", r"eligib|inclusion|exclusion"),
        ("11", "Methods", "Interventions", r"intervention"),
        ("12", "Methods", "Outcomes", r"outcome"),
        ("13", "Methods", "Participant timeline", r"timeline|schedule|visit"),
        ("14", "Methods", "Sample size", r"sample size|power"),
        ("16", "Methods", "Allocation / randomisation", r"random|allocation|conceal"),
        ("20", "Methods", "Statistical methods", r"statistical"),
        ("21", "Methods", "Data monitoring", r"monitor|dsmb|data safety"),
        ("24", "Ethics", "Research ethics approval", r"ethic|approval|irb"),
        ("26", "Ethics", "Consent", r"consent"),
        ("31", "Dissemination", "Dissemination policy", r"disseminat|publish|publication"),
    ],
    "Proposal completeness": [
        ("P1", "Title", "Clear, specific project title", r"\w"),
        ("P2", "Summary", "Executive summary / abstract", r"summary|abstract|overview"),
        ("P3", "Background", "Background and rationale with recent literature", r"background|rationale|introduction|state of the art"),
        ("P4", "Problem", "Problem statement / knowledge gap", r"problem|gap|need|unmet|challenge"),
        ("P5", "Aims", "Aims and specific objectives (measurable)", r"\baims?\b|objective"),
        ("P6", "Questions", "Research questions or hypotheses", r"hypothes|research question"),
        ("P7", "Methods", "Methodology / approach for each objective", r"method|approach|design"),
        ("P8", "Work plan", "Work plan, timeline or Gantt chart, milestones", r"work ?plan|timeline|gantt|milestone|month \d|year \d|phase"),
        ("P9", "Outcomes", "Expected outcomes and deliverables", r"expected outcome|deliverable|output"),
        ("P10", "Impact", "Significance, innovation and impact", r"impact|significan|innovat|novel"),
        ("P11", "Budget", "Budget and justification", r"budget|cost|justification|inr|₹|\$|usd|lakh"),
        ("P12", "Team", "Team, roles and expertise; facilities", r"team|investigator|expertise|facilit|infrastructure"),
        ("P13", "Risks", "Risks and mitigation", r"risk|mitigat|contingenc|limitation"),
        ("P14", "Ethics", "Ethics / biosafety / regulatory approvals", r"ethic|biosafety|approval|consent"),
        ("P15", "Dissemination", "Dissemination, sustainability, data management", r"disseminat|publication|sustainab|data management"),
        ("P16", "References", "References", r"references|bibliography"),
    ],
    "Narrative review completeness": [
        ("N1", "Title/Abstract", "Type of review named; abstract states scope and main messages", r"review"),
        ("N2", "Introduction", "Why the review is needed now (gap / new evidence)", r"however|gap|recent|need|lack"),
        ("N3", "Aims", "Explicit aims or questions", r"aim|objective|purpose|we (review|summari[sz]e|discuss)"),
        ("N4", "Search", "How literature was found (databases, terms, years)", r"pubmed|scopus|web of science|google scholar|searched|search terms"),
        ("N5", "Evidence", "Key statements referenced; recent evidence included", r"\[\d|\(\w+ et al\.?,? \d{4}"),
        ("N6", "Critical appraisal", "Strengths and weaknesses of the evidence discussed", r"limitation|bias|small sample|heterogen|quality of"),
        ("N7", "Synthesis", "Summary table or figure of the evidence", r"table \d|figure \d"),
        ("N8", "Future", "Gaps and future directions", r"future|further research|warrant"),
        ("N9", "Conclusion", "Conclusions supported by the evidence", r"conclusion|in summary|to conclude"),
    ],
    "Thesis completeness": [
        ("T1", "Front matter", "Abstract", r"abstract"),
        ("T2", "Introduction", "Background, problem statement and aims", r"aim|objective|problem"),
        ("T3", "Literature", "Literature review", r"review of literature|literature review"),
        ("T4", "Methods", "Materials and methods", r"method"),
        ("T5", "Results", "Results", r"result"),
        ("T6", "Discussion", "Discussion with limitations", r"discussion|limitation"),
        ("T7", "Conclusion", "Conclusions and future work", r"conclusion|future"),
        ("T8", "References", "References", r"references|bibliography"),
    ],
    "Research article completeness": [
        ("R1", "Title", "Informative title", r"\w"),
        ("R2", "Abstract", "Abstract with aim, methods, key results and conclusion", r"abstract"),
        ("R3", "Keywords", "Keywords", r"keywords?"),
        ("R4", "Introduction", "Gap and explicit aim/hypothesis", r"aim|objective|hypothes"),
        ("R5", "Methods", "Methods detailed enough to repeat; statistics described", r"statistical|analys"),
        ("R6", "Ethics", "Ethics approval / consent statement (if applicable)", r"ethic|consent|approved"),
        ("R7", "Results", "Results with effect sizes and precision", r"95% ?ci|±|mean|median|p ?[<=]"),
        ("R8", "Discussion", "Comparison with literature, limitations", r"limitation|consistent with|in contrast"),
        ("R9", "Conclusion", "Conclusion matching the results", r"conclusion|in summary"),
        ("R10", "Declarations", "Funding, conflicts of interest, data availability", r"funding|conflict|competing|data availability"),
    ],
    "General completeness": [
        ("G1", "Structure", "Clear headings and logical order", r"\w"),
        ("G2", "Purpose", "Purpose stated early", r"aim|purpose|objective"),
        ("G3", "Evidence", "Claims supported by references", r"\[\d|\(\w+ et al"),
        ("G4", "Conclusion", "Conclusion or summary", r"conclusion|summary"),
    ],
}


def check(name: str, texts: list[str]) -> list[dict]:
    allt = "\n".join(texts).lower()
    rows = []
    for iid, sec, item, rx in CHECKLISTS.get(name, []):
        m = re.search(rx, allt)
        where = ""
        if m:
            for k, t in enumerate(texts):
                if re.search(rx, (t or "").lower()):
                    where = f"paragraph {k + 1}"
                    break
        rows.append({"id": iid, "section": sec, "item": item, "found": bool(m), "where": where})
    return rows


# ----------------------------------------------------------------------------- PRISMA numbers
_N = r"(\d{1,3}(?:,\d{3})*|\d+)"
PRISMA_RX = {
    "identified": [rf"{_N}\s+(?:records|articles|studies|citations|publications|papers)\s+(?:were\s+)?(?:identified|retrieved|found)",
                   rf"(?:identified|retrieved|yielded)\s+(?:a total of\s+)?{_N}\s+(?:records|articles|studies|citations)"],
    "duplicates": [rf"{_N}\s+duplicates?", rf"duplicates?\s*\(n\s*=\s*{_N}\)", rf"removal of\s+{_N}\s+duplicates?"],
    "screened": [rf"{_N}\s+(?:records|articles|studies|titles(?: and abstracts)?)\s+(?:were\s+)?screened",
                 rf"screened\s+{_N}"],
    "assessed": [rf"{_N}\s+(?:full[- ]text\s+)?(?:articles|reports|studies)\s+(?:were\s+)?assessed",
                 rf"{_N}\s+full[- ]texts?"],
    "included": [rf"{_N}\s+(?:studies|articles|trials|reports)\s+(?:were\s+)?(?:finally\s+)?included",
                 rf"(?:included|including)\s+{_N}\s+(?:studies|articles|trials)"],
}


def _int(s):
    return int(s.replace(",", ""))


def prisma_numbers(texts: list[str], store_counts: dict | None = None) -> dict:
    """PRISMA flow numbers from the project's screening records (preferred) or from the manuscript text."""
    if store_counts and store_counts.get("identified"):
        c = dict(store_counts)
        c["source"] = "the project's Systematic Review records"
        return c
    allt = " ".join(texts)
    c = {}
    for k, rxs in PRISMA_RX.items():
        for rx in rxs:
            m = re.search(rx, allt, re.I)
            if m:
                c[k] = _int(m.group(1))
                break
    if not c:
        return {}
    ident = c.get("identified")
    dup = c.get("duplicates", 0)
    scr = c.get("screened", (ident - dup) if ident else None)
    ass = c.get("assessed")
    inc = c.get("included")
    out = {"identified": ident, "duplicates": dup, "screened": scr,
           "excluded_ta": (scr - ass) if (scr and ass) else None, "sought": ass, "not_retrieved": 0, "assessed": ass,
           "excluded_ft": ({"Not eligible": ass - inc} if (ass and inc is not None) else {}), "included": inc,
           "source": "numbers found in the manuscript text"}
    return out


def prisma_problems(c: dict) -> list[str]:
    p = []
    if not c:
        return ["No PRISMA flow numbers were found. Report: records identified, duplicates removed, records "
                "screened, records excluded, reports assessed, reports excluded (with reasons) and studies included."]
    for k in ("identified", "screened", "assessed", "included"):
        if c.get(k) in (None, ""):
            p.append(f"The number of {k.replace('_', ' ')} records/studies is not reported.")
    try:
        if c["identified"] is not None and c["screened"] is not None and c["identified"] - (c.get("duplicates") or 0) != c["screened"]:
            p.append(f"Numbers do not add up: identified ({c['identified']}) minus duplicates ({c.get('duplicates') or 0}) "
                     f"is not equal to screened ({c['screened']}).")
        if c["assessed"] and c["included"] is not None and c["included"] > c["assessed"]:
            p.append("More studies are included than were assessed in full text.")
    except Exception:  # noqa: BLE001
        pass
    return p


def prisma_paragraph(c: dict) -> str:
    """Draft 'Study selection' paragraph from the flow numbers (no invented numbers: missing ones become [n = ?])."""
    def n(k):
        v = c.get(k)
        return f"{v:,}" if isinstance(v, int) else "[n = ?]"
    reasons = c.get("excluded_ft") or {}
    rs = "; ".join(f"{k.lower()} (n = {v})" for k, v in reasons.items()) if reasons else "[reasons and numbers]"
    return (f"The database searches identified {n('identified')} records. After removing {n('duplicates')} duplicates, "
            f"{n('screened')} records were screened by title and abstract, and {n('excluded_ta')} were excluded. "
            f"The full texts of {n('assessed')} reports were assessed for eligibility; reports were excluded for the "
            f"following reasons: {rs}. In total, {n('included')} studies met the inclusion criteria and were included "
            f"in the review (Figure 1, PRISMA 2020 flow diagram).")
