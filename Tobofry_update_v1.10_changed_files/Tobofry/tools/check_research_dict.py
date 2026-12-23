"""Quick check of the built research dictionary (run on the build machine after building it)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tobofry.services import language as L, research_dict as RD  # noqa: E402

if not RD.available():
    print("No research dictionary in this build - the built-in word lists are used.")
    sys.exit(0)
for s in RD.sources():
    print(f"{s['name']}: {s['words']:,} words, {s['terms']:,} terms ({s['version']})")
good = ["ferroptosis", "thylakoid", "claudin", "osteoprotegerin", "neuraminidase", "zebrafish", "arabidopsis",
        "magnetohydrodynamics", "perovskite", "heterojunction", "hydroxyapatite", "phycocyanin"]
bad = ["occured", "recieve", "seperate", "definately", "enviroment", "resluts", "accomodate", "untill"]
c = L.Checker()
miss = [w for w in good if not c.known(w)]
leak = [w for w in bad if c.known(w)]
print("Known science words:", len(good) - len(miss), "of", len(good), ("- missing: " + ", ".join(miss)) if miss else "")
print("Typos still caught:", len(bad) - len(leak), "of", len(bad), ("- accepted: " + ", ".join(leak)) if leak else "")
d = L.lookup("thylakoid")
print("Definition of thylakoid:", next((s["definition"] for s in d["senses"] if s.get("source")), "(none)"))
if leak:
    print("::warning::The research dictionary accepts common typos: " + ", ".join(leak))
