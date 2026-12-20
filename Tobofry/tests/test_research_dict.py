"""Research dictionary: builder readers for every source format, and the checker/dictionary using the result."""
import gzip
import importlib.util
import io
import shutil
import sqlite3
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("brd", ROOT / "tools" / "build_research_dict.py")
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)

LRAGR = """E0000001|ferroptosis|noun|count(thr_sing)|ferroptosis|ferroptosis|
E0000001|ferroptoses|noun|count(thr_plur)|ferroptosis|ferroptosis|
E0000002|haemagglutinin|noun|count(thr_sing)|haemagglutinin|haemagglutinin|
E0000003|osteoprotegerin|noun|uncount(thr_sing)|osteoprotegerin|osteoprotegerin|
"""
MESH_DESC = """<?xml version="1.0"?><DescriptorRecordSet>
<DescriptorRecord><DescriptorUI>D1</DescriptorUI><DescriptorName><String>Cell Death</String></DescriptorName>
<TreeNumberList><TreeNumber>G04.146</TreeNumber></TreeNumberList><ConceptList><Concept PreferredConceptYN="Y">
<ScopeNote>The termination of the cell's ability to carry out vital functions.</ScopeNote>
<TermList><Term><String>Cell Death</String></Term></TermList></Concept></ConceptList></DescriptorRecord>
<DescriptorRecord><DescriptorUI>D2</DescriptorUI><DescriptorName><String>Ferroptosis</String></DescriptorName>
<TreeNumberList><TreeNumber>G04.146.500</TreeNumber></TreeNumberList><ConceptList><Concept PreferredConceptYN="Y">
<ScopeNote>A form of regulated cell death driven by iron-dependent lipid peroxidation.</ScopeNote>
<TermList><Term><String>Ferroptosis</String></Term><Term><String>Ferroptotic Cell Death</String></Term></TermList>
</Concept></ConceptList></DescriptorRecord></DescriptorRecordSet>"""
MESH_SUPP = """<?xml version="1.0"?><SupplementalRecordSet><SupplementalRecord><SupplementalRecordUI>C1</SupplementalRecordUI>
<SupplementalRecordName><String>erastin</String></SupplementalRecordName><ConceptList><Concept PreferredConceptYN="Y">
<TermList><Term><String>erastin</String></Term></TermList></Concept></ConceptList></SupplementalRecord></SupplementalRecordSet>"""
OBO = """format-version: 1.2
data-version: releases/2026-11-01

[Term]
id: GO:0009579
name: thylakoid
def: "A membrane-bounded compartment or sac in a chloroplast, cyanobacterium or alga." [GOC:x]
synonym: "photosynthetic membrane" RELATED []
is_a: GO:0043231

[Term]
id: GO:0043231
name: intracellular membrane-bounded organelle
def: "Organized structure bounded by a membrane." []

[Term]
id: GO:0000001
name: old term
is_obsolete: true

[Typedef]
id: part_of
name: part of
"""
NAMES = ("7955\t|\tDanio rerio\t|\t\t|\tscientific name\t|\n7955\t|\tzebrafish\t|\t\t|\tgenbank common name\t|\n"
         "1\t|\tuncultured bacterium 12\t|\t\t|\tscientific name\t|\n5\t|\tTeh\t|\t\t|\tscientific name\t|\n")
OALEX = [{"display_name": "Physics", "description": "natural science", "level": 0, "ancestors": [], "related_concepts": []},
         {"display_name": "Magnetohydrodynamics", "description": "study of electrically conducting fluids", "level": 1,
          "ancestors": [{"display_name": "Physics", "level": 0}], "related_concepts": [{"display_name": "Plasma"}]}]


@pytest.fixture()
def built(tmp_path):
    db = tmp_path / "rd.db"
    out = B.Out(db)
    (tmp_path / "LRAGR").write_text(LRAGR)
    B.lexicon_parse(out, tmp_path / "LRAGR")
    with gzip.open(tmp_path / "desc.gz", "wt") as f:
        f.write(MESH_DESC)
    B.mesh_desc_parse(out, tmp_path / "desc.gz")
    (tmp_path / "supp.xml").write_text(MESH_SUPP)
    B.mesh_supp_parse(out, tmp_path / "supp.xml")
    (tmp_path / "go.obo").write_text(OBO)
    assert B.obo_parse(out, tmp_path / "go.obo", "Gene Ontology") == "releases/2026-11-01"
    B.taxonomy_parse(out, io.BytesIO(NAMES.encode()))
    store = []
    B.openalex_add(out, OALEX, store)
    B.openalex_write(out, store)
    out.source("test", "CC0", "1", "", 0, 0)
    out.close()
    from tobofry.services import research_dict as RD
    RD.OVERRIDE = str(db)
    RD.reset()
    from tobofry.services import language as L
    L._affix_known.cache_clear()
    yield db
    RD.OVERRIDE = None
    RD.reset()
    L._affix_known.cache_clear()


def test_builder_tables(built):
    d = sqlite3.connect(built)
    words = dict(d.execute("SELECT w, src FROM words"))
    assert words["ferroptoses"] == B.LEX and words["erastin"] == B.MESH and words["thylakoid"] == B.ONTO
    assert words["zebrafish"] == B.TAXO and "uncultured" not in words and words["magnetohydrodynamics"] == B.OALEX
    assert words["ferroptosis"] == B.LEX | B.MESH
    names = [r[0] for r in d.execute("SELECT name FROM terms")]
    assert "old term" not in names and "Ferroptosis" in names
    fe = d.execute("SELECT def, syn, broader FROM terms WHERE t='ferroptosis'").fetchone()
    assert "iron-dependent" in fe[0] and "Ferroptotic Cell Death" in fe[1] and "Cell Death" in fe[2]
    cd = d.execute("SELECT narrower FROM terms WHERE t='cell death'").fetchone()
    assert "Ferroptosis" in cd[0]
    ph = d.execute("SELECT narrower FROM terms WHERE t='physics'").fetchone()
    assert "Magnetohydrodynamics" in ph[0]


def test_checker_and_dictionary_use_it(built):
    from tobofry.services import language as L
    text = "Erastin induced ferroptoses in zebrafish; magnetohydrodynamics was modelled. Teh cells died."
    flagged = {text[i.start:i.end] for i in L.Checker().check([text]) if i.category == "Spelling"}
    assert not flagged & {"Erastin", "ferroptoses", "zebrafish", "magnetohydrodynamics"}
    assert "Teh" in flagged       # an organism name that is also a typo for a common word is still pointed out
    d = L.lookup("thylakoid")
    assert any("chloroplast" in s["definition"] and s.get("source") == "Gene Ontology" for s in d["senses"])
    assert "photosynthetic membrane" in d["synonyms"]
    d = L.lookup("ferroptosis")
    assert "Cell Death" in d["broader"]
    from tobofry.services import research_dict as RD
    assert "test" in RD.credits_text()


def test_no_dictionary_file_is_fine(monkeypatch, tmp_path):
    from tobofry.services import research_dict as RD
    monkeypatch.setattr(RD, "packed_file", lambda: tmp_path / "missing.db.gz")
    RD.reset()
    assert not RD.available() and RD.lookup("x") == () and not RD.has_word("ferroptosis")
    assert "not included" in RD.credits_text()
    RD.reset()


def test_packed_file_unpacks_once(monkeypatch, tmp_path, built):
    from tobofry.services import research_dict as RD
    packed = tmp_path / "research_dict.db.gz"
    with open(built, "rb") as f, gzip.open(packed, "wb") as g:
        shutil.copyfileobj(f, g)
    RD.OVERRIDE = None
    monkeypatch.setattr(RD, "packed_file", lambda: packed)
    RD.reset()
    assert RD.has_word("thylakoid")
    RD.reset()


def test_word_building_rules():
    from tobofry.services import language as L
    for w in ("upregulated", "cocultured", "ferroptotic", "peroxidation", "teratogenicity", "nonsignificant",
              "photodegradation", "immunomodulatory"):
        assert L.Checker().known(w), w
    for w in ("dissapear", "occured", "seperate", "recieve"):
        assert not L.Checker().known(w), w
