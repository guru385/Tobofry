"""Bioinformatics & Patents look-ups (public APIs). Each returns rows of {id, name, details, url}."""
from __future__ import annotations

from urllib.parse import quote

from . import http

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"


def _ncbi(db, term, n, keys, fmt):
    extra = {"api_key": keys["ncbi_api_key"]} if keys.get("ncbi_api_key") else {}
    j = http.get_json(EUTILS + "esearch.fcgi", {"db": db, "term": term, "retmax": n, "retmode": "json", **extra})
    ids = (j or {}).get("esearchresult", {}).get("idlist", [])
    if not ids:
        return []
    s = http.get_json(EUTILS + "esummary.fcgi", {"db": db, "id": ",".join(ids), "retmode": "json", **extra})
    res = (s or {}).get("result", {})
    return [fmt(i, res.get(i) or {}) for i in ids]


def ncbi_gene(q, n, keys):
    return _ncbi("gene", q, n, keys, lambda i, d: {
        "id": f"GeneID:{i}", "name": f"{d.get('name', '')} — {d.get('description', '')}",
        "details": f"{(d.get('organism') or {}).get('scientificname', '')}; chr {d.get('chromosome', '')}; "
                   f"{(d.get('summary') or '')[:200]}", "url": f"https://www.ncbi.nlm.nih.gov/gene/{i}"})


def clinvar(q, n, keys):
    return _ncbi("clinvar", q, n, keys, lambda i, d: {
        "id": d.get("accession", i), "name": d.get("title", ""),
        "details": ((d.get("germline_classification") or d.get("clinical_significance") or {}).get("description", "")),
        "url": f"https://www.ncbi.nlm.nih.gov/clinvar/variation/{i}/"})


def geo(q, n, keys):
    return _ncbi("gds", q, n, keys, lambda i, d: {
        "id": d.get("accession", i), "name": d.get("title", ""),
        "details": f"{d.get('taxon', '')}; {d.get('n_samples', '')} samples; {(d.get('summary') or '')[:160]}",
        "url": f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={d.get('accession', '')}"})


def uniprot(q, n, keys):
    j = http.get_json("https://rest.uniprot.org/uniprotkb/search", {
        "query": q, "size": n, "format": "json",
        "fields": "accession,protein_name,gene_names,organism_name,length"})
    out = []
    for r in (j or {}).get("results", []):
        pn = (((r.get("proteinDescription") or {}).get("recommendedName") or {}).get("fullName") or {}).get("value", "")
        genes = ", ".join(g.get("geneName", {}).get("value", "") for g in r.get("genes", []) if g.get("geneName"))
        out.append({"id": r.get("primaryAccession"), "name": f"{pn} ({genes})",
                    "details": f"{(r.get('organism') or {}).get('scientificName', '')}; {(r.get('sequence') or {}).get('length', '')} aa",
                    "url": f"https://www.uniprot.org/uniprotkb/{r.get('primaryAccession')}"})
    return out


def alphafold(q, n, keys):
    j = http.get_json(f"https://alphafold.ebi.ac.uk/api/prediction/{quote(q.strip())}")
    out = []
    for r in (j or [])[:n]:
        out.append({"id": r.get("entryId"), "name": r.get("uniprotDescription", ""),
                    "details": f"{r.get('organismScientificName', '')}; model v{r.get('latestVersion', '')}",
                    "url": f"https://alphafold.ebi.ac.uk/entry/{r.get('uniprotAccession')}"})
    return out


def pdb(q, n, keys):
    j = http.get_json("https://www.ebi.ac.uk/pdbe/search/pdb/select", {
        "q": q, "wt": "json", "rows": n, "fl": "pdb_id,title,experimental_method,resolution,organism_scientific_name"})
    out = []
    seen = set()
    for d in ((j or {}).get("response") or {}).get("docs", []):
        pid = d.get("pdb_id")
        if pid in seen:
            continue
        seen.add(pid)
        out.append({"id": pid, "name": d.get("title", ""),
                    "details": f"{', '.join(d.get('experimental_method', []) or [])}; resolution {d.get('resolution', '')}",
                    "url": f"https://www.ebi.ac.uk/pdbe/entry/pdb/{pid}"})
    return out


def pubchem(q, n, keys):
    j = http.get_json(f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/{quote(q)}/property/"
                      "MolecularFormula,MolecularWeight,IUPACName,CanonicalSMILES/JSON")
    out = []
    for p in ((j or {}).get("PropertyTable") or {}).get("Properties", [])[:n]:
        out.append({"id": f"CID {p.get('CID')}", "name": p.get("IUPACName", ""),
                    "details": f"{p.get('MolecularFormula', '')}; MW {p.get('MolecularWeight', '')}; "
                               f"SMILES {p.get('CanonicalSMILES') or p.get('ConnectivitySMILES', '')}",
                    "url": f"https://pubchem.ncbi.nlm.nih.gov/compound/{p.get('CID')}"})
    return out


def chembl(q, n, keys):
    j = http.get_json("https://www.ebi.ac.uk/chembl/api/data/molecule/search.json", {"q": q, "limit": n})
    out = []
    for m in (j or {}).get("molecules", []):
        props = m.get("molecule_properties") or {}
        out.append({"id": m.get("molecule_chembl_id"), "name": m.get("pref_name") or "",
                    "details": f"max phase {m.get('max_phase')}; MW {props.get('full_mwt', '')}",
                    "url": f"https://www.ebi.ac.uk/chembl/compound_report_card/{m.get('molecule_chembl_id')}/"})
    return out


def string_db(q, n, keys):
    ids = "%0d".join(x.strip() for x in q.replace(",", " ").split())
    j = http.get_json(f"https://string-db.org/api/json/network?identifiers={ids}&species={keys.get('species', 9606)}")
    out = []
    for e in (j or [])[: n * 3]:
        out.append({"id": f"{e.get('preferredName_A')}–{e.get('preferredName_B')}",
                    "name": "interaction", "details": f"combined score {e.get('score')}",
                    "url": f"https://string-db.org/network/{e.get('stringId_A')}"})
    return out


def reactome(q, n, keys):
    j = http.get_json("https://reactome.org/ContentService/search/query",
                      {"query": q, "species": "Homo sapiens", "types": "Pathway", "cluster": "true"})
    out = []
    for g in (j or {}).get("results", []):
        for e in g.get("entries", [])[:n]:
            out.append({"id": e.get("stId"), "name": e.get("name", "").replace("<span class=\"highlighting\" >", "").replace("</span>", ""),
                        "details": ", ".join(e.get("species", []) or []),
                        "url": f"https://reactome.org/content/detail/{e.get('stId')}"})
    return out[:n]


def lens_patents(q, n, keys):
    tok = keys.get("lens_token")
    if not tok:
        raise RuntimeError("Patent search needs a free Lens.org API token (Settings & Security). "
                           "You can also open Espacenet or Google Patents from the buttons.")
    j = http.post_json("https://api.lens.org/patent/search", {"query": q, "size": n,
                       "include": ["lens_id", "biblio.invention_title", "jurisdiction", "date_published", "doc_number"]},
                       headers={"Authorization": f"Bearer {tok}"})
    out = []
    for d in (j or {}).get("data", []):
        titles = ((d.get("biblio") or {}).get("invention_title") or [{}])
        out.append({"id": f"{d.get('jurisdiction', '')}{d.get('doc_number', '')}", "name": titles[0].get("text", ""),
                    "details": f"published {d.get('date_published', '')}",
                    "url": f"https://www.lens.org/lens/patent/{d.get('lens_id')}"})
    return out


DATABASES = {
    "UniProt (proteins)": uniprot, "NCBI Gene": ncbi_gene, "PDB (structures)": pdb,
    "AlphaFold DB (UniProt accession)": alphafold, "Reactome (pathways)": reactome,
    "STRING (interactions; gene symbols)": string_db, "ClinVar (variants)": clinvar, "GEO (datasets)": geo,
    "PubChem (compound name)": pubchem, "ChEMBL (molecules)": chembl, "Patents (Lens.org)": lens_patents,
}

BROWSER_LINKS = {
    "Espacenet": "https://worldwide.espacenet.com/patent/search?q={q}",
    "Google Patents": "https://patents.google.com/?q={q}",
    "WIPO PATENTSCOPE": "https://patentscope.wipo.int/search/en/result.jsf?query={q}",
    "Google Scholar": "https://scholar.google.com/scholar?q={q}",
    "ResearchGate": "https://www.researchgate.net/search?q={q}",
}


def lookup(db, q, n=10, keys=None):
    return DATABASES[db](q, n, keys or {})
