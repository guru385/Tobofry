"""Built-in, fully offline language editing: grammar, spelling, style, readability, paraphrasing,
dictionary, synonyms and antonyms. No internet, no AI needed.

Data: WordNet 3.0 (Princeton University, via NLTK) and the pyspellchecker English word list, both bundled.
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path


def _data_dir() -> Path:
    base = getattr(sys, "_MEIPASS", None)
    return (Path(base) / "tobofry" / "data") if base else Path(__file__).resolve().parents[1] / "data"


_WN_LOCK = __import__("threading").Lock()


def wordnet():
    with _WN_LOCK:
        return _wordnet()


def preload():
    """Warm up the dictionary and word lists in a background thread (call once at start-up)."""
    import threading

    def go():
        try:
            _words_data()
            _speller()
            _speller1()
            wordnet()
        except Exception:  # noqa: BLE001
            pass
    threading.Thread(target=go, daemon=True).start()


@lru_cache(maxsize=1)
def _wordnet():
    """WordNet, unpacked once into the user folder (reading it straight from the zip is ~8x slower)."""
    import zipfile

    import nltk
    from nltk.corpus.reader import wordnet as _W
    _W.WordNetCorpusReader.map_wn = lambda self, version="wordnet": None   # we load WordNet 3.0 itself: no mapping
    src = _data_dir() / "nltk_data" / "corpora" / "wordnet.zip"
    root = None
    try:
        from .. import config
        root = config.app_dir() / "cache" / "nltk_data"
        target = root / "corpora" / "wordnet"
        stamp = target / ".size"
        size = str(src.stat().st_size)
        if not (stamp.exists() and stamp.read_text() == size):
            (root / "corpora").mkdir(parents=True, exist_ok=True)
            zipfile.ZipFile(src).extractall(root / "corpora")
            stamp.write_text(size)
    except Exception:  # noqa: BLE001 - fall back to the bundled zip
        root = None
    for p in ([str(root)] if root else []) + [str(_data_dir() / "nltk_data")]:
        if p not in nltk.data.path:
            nltk.data.path.insert(0, p) if p == str(root) else nltk.data.path.append(p)
    from nltk.corpus import wordnet as wn
    wn.ensure_loaded()
    return wn


@lru_cache(maxsize=1)
def _speller():
    from spellchecker import SpellChecker
    return SpellChecker(language="en", distance=2)


@lru_cache(maxsize=1)
def _speller1():
    from spellchecker import SpellChecker
    return SpellChecker(language="en", distance=1)


@lru_cache(maxsize=1)
def _words_data() -> dict:
    """WordNet lemma names and irregular forms, pre-extracted (loads in milliseconds)."""
    import gzip
    import json
    p = _data_dir() / "wn_words.json.gz"
    if p.exists():
        with gzip.open(p, "rt", encoding="utf-8") as f:
            d = json.load(f)
        return {"lemmas": frozenset(d["lemmas"]), "exc": d["exc"]}
    wn = wordnet()
    return {"lemmas": frozenset(w.lower() for w in wn.all_lemma_names() if "_" not in w),
            "exc": {k: v for pos in "nvar" for k, v in wn._exception_map[pos].items()}}


def _wn_words() -> frozenset:
    return _words_data()["lemmas"]


_SUFFIXES = (("ies", "y"), ("ves", "f"), ("ves", "fe"), ("ses", "s"), ("xes", "x"), ("zes", "z"), ("ches", "ch"),
             ("shes", "sh"), ("men", "man"), ("s", ""), ("es", "e"), ("es", ""), ("ed", "e"), ("ed", ""), ("ied", "y"),
             ("ing", "e"), ("ing", ""), ("er", ""), ("er", "e"), ("est", ""), ("est", "e"), ("ier", "y"), ("iest", "y"),
             ("ly", ""), ("ily", "y"))


def morph_known(w: str) -> bool:
    """Fast stand-in for WordNet's morphy(): is w an inflected form of a dictionary word?"""
    d = _words_data()
    if w in d["exc"]:
        return True
    lem = d["lemmas"]
    for suf, rep in _SUFFIXES:
        if w.endswith(suf) and len(w) > len(suf) + 1:
            base = w[: -len(suf)] + rep
            if base in lem:
                return True
            if suf in ("ed", "ing", "er", "est") and len(base) > 2 and base[-1] == base[-2] and base[:-1] in lem:
                return True    # stopped -> stop, running -> run
    return False


@lru_cache(maxsize=50000)
def spell_candidates(w: str) -> tuple:
    """Likely corrections, most common first. Edit distance 1 always; distance 2 only for short words
    (distance 2 on long words is very slow and rarely right)."""
    w = w.lower()
    c = set(_speller1().candidates(w) or ())
    if (not c - {w}) and len(w) <= 9:
        c = set(_speller().candidates(w) or ())
    c.discard(w)
    sp = _speller1()
    return tuple(sorted(c, key=lambda x: -sp.word_usage_frequency(x)))


def word_freq(w: str) -> float:
    return _speller1().word_usage_frequency(w)


# ======================================================================= dictionary
POS = {"n": "noun", "v": "verb", "a": "adjective", "s": "adjective", "r": "adverb"}


def lookup(word: str) -> dict:
    """Definitions, examples, synonyms, antonyms, broader/narrower terms and related forms (WordNet)."""
    wn = wordnet()
    w = word.strip().lower().replace(" ", "_")
    senses, syn, ant, broader, narrower, related = [], [], [], [], [], []
    for s in wn.synsets(w):
        lem = [l.name().replace("_", " ") for l in s.lemmas()]
        senses.append({"pos": POS.get(s.pos(), s.pos()), "definition": s.definition(), "examples": s.examples()[:2],
                       "synonyms": [x for x in lem if x.lower() != word.lower()]})
        syn += [x for x in lem if x.lower() != word.lower()]
        for l in s.lemmas():
            ant += [a.name().replace("_", " ") for a in l.antonyms()]
            related += [d.name().replace("_", " ") for d in l.derivationally_related_forms()]
        for sim in s.similar_tos():
            syn += [l.name().replace("_", " ") for l in sim.lemmas()]
            for l in sim.lemmas():
                ant += [a.name().replace("_", " ") for a in l.antonyms()]
        broader += [l.name().replace("_", " ") for h in s.hypernyms() for l in h.lemmas()]
        narrower += [l.name().replace("_", " ") for h in s.hyponyms()[:8] for l in h.lemmas()]
    if not ant:   # indirect antonyms through similar adjectives
        for s in wn.synsets(w, pos="a"):
            for sim in s.similar_tos():
                for l in sim.lemmas():
                    ant += [a.name().replace("_", " ") for a in l.antonyms()]

    try:
        from . import research_dict as RD
        entries = RD.lookup(word.strip())
    except Exception:  # noqa: BLE001
        entries = ()
    for e in entries:
        if e["definition"] or e["synonyms"]:
            senses.append({"pos": "research term", "definition": e["definition"] or "(no definition in " +
                           e["source"] + ")", "examples": [], "synonyms": e["synonyms"][:8], "source": e["source"]})
        syn += e["synonyms"]
        broader += e["broader"]
        narrower += e["narrower"]

    def uniq(xs):
        return list(dict.fromkeys(x for x in xs if x.lower() != word.lower()))
    return {"word": word, "base": wn.morphy(w) or w, "senses": senses, "synonyms": uniq(syn)[:40],
            "antonyms": uniq(ant)[:20], "broader": uniq(broader)[:20], "narrower": uniq(narrower)[:30],
            "related": uniq(related)[:20]}


def synonyms(word: str, pos: str | None = None, limit=12) -> list[str]:
    wn = wordnet()
    out = []
    for s in wn.synsets(word.lower(), pos=pos):
        for l in s.lemmas():
            n = l.name().replace("_", " ")
            if n.lower() != word.lower() and n not in out:
                out.append(n)
    return out[:limit]


# ======================================================================= text model
@dataclass
class Issue:
    para: int            # paragraph index
    start: int           # character offsets inside the paragraph
    end: int
    category: str
    message: str
    replacements: list = field(default_factory=list)
    rule: str = ""
    status: str = "open"   # open | approved | rejected | edited
    chosen: str = ""       # the replacement the user approved or typed

    @property
    def key(self):
        return (self.para, self.start, self.end, self.rule)


SENT_RX = re.compile(r"[^.!?]+(?:[.!?]+(?=\s|$)|$)")


def sentences(text: str) -> list[tuple[int, int]]:
    """(start, end) of each sentence, avoiding splits after common abbreviations and decimals."""
    out, start = [], 0
    for m in re.finditer(r"[.!?]+(?=\s+[A-Z(\[]|\s*$)", text):
        before = text[max(0, m.start() - 6):m.start()]
        if re.search(r"(\b(?:e\.g|i\.e|et al|Fig|Figs|Eq|Ref|vs|approx|ca|No|Dr|Prof|St|Mr|Ms|Mrs)|\b[A-Z])$", before):
            continue
        out.append((start, m.end()))
        start = m.end()
        while start < len(text) and text[start] == " ":
            start += 1
    if start < len(text) and text[start:].strip():
        out.append((start, len(text)))
    return out


# ======================================================================= rule data
WORDY = {
    "in order to": "to", "due to the fact that": "because", "owing to the fact that": "because",
    "in spite of the fact that": "although", "despite the fact that": "although", "at this point in time": "now",
    "at the present time": "currently", "in the event that": "if", "for the purpose of": "for",
    "with regard to": "regarding", "with respect to": "regarding", "in relation to": "about",
    "a large number of": "many", "a majority of": "most", "a small number of": "a few", "the majority of": "most",
    "in the absence of": "without", "is able to": "can", "are able to": "can", "has the ability to": "can",
    "it is important to note that": "", "it should be noted that": "", "it is worth noting that": "",
    "it is interesting to note that": "", "in the case of": "for", "on the basis of": "based on",
    "prior to": "before", "subsequent to": "after", "in close proximity to": "near", "a total of": "",
    "in addition to": "besides", "make a decision": "decide", "make an assumption": "assume",
    "perform an analysis of": "analyse", "conduct an investigation of": "investigate", "give rise to": "cause",
    "has been shown to be": "is", "in a similar manner": "similarly", "in an attempt to": "to",
    "plays an important role in": "is important in", "plays a key role in": "is key to", "as a result of": "because of",
    "for the reason that": "because", "until such time as": "until", "in terms of": "in", "was found to be": "was",
    "were found to be": "were", "it was observed that": "", "it can be seen that": "", "a number of": "several",
    "on a daily basis": "daily", "on a regular basis": "regularly", "in the near future": "soon",
    "is indicative of": "indicates", "are indicative of": "indicate", "take into consideration": "consider",
    "with the exception of": "except", "in view of the fact that": "because", "the question as to whether": "whether",
    "whether or not": "whether", "each and every": "every", "first and foremost": "first",
}
REDUNDANT = {
    "past history": "history", "future plans": "plans", "end result": "result", "final outcome": "outcome",
    "basic fundamentals": "fundamentals", "completely eliminate": "eliminate", "absolutely essential": "essential",
    "close proximity": "proximity", "each individual": "each", "new innovation": "innovation",
    "advance planning": "planning", "collaborate together": "collaborate", "combine together": "combine",
    "repeat again": "repeat", "revert back": "revert", "unexpected surprise": "surprise", "true facts": "facts",
    "mutual cooperation": "cooperation", "sum total": "total", "very unique": "unique", "most optimal": "optimal",
    "exactly identical": "identical", "currently ongoing": "ongoing", "still remains": "remains",
}
INFORMAL = {
    "a lot of": "many / much", "lots of": "many / much", "really": "", "very": "", "pretty": "fairly",
    "huge": "large", "big": "large", "thing": "(be specific)", "things": "(be specific)", "get": "obtain",
    "got": "obtained", "kind of": "somewhat", "sort of": "somewhat", "basically": "", "actually": "",
    "obviously": "", "clearly": "", "nowadays": "currently", "so-called": "", "etc.": "and so on (or list all)",
}
CONTRACTIONS = {"don't": "do not", "doesn't": "does not", "didn't": "did not", "can't": "cannot",
                "won't": "will not", "isn't": "is not", "aren't": "are not", "wasn't": "was not",
                "weren't": "were not", "it's": "it is", "that's": "that is", "there's": "there is",
                "we're": "we are", "they're": "they are", "couldn't": "could not", "shouldn't": "should not",
                "wouldn't": "would not", "haven't": "have not", "hasn't": "has not", "let's": "let us"}
NOMINAL = {"carried out an evaluation of": "evaluated", "made a comparison of": "compared",
           "performed a comparison": "compared", "provide an explanation": "explain", "reach a conclusion": "conclude",
           "carried out an analysis of": "analysed", "gave a description of": "described", "had an effect on": "affected",
           "have an effect on": "affect", "is in agreement with": "agrees with", "are in agreement with": "agree with",
           "came to the conclusion": "concluded", "showed an increase": "increased", "showed a decrease": "decreased"}
CONFUSED = {"effect on": None, "affect on": "effect on", "data is": "data are", "data was": "data were",
            "criteria is": "criteria are", "phenomena is": "phenomena are", "less samples": "fewer samples",
            "less patients": "fewer patients", "less participants": "fewer participants", "amount of patients":
            "number of patients", "amount of samples": "number of samples", "compared to": "compared with",
            "different than": "different from", "based off": "based on", "comprised of": "composed of",
            "irregardless": "regardless", "inspite": "in spite", "alot": "a lot", "upto": "up to"}
IRREGULAR_PP = set("""been born bought brought built caught chosen come cut done drawn driven eaten fallen felt found
given gone grown heard held hidden kept known laid led left lent let lost made meant met paid put read run said
seen sent set shown shut sold spent split spread stood struck taken taught thought told understood undertaken
won worn written""".split())
TRANSITIONS = {"However,": ["In contrast,", "Nevertheless,", "Conversely,"],
               "Moreover,": ["Furthermore,", "In addition,", "Additionally,"],
               "Furthermore,": ["Moreover,", "In addition,", "Additionally,"],
               "In addition,": ["Furthermore,", "Moreover,", "Also,"], "Therefore,": ["Thus,", "Consequently,", "Hence,"],
               "Thus,": ["Therefore,", "Consequently,", "Accordingly,"], "Consequently,": ["Therefore,", "As a result,"],
               "In conclusion,": ["Overall,", "In summary,", "Taken together,"], "Overall,": ["In summary,", "Taken together,"],
               "Similarly,": ["Likewise,", "In the same way,"], "For example,": ["For instance,", "As an example,"]}
UK_US = [(r"\b(\w+)isation", r"\1ization"), (r"\b(\w+)ise(d|s)?\b", r"\1ize\2"), (r"\b(\w+)yse(d|s)?\b", r"\1yze\2"),
         (r"\b(colo|behavio|favo|hono|labo|neighbo|tumo|humo|vigo|rigo)ur(s|ed|al)?\b", r"\1r\2"),
         (r"\b(cent|met|fib|lit|theat)re(s)?\b", r"\1er\2"), (r"\b(analog|catalog|dialog)ue(s)?\b", r"\1\2"),
         (r"\b(model|label|travel|cancel|signal|channel|level)l(ed|ing)\b", r"\1\2"), (r"\boestrogen\b", "estrogen"),
         (r"\b(haem|anaem|leukaem|paed|orthopaed|faec|oesoph)", lambda m: m.group(1).replace("ae", "e").replace("oe", "e"))]
UK_EXCEPT = {"rise", "rised", "otherwise", "likewise", "wise", "advise", "advised", "devise", "devised", "revise",
             "revised", "supervise", "supervised", "exercise", "exercised", "promise", "promised", "precise", "concise",
             "expertise", "comprise", "comprised", "surprise", "surprised", "enterprise", "compromise", "premise",
             "franchise", "merchandise", "televise", "improvise", "despise", "chemise", "noise", "poise", "raise",
             "raised", "praise", "praised", "arise", "arised", "paradise", "disguise", "cruise", "bruise", "cerise",
             "anise", "excise", "incise", "incised", "circumcise", "demise", "guise", "treatise", "rise", "sunrise",
             "clockwise", "lengthwise", "stepwise", "pairwise", "pointwise", "noise"}
VAGUE_HEDGES = ["may possibly", "might possibly", "could potentially", "it seems that", "it appears that",
                "somewhat", "to some extent", "in some cases", "rather"]

WORD_RX = re.compile(r"[A-Za-z][A-Za-z'\-]*")


def _replace_rx(pattern):
    return re.compile(r"(?<![\w-])" + re.escape(pattern) + r"(?![\w-])", re.I)


def _match_case(src, rep):
    if not rep:
        return rep
    if src[:1].isupper():
        return rep[:1].upper() + rep[1:]
    return rep


SCIENCE_WORDS = set("""
biofilm biofilms microbiome microbiota metagenome metagenomic metagenomics transcriptome transcriptomic
transcriptomics proteome proteomic proteomics metabolome metabolomic metabolomics genomic genomics epigenetic
epigenetics phenotypic genotypic genotyping phylogenetic phylogeny phylogenomic in vitro in vivo ex vivo in silico
assay assays immunoassay elisa western blot blotting qpcr rt-qpcr pcr amplicon amplicons primer primers plasmid
plasmids knockout knockdown mutant mutants wildtype wild-type isogenic transfection transfected transduced lentiviral
adenoviral crispr cas9 sgrna mrna mirna mirnas lncrna sirna shrna rna dna cdna gdna nucleotide nucleotides
oligonucleotide oligonucleotides kinase kinases phosphatase phosphorylation dephosphorylation ubiquitination
acetylation methylation deacetylase cytokine cytokines chemokine chemokines interleukin interleukins macrophage
macrophages neutrophil neutrophils lymphocyte lymphocytes monocyte monocytes keratinocyte keratinocytes fibroblast
fibroblasts hepatocyte hepatocytes cardiomyocyte cardiomyocytes organoid organoids spheroid spheroids apoptosis
apoptotic necrosis necrotic autophagy ferroptosis pyroptosis inflammasome antimicrobial antimicrobials antibiotic
antibiotics antifungal antiviral antibacterial bactericidal bacteriostatic pathogen pathogens pathogenic
pathogenicity virulence quorum siderophore siderophores efflux exopolysaccharide exopolysaccharides planktonic
sessile mic mbc mbec cfu cfus colony-forming biomass pseudomonas aeruginosa staphylococcus aureus escherichia
coli klebsiella pneumoniae acinetobacter baumannii candida albicans enterococcus faecalis faecium streptococcus
mycobacterium tuberculosis salmonella listeria monocytogenes bacillus subtilis clostridium clostridioides difficile
helicobacter pylori lactobacillus bifidobacterium nanoparticle nanoparticles nanomaterial nanomaterials hydrogel
hydrogels scaffold scaffolds biocompatible biocompatibility cytotoxic cytotoxicity hemolysis haemolysis
pharmacokinetic pharmacokinetics pharmacodynamic pharmacodynamics bioavailability excipient excipients
formulation formulations dose-dependent time-dependent dose-response pre-treatment post-treatment pretreatment
posttreatment preoperative postoperative perioperative intraoperative comorbidity comorbidities multivariable
multivariate univariate covariate covariates confounder confounders confounding stratified randomised randomized
double-blind placebo-controlled cohort cohorts case-control cross-sectional meta-analysis meta-analyses
heterogeneity subgroup subgroups sensitivity specificity auc roc kaplan-meier hazard odds logistic regression
anova ancova kruskal-wallis mann-whitney wilcoxon bonferroni tukey post-hoc posthoc chi-square chi-squared
spss stata matlab python rstudio graphpad prism imagej fiji microscopy micrograph micrographs fluorescence
fluorescent confocal immunofluorescence immunohistochemistry immunohistochemical histology histological
histopathology histopathological spectrophotometer spectrophotometric spectroscopy chromatography hplc lc-ms
mass-spectrometry ftir xrd sem tem dls zeta rheology rheological viscoelastic bioinformatics bioinformatic
in-house high-throughput workflow pipeline pipelines dataset datasets preprint preprints supplementary
""".split())
SCIENCE_WORDS |= set("""
claudin claudins occludin occludins enterocyte enterocytes colonocyte colonocytes hemagglutinin haemagglutinin
neuraminidase hydroxyapatite osteoprotegerin rankl peroxidation phytochrome phytochromes teratogenicity teratogenic
upregulated upregulation downregulated downregulation upregulate downregulate cocultured coculture cocultures
ferroptotic thylakoid thylakoids chloroplast chloroplasts phycocyanin phycobiliprotein cyanobacteria cyanobacterial
microalgae microalgal macroalgae diatom diatoms dinoflagellate dinoflagellates zooplankton phytoplankton zebrafish
medaka drosophila arabidopsis nematode nematodes rhizosphere endophyte endophytes endophytic mycorrhizal mycorrhiza
rhizobia rhizobium phyllosphere secretome exosome exosomes extracellular intracellular transmembrane periplasmic
cytosol cytosolic mitochondrion mitochondria mitochondrial lysosome lysosomes lysosomal endosome endosomes endosomal
peroxisome peroxisomes ribosome ribosomes ribosomal nucleolus centrosome cilium cilia flagellum flagella pilus pili
glycocalyx caspase caspases calpain cathepsin cathepsins metalloproteinase metalloproteinases mmp mmps integrin
integrins cadherin cadherins selectin selectins chemotaxis chemotactic angiogenesis angiogenic vasculogenesis
neurogenesis osteogenesis osteogenic chondrogenesis chondrogenic adipogenesis adipogenic myogenesis hematopoiesis
haematopoiesis erythropoiesis osteoblast osteoblasts osteoclast osteoclasts osteocyte osteocytes chondrocyte
chondrocytes adipocyte adipocytes podocyte podocytes astrocyte astrocytes microglia microglial oligodendrocyte
oligodendrocytes neuron neurons neuronal synapse synapses synaptic dendrite dendrites dendritic axon axons axonal
glia glial myelin myelination remyelination demyelination nociception nociceptive transcriptional
posttranscriptional posttranslational epitranscriptomic splicing spliceosome isoform isoforms paralog paralogs
ortholog orthologs orthologous homolog homologs homologous allele alleles allelic haplotype haplotypes
polymorphism polymorphisms snp snps indel indels exome exomes genome genomes heterozygous homozygous heterozygosity
codon codons anticodon promoter promoters enhancer enhancers chromatin nucleosome nucleosomes histone histones
telomere telomeres telomerase centromere euchromatin heterochromatin sequencing resequencing metabarcoding
barcoding nanopore illumina contig contigs scaffolding annotation annotations bioinformatically pangenome
microbiomes dysbiosis eubiosis probiotic probiotics prebiotic prebiotics synbiotic synbiotics postbiotic
postbiotics commensal commensals symbiont symbionts symbiotic mutualistic saprophytic biotrophic necrotrophic
virion virions capsid capsids bacteriophage bacteriophages phage phages prophage lysogenic lytic serotype serotypes
serovar serovars genotype genotypes phenotype phenotypes antigen antigens antigenic epitope epitopes immunogenic
immunogenicity adjuvant adjuvants seroconversion seroprevalence neutralising neutralizing immunoglobulin
immunoglobulins igg igm iga ige opsonization opsonisation phagocytosis phagocytic efferocytosis inflammaging
senescence senescent immunosenescence chemoresistance radioresistance radiosensitivity chemosensitivity xenograft
xenografts allograft allografts autograft biomarker biomarkers theranostic theranostics nanocarrier nanocarriers
liposome liposomes liposomal micelle micelles dendrimer dendrimers nanofiber nanofibers nanofibre nanofibres
electrospun electrospinning nanocomposite nanocomposites biopolymer biopolymers chitosan alginate gelatin collagen
fibronectin laminin hyaluronic hyaluronan polycaprolactone pcl plga pla peg pegylated pegylation biodegradable
biodegradation bioprinting bioink bioinks biofabrication osseointegration
polymerase polymerases ligase ligases nuclease nucleases endonuclease exonuclease helicase topoisomerase
transcriptase reductase oxidase oxidases dehydrogenase dehydrogenases transferase transferases hydrolase isomerase
synthase synthetase lipase lipases protease proteases peptidase amylase cellulase laccase peroxidase catalase
dismutase glutathione thioredoxin nadph nadh atp adp amp gtp camp cgmp ros rns lipoprotein lipoproteins
apolipoprotein triglyceride triglycerides phospholipid phospholipids sphingolipid sphingolipids ceramide ceramides
cholesterol eicosanoid eicosanoids prostaglandin prostaglandins leukotriene leukotrienes flavonoid flavonoids
polyphenol polyphenols phenolic phenolics terpenoid terpenoids alkaloid alkaloids saponin saponins tannin tannins
carotenoid carotenoids anthocyanin anthocyanins phytochemical phytochemicals metabolite metabolites
chromatographic spectrometric spectroscopic electrophoresis electrophoretic immunoblot immunoblotting
immunoprecipitation chip-seq rna-seq scrna-seq atac-seq crispri crispra qrt-pcr rt-pcr ddpcr flow-cytometry
cytometry cytometric facs microarray microarrays microfluidic microfluidics lab-on-a-chip biosensor biosensors
voltammetry voltammetric amperometric potentiometric impedimetric chronoamperometry electrocatalysis electrocatalyst
electrocatalysts photocatalysis photocatalyst photocatalysts photocatalytic heterojunction heterojunctions
perovskite perovskites graphene nanotube nanotubes fullerene fullerenes nanosheet nanosheets nanowire nanowires
quantum nanocrystal nanocrystals mxene mxenes zeolite zeolites mesoporous microporous macroporous porosity
crystallinity crystallite crystallites amorphous polycrystalline monocrystalline anisotropic anisotropy isotropic
dielectric dielectrics ferroelectric piezoelectric pyroelectric thermoelectric magnetoresistance spintronics
superconductor superconductors superconducting superconductivity semiconductor semiconductors bandgap optoelectronic
optoelectronics photovoltaic photovoltaics electroluminescence photoluminescence luminescent phosphorescence
plasmonic plasmonics metamaterial metamaterials photonic photonics lidar radar sonar interferometry interferometer
spectrometer spectrometers diffractometer magnetometer accelerometer gyroscope tribology tribological
hypervelocity aerodynamic aerodynamics hydrodynamic hydrodynamics magnetohydrodynamic thermodynamic thermodynamics
turbulence turbulent laminar viscous inviscid compressible incompressible reynolds nusselt prandtl mach
computational cfd fem finite-element meshing meshless discretization discretisation multiphysics
nonlinear nonlinearity eigenvalue eigenvalues eigenvector eigenvectors stochastic deterministic markovian bayesian
frequentist heteroscedasticity homoscedasticity multicollinearity autocorrelation autoregressive stationarity
bootstrapping overfitting underfitting regularization regularisation hyperparameter hyperparameters backpropagation
convolutional recurrent transformer transformers embedding embeddings tokenization tokenisation pretrained
pretraining finetuning fine-tuning dataset datasets preprocessing postprocessing denoising segmentation
classifier classifiers clustering unsupervised semi-supervised reinforcement explainability interpretability
blockchain cybersecurity cryptographic cryptography encryption middleware microservices scalability scalable
latency throughput bandwidth iot edge-computing geospatial geostatistical geostatistics remote-sensing landsat
sentinel ndvi lidar photogrammetry hydrogeology hydrological hydrology geomorphology geomorphological sedimentology
stratigraphy lithology petrology petrological mineralogy mineralogical geochemistry geochemical isotopic isotope
isotopes radiocarbon paleoclimate palaeoclimate holocene pleistocene anthropocene aquifer aquifers groundwater
evapotranspiration precipitation runoff watershed watersheds catchment catchments biodiversity ecosystem ecosystems
ecotoxicology ecotoxicological bioaccumulation biomagnification eutrophication microplastic microplastics
nanoplastics pollutant pollutants particulate particulates aerosol aerosols anthropogenic greenhouse decarbonization
decarbonisation biofuel biofuels bioethanol biodiesel biogas biochar pyrolysis gasification torrefaction
lignocellulosic lignocellulose hemicellulose lignin agronomic agronomy agroforestry agroecology agrochemical
agrochemicals pesticide pesticides herbicide herbicides fungicide fungicides insecticide insecticides
phytoremediation bioremediation biosorption adsorbent adsorbents adsorption desorption chemisorption physisorption
isotherm isotherms kinetics stoichiometry stoichiometric enantiomer enantiomers enantioselective chirality chiral
stereochemistry regioselective catalytic catalysis catalyst catalysts organocatalysis heterogeneous homogeneous
ligand ligands chelate chelating chelation coordination organometallic polymerization polymerisation copolymer
copolymers monomer monomers oligomer oligomers crosslinking crosslinked rheometer viscometry calorimetry calorimetric
thermogravimetric dsc tga nmr esr epr xps uv-vis raman ftir saxs waxs afm stm edx eds bet
epidemiology epidemiological seroepidemiology incidence prevalence morbidity mortality aetiology etiology
pathophysiology pathophysiological comorbid multimorbidity polypharmacy pharmacovigilance pharmacogenomics
pharmacogenetic nephrotoxicity hepatotoxicity cardiotoxicity neurotoxicity genotoxicity genotoxic mutagenic
mutagenicity carcinogenic carcinogenicity tumorigenesis tumourigenesis oncogenic oncogene oncogenes metastasis
metastatic metastases immunotherapy immunotherapies chemotherapy radiotherapy neoadjuvant adjuvant monoclonal
biosimilar biosimilars bioequivalence pharmacodynamics nanomedicine telemedicine telehealth mhealth ehealth
qualitative quantitative mixed-methods ethnographic ethnography phenomenological phenomenology thematic
psychometric psychometrics cronbach likert sociodemographic socioeconomic sociocultural stakeholder stakeholders
policymakers governance sustainability circularity econometric econometrics heterogeneous endogeneity
""".split())
BINOMIAL_END = re.compile(r"(a|us|um|is|ae|ii|i|ensis|oides|ica|icum|icus|ii|ium|es|ata|atus|osa|osus|alis|ale|ans|ens)$")


# ======================================================================= the checker
COMPOUND_ADJ = [r"debris free", r"high value", r"low cost", r"high cost", r"long term", r"short term", r"well known",
                r"real time", r"large scale", r"small scale", r"full scale", r"end of life", r"cost effective",
                r"time consuming", r"evidence based", r"peer reviewed", r"user friendly", r"eco friendly",
                r"high resolution", r"low resolution", r"high quality", r"low income", r"high income", r"middle income",
                r"state of the art", r"open access", r"multi drug resistant", r"drug resistant", r"well established",
                r"high risk", r"low risk", r"high speed", r"low earth orbit" r"(?!x)", r"zero waste", r"carbon neutral",
                r"single use", r"dose dependent", r"time dependent", r"cross sectional", r"double blind", r"placebo controlled",
                r"population based", r"hospital based", r"community based", r"web based", r"cloud based"]
COMPOUND_ADJ = [c for c in COMPOUND_ADJ if "(?!x)" not in c]
NOT_NOUN_AFTER = {"and", "or", "to", "of", "in", "on", "at", "for", "by", "with", "is", "are", "was", "were", "be", "been",
                  "the", "a", "an", "than", "as", "that", "which", "but", "if", "so", "when", "while", "it", "they"}


def _research_known(w, lw):
    """Words of the built-in research dictionary (all fields). Organism names alone are accepted only when they are
    not one letter away from a common word ('teh' is a genus, but in a paper it is a typo for 'the')."""
    try:
        from . import research_dict as RD
        src = RD.word_sources(lw)
    except Exception:  # noqa: BLE001
        return False
    if not src:
        return False
    if src & ~RD.TAXO:
        return True
    if w[:1].isupper() and len(lw) >= 4:
        return True
    cands = spell_candidates(lw)
    return not (cands and word_freq(cands[0]) > 1e-6)


SCI_PREFIXES = ("up", "down", "co", "pre", "post", "non", "anti", "re", "sub", "inter", "intra", "trans", "multi",
                "micro", "nano", "macro", "bio", "hyper", "hypo", "over", "under", "de", "dis", "mis", "semi",
                "pseudo", "poly", "mono", "auto", "cyto", "neuro", "immuno", "photo", "electro", "thermo", "hydro",
                "geo", "eco", "meta", "para", "peri", "endo", "exo", "extra", "ultra", "supra", "infra", "mid",
                "self", "cross", "counter", "pro", "phospho", "glyco", "lipo", "radio", "chemo", "magneto", "opto",
                "piezo", "hetero", "homo", "iso", "bi", "tri", "tetra", "penta", "hexa", "oligo", "mega", "giga",
                "kilo", "milli", "pico", "femto", "quasi", "post", "neo", "paleo", "proto", "cardio", "hepato",
                "nephro", "osteo", "myo", "angio", "vaso", "dermato", "gastro", "entero", "uro", "onco", "patho",
                "pharmaco", "toxico", "geno", "pheno", "trans")
SCI_SUFFIXES = (("otic", ("osis",)), ("otically", ("osis",)), ("ations", ("e", "ate", "ize", "ise", "")),
                ("ation", ("e", "ate", "ize", "ise", "")), ("icity", ("ic",)), ("ically", ("ic",)),
                ("ogenic", ("ogen", "ogenesis")), ("ogenicity", ("ogen", "ogenic")), ("ylated", ("ylation",)),
                ("ylation", ("yl", "ylate")), ("ized", ("ize", "")), ("ised", ("ise", "")), ("isation", ("ise", "ize")),
                ("ization", ("ize", "ise")), ("ness", ("",)), ("ally", ("al",)), ("ity", ("", "e")),
                ("ase", ("",)), ("ases", ("ase",)))


def _plain_known(lw):
    """Known without the slow 'nearby common word' test: dictionaries and inflections only."""
    if lw in SCIENCE_WORDS or not _speller1().unknown([lw]) or lw in _wn_words() or morph_known(lw):
        return True
    try:
        from . import research_dict as RD
        return bool(RD.word_sources(lw) & ~RD.TAXO)
    except Exception:  # noqa: BLE001
        return False


@lru_cache(maxsize=20000)
def _affix_known(lw, depth=0):
    """Scientific word-building: upregulated, cocultured, ferroptotic, peroxidation, teratogenicity, co-cultured."""
    if "-" in lw:
        parts = [p for p in lw.split("-") if p]
        return bool(parts) and all(len(p) <= 2 or p in SCI_PREFIXES or _plain_known(p) or _affix_known(p, depth + 1)
                                   for p in parts)
    if depth > 1 or len(lw) < 6:
        return False
    for pre in SCI_PREFIXES:
        rest = lw[len(pre):]
        if lw.startswith(pre) and len(rest) >= 4 and (_plain_known(rest) or _affix_known(rest, depth + 1)):
            return True
    for suf, bases in SCI_SUFFIXES:
        if lw.endswith(suf) and len(lw) - len(suf) >= 3:
            stem = lw[: -len(suf)]
            for b in bases:
                if _plain_known(stem + b):
                    return True
    return False


class Checker:
    def __init__(self, user_words=(), variety="auto", categories=None, long_sentence=35):
        self.user = {w.lower() for w in user_words}
        self.variety = variety            # auto | UK | US
        self.cats = categories            # None = all
        self.long = long_sentence
        self.doc_terms = set()

    def known(self, w: str) -> bool:
        lw = w.lower().strip("'")
        if not lw or lw in self.user or len(lw) <= 2 or lw in SCIENCE_WORDS or lw in self.doc_terms:
            return True
        if not _speller1().unknown([lw]):
            return True
        if lw in _wn_words():
            return True
        if _research_known(w, lw):
            return True
        if _affix_known(lw) and not [c for c in spell_candidates(lw) if word_freq(c) > 1e-6 and not lw.endswith(c)]:
            return True     # re+sluts is not a word: 'resluts' is a typo for 'results'

        # accept British/American variants of known words
        for rx, rep in UK_US:
            alt = re.sub(rx, rep, lw) if isinstance(rep, str) else re.sub(rx, rep, lw)
            if alt != lw and (alt in _wn_words() or not _speller1().unknown([alt])):
                return True
        # a common word one or two letters away is a much more likely reading (occured -> occurred)
        cands = spell_candidates(lw)
        if cands and word_freq(cands[0]) > 1e-6:
            return False
        # plurals and inflections of WordNet entries
        return morph_known(lw)

    def _want(self, cat):
        return self.cats is None or cat in self.cats

    def check(self, paras: list[str]) -> list[Issue]:
        issues = []
        # the reference list is left alone (author names, journal abbreviations, URLs)
        ref_at = next((i for i, t in enumerate(paras)
                       if re.match(r"^\s*(references|bibliography|literature cited|works cited)\s*$", t, re.I)), None)
        if ref_at is not None:
            paras = paras[:ref_at + 1] + [""] * (len(paras) - ref_at - 1)
        # unknown words used 3+ times with no close common word are treated as the paper's own terms
        from collections import Counter
        cnt = Counter(w.lower() for p in paras for w in WORD_RX.findall(p))
        sp = _speller1()
        self.doc_terms = {w for w, c in cnt.items() if c >= 3 and sp.unknown([w]) and not spell_candidates(w)}
        variety = self.variety
        if variety == "auto":
            variety = self._detect_variety(" ".join(paras))
        for pi, text in enumerate(paras):
            if not text.strip():
                continue
            issues += self._check_para(pi, text, variety)
        # one issue per span: keep the first (most specific rules run first)
        seen, out = [], []
        for it in sorted(issues, key=lambda i: (i.para, i.start, -(i.end - i.start))):
            if any(o.para == it.para and not (it.end <= o.start or it.start >= o.end) and o.category == it.category
                   for o in seen):
                continue
            seen.append(it)
            out.append(it)
        return out

    def _detect_variety(self, text):
        uk = len(re.findall(r"\b\w+(?:isation|ised|ises|ising|yse|ysed|our|tre)\b", text, re.I))
        us = len(re.findall(r"\b\w+(?:ization|ized|izes|izing|yze|yzed|or|ter)\b", text, re.I))
        uk = sum(1 for w in re.findall(r"\b\w+(?:ised|isation|ysed|our)\b", text.lower()) if w not in UK_EXCEPT)
        us = sum(1 for w in re.findall(r"\b\w+(?:ized|ization|yzed)\b", text.lower()))
        return "UK" if uk > us else ("US" if us > uk else "either")

    def _add(self, out, pi, s, e, cat, msg, reps, rule):
        if self._want(cat):
            out.append(Issue(pi, s, e, cat, msg, [r for r in reps if r is not None], rule))

    def _check_para(self, pi, t, variety):
        out = []
        # mask web addresses, DOIs and e-mail addresses (same length, so offsets stay valid)
        t = re.sub(r"(https?://\S+|www\.\S+|\bdoi:\s*\S+|\b10\.\d{4,9}/\S+|\S+@\S+\.\w+)",
                   lambda m: "\u2063" * len(m.group(0)), t)
        add = lambda s, e, cat, msg, reps=(), rule="": self._add(out, pi, s, e, cat, msg, list(reps), rule)  # noqa
        # --- mechanics
        for m in re.finditer(r"(?<=\S)  +(?=\S)", t):
            add(m.start(), m.end(), "Punctuation", "Extra space.", [" "], "double_space")
        for m in re.finditer(r"\s+([,.;:!?])(?!\d)", t):
            add(m.start(), m.end(), "Punctuation", "No space before punctuation.", [m.group(1)], "space_before_punct")
        for m in re.finditer(r"([,;:])(?=[A-Za-z])", t):
            add(m.start(), m.end(), "Punctuation", "Add a space after punctuation.", [m.group(1) + " "], "space_after")
        # a full stop with no space before the next sentence: "time.Its" (not e.g., URLs, file names, initials)
        for m in re.finditer(r"(?<![A-Za-z.])([a-z]{2,})\.([A-Z][a-z]{1,})\b", t):
            ctx = t[max(0, m.start() - 12): m.end() + 12]
            if re.search(r"https?:|www\.|@|\.(com|org|net|in|gov|edu|pdf|docx?)\b", ctx, re.I) or \
                    m.group(1) in ("al", "fig", "eq", "vs", "spp", "sp", "ca", "cf", "etc", "approx", "no"):
                continue
            a = m.start() + len(m.group(1))
            add(a, a + 1, "Punctuation", "Add a space after the full stop.", [". "], "space_after_stop")
        # hyphen in common compound adjectives before a noun: "debris free missions" -> "debris-free missions"
        for m in re.finditer(r"\b(" + "|".join(COMPOUND_ADJ) + r")\s+(?=([a-z][a-z-]+))", t, re.I):
            nxt = m.group(2).lower()
            if nxt in NOT_NOUN_AFTER:
                continue
            words = m.group(1)
            add(m.start(), m.start() + len(words), "Grammar",
                f"Join '{words}' with a hyphen when it describes the noun that follows.",
                [re.sub(r"\s+", "-", words)], "compound_hyphen")
        for m in re.finditer(r"(?<![\d.])\b(\d+(?:\.\d+)?)(mg|g|kg|ml|mL|L|µL|μL|µg|μg|ng|mm|cm|nm|µm|μm|m|h|min|s|°C|mM|µM|μM|nM|M|Hz|kDa|bp|kb|rpm)\b", t):
            add(m.start(), m.end(), "Numbers & units", "Put a space between a number and its unit.",
                [f"{m.group(1)} {m.group(2)}"], "unit_space")
        for m in re.finditer(r"\b(et al)(?!\.)\b", t):
            add(m.start(), m.end(), "Punctuation", "'et al.' needs a full stop.", ["et al."], "et_al")
        for m in re.finditer(r"\b(e\.g|i\.e)\.?(?!,)\s", t):
            add(m.start(), m.end() - 1, "Punctuation", f"Use '{m.group(1)}.,' with a comma.", [m.group(1) + ".,"], "eg_ie")
        for m in re.finditer(r"\b(\w+)\s+\1\b", t, re.I):
            if m.group(1).lower() not in ("that", "had", "is"):
                add(m.start(), m.end(), "Grammar", f"Repeated word '{m.group(1)}'.", [m.group(1)], "repeat")
        for m in re.finditer(r"\b(a)\s+([aeiouAEIOU]\w+)", t):
            w = m.group(2).lower()
            if not re.match(r"(uni|use|usu|uti|eu|one|once|ure)", w):
                add(m.start(), m.start() + 1, "Grammar", f"Use 'an' before '{m.group(2)}'.", [_match_case(m.group(1), "an")], "a_an")
        for m in re.finditer(r"\b(an)\s+([b-df-hj-np-tv-zB-DF-HJ-NP-TV-Z]\w+)", t):
            w = m.group(2).lower()
            if not (w.startswith(("hour", "honest", "honor", "honour", "heir")) or m.group(2).isupper()):
                add(m.start(), m.start() + 2, "Grammar", f"Use 'a' before '{m.group(2)}'.", [_match_case(m.group(1), "a")], "a_an")
        for m in re.finditer(r"\b(an)\s+((?:uni|use|usu|uti|eu|one\b|once)\w*)", t, re.I):
            add(m.start(), m.start() + 2, "Grammar", f"Use 'a' before '{m.group(2)}' (it starts with a 'y' or 'w' sound).",
                [_match_case(m.group(1), "a")], "a_an_sound")
        # subject-verb agreement at the start of a sentence (the safest place to judge it)
        sing = r"(therapy|treatment|study|analysis|method|approach|result|finding|sample|patient|test|model|strain|" \
               r"protein|gene|cell|group|value|difference|outcome|infection|intervention|technique|assay|system|survey)"
        plur = r"(results|findings|studies|patients|samples|cells|groups|values|differences|outcomes|participants|" \
               r"strains|proteins|genes|methods|analyses|infections|isolates|mice|rats|children|data sets)"
        fix_s = {"have": "has", "were": "was", "are": "is"}
        fix_p = {"has": "have", "was": "were", "is": "are"}
        for s0, e0 in sentences(t):
            sent = t[s0:e0]
            m = re.match(rf"\s*(?:(?:The|This|That|Each|Every|Our|A|An|One)\s+)?(?:[A-Za-z-]+\s+){{0,2}}{sing}\s+(have|were|are)\b", sent)
            if m and not re.search(r"\b(and|or|of|with|in)\b", sent[:m.start(2)]):
                a, b = s0 + m.start(2), s0 + m.end(2)
                add(a, b, "Grammar", f"Subject and verb do not agree: '{m.group(1)}' is singular.",
                    [fix_s[m.group(2)]], "agree_sing")
            for mm in re.finditer(rf"(?<!\bof )\b(?:the|these|those|our|all|both)\s+(?:[a-z-]+\s+)?{plur}\s+(has|was|is)\b", sent):
                if s0 + mm.start() == s0 or not mm.start():
                    continue                       # sentence start: handled below
                a, b = s0 + mm.start(2), s0 + mm.end(2)
                add(a, b, "Grammar", f"Subject and verb do not agree: '{mm.group(1)}' is plural.",
                    [fix_p[mm.group(2)]], "agree_plur")
            m = re.match(rf"\s*(?:(?:The|These|Those|Our|All|Both|Most|Many|Some)\s+)?(?:[A-Za-z-]+\s+){{0,2}}{plur}\s+(has|was|is)\b", sent)
            if m and not re.search(r"\b(of|each|every)\b", sent[:m.start(2)]):
                a, b = s0 + m.start(2), s0 + m.end(2)
                add(a, b, "Grammar", f"Subject and verb do not agree: '{m.group(1)}' is plural.",
                    [fix_p[m.group(2)]], "agree_plur")
        for s, e in sentences(t):
            sent = t[s:e]
            lead = len(sent) - len(sent.lstrip())
            first = sent.lstrip()[:1]
            if first.islower() and not re.match(r"[a-z]+[A-Z0-9]|e\.g|i\.e|p\s*[<=>]|n\s*=", sent.lstrip()):
                add(s + lead, s + lead + 1, "Grammar", "Start the sentence with a capital letter.", [first.upper()], "capital")
            if re.match(r"\s*\d", sent):
                add(s + lead, s + lead + len(sent.lstrip().split()[0]), "Numbers & units",
                    "Avoid starting a sentence with a numeral: write it in words or rephrase.", [], "start_numeral")
            n_words = len(sent.split())
            if n_words > self.long:
                add(s, e, "Clarity", f"Long sentence ({n_words} words). Consider splitting it.", [], "long_sentence")
            for m in re.finditer(r"\b(is|are|was|were|be|been|being)\s+(\w+ly\s+)?(\w+ed|" + "|".join(IRREGULAR_PP) + r")\b", sent, re.I):
                if m.group(3).lower() not in ("based", "used", "required", "needed", "located", "related", "associated",
                                               "concerned", "interested", "involved", "married", "tired", "pleased"):
                    add(s + m.start(), s + m.end(), "Style", "Passive voice. Active voice is often clearer (optional).",
                        [], "passive")
        # --- phrase rules
        for table, cat, msg in ((NOMINAL, "Conciseness", "Use the verb instead of a noun phrase."),
                                (WORDY, "Conciseness", "Wordy phrase."), (REDUNDANT, "Conciseness", "Redundant wording."),
                                (CONFUSED, "Word choice", "Commonly confused or non-standard usage."),
                                (INFORMAL, "Tone", "Informal or vague for academic writing."),
                                (CONTRACTIONS, "Tone", "Avoid contractions in academic writing.")):
            for phrase, rep in table.items():
                if rep is None:
                    continue
                for m in _replace_rx(phrase).finditer(t):
                    r = _match_case(m.group(0), rep) if rep and not rep.startswith("(") else rep
                    reps = [r] if r and not r.startswith("(") else []
                    if rep == "" and cat in ("Conciseness", "Tone"):
                        reps = [""]
                    extra = f" Suggested: '{rep}'." if rep and rep.startswith("(") else ""
                    add(m.start(), m.end(), cat, msg + extra, reps, "phrase:" + phrase)
        for h in VAGUE_HEDGES:
            for m in _replace_rx(h).finditer(t):
                add(m.start(), m.end(), "Tone", "Hedging: state the finding with the confidence your data support.", [],
                    "hedge")
        # --- spelling and variety consistency
        for m in WORD_RX.finditer(t):
            w = m.group(0)
            if any(c.isdigit() for c in w) or (sum(c.isupper() for c in w) > 1) or w[:1].isupper() and m.start() > 0 \
                    and t[max(0, m.start() - 2):m.start()].strip() not in (".", ""):
                continue   # acronyms, gene names, proper nouns mid-sentence
            prev = re.findall(r"([A-Z][a-z]+)\.?\s+$", t[max(0, m.start() - 30):m.start()])
            if prev and w.islower() and BINOMIAL_END.search(w):
                continue   # species epithet after a genus name (Pseudomonas aeruginosa, E. coli)
            parts = [x for x in re.split(r"[-']", w) if x]
            if all(self.known(x) for x in parts):
                if variety in ("UK", "US"):
                    self._variety(add, m, w, variety)
                continue
            cand = [c for c in spell_candidates(w.lower()) if word_freq(c) > 2e-7][:4]
            if w[:1].isupper():
                # a capitalised word may be a name (Kumar, Iridium): point it out, never change it automatically
                if cand and word_freq(cand[0]) > 1e-5 and (len(w) > 3 or word_freq(cand[0]) > 1e-3):
                    add(m.start(), m.end(), "Spelling", f"Check the spelling of '{w}' (if it is a name, ignore this). "
                        f"Did you mean '{_match_case(w, cand[0])}'?", [], "spelling_name")
                continue
            add(m.start(), m.end(), "Spelling", f"Possible spelling mistake: '{w}'. Add it to your dictionary if correct.",
                [_match_case(w, c) for c in cand if c != w.lower()], "spelling")
        return out

    def _variety(self, add, m, w, variety):
        lw = w.lower()
        if lw in UK_EXCEPT:
            return
        if variety == "US":
            for rx, rep in UK_US:
                alt = re.sub(rx, rep, lw) if isinstance(rep, str) else re.sub(rx, rep, lw)
                if alt != lw and (alt in _wn_words() or not _speller1().unknown([alt])):
                    add(m.start(), m.end(), "Consistency", f"American spelling is used elsewhere: '{alt}'.",
                        [_match_case(w, alt)], "variety")
                    return
        else:
            us_to_uk = [(r"\b(\w+)ization", r"\1isation"), (r"\b(\w+)ize(d|s)?\b", r"\1ise\2"),
                        (r"\b(\w+)yze(d|s)?\b", r"\1yse\2"),
                        (r"\b(colo|behavio|favo|hono|labo|neighbo|tumo|humo)r(s|ed|al)?\b", r"\1ur\2"),
                        (r"\b(cent|met|fib|theat)er(s)?\b", r"\1re\2")]
            for rx, rep in us_to_uk:
                alt = re.sub(rx, rep, lw)
                if alt != lw and lw not in ("size", "sized", "seize", "seized", "prize", "capsize", "meter", "meters"):
                    add(m.start(), m.end(), "Consistency", f"British spelling is used elsewhere: '{alt}'.",
                        [_match_case(w, alt)], "variety")
                    return


# ======================================================================= paraphrasing (offline, rule-based)
PROTECT = re.compile(r"\d|[A-Z]{2,}|\[|\]|\(|\)|%|=|<|>|et al", re.I)
SAFE_SWAP = {
    "show": ["demonstrate", "reveal", "indicate"], "shows": ["demonstrates", "reveals", "indicates"],
    "showed": ["demonstrated", "revealed", "indicated"], "important": ["key", "crucial", "essential", "significant"],
    "use": ["employ", "apply"], "used": ["employed", "applied"], "using": ["employing", "applying"],
    "increase": ["rise", "growth"], "increased": ["rose", "grew"], "decreased": ["declined", "fell", "was reduced"],
    "big": ["large", "substantial"], "large": ["substantial", "considerable"], "small": ["minor", "modest", "limited"],
    "many": ["numerous", "multiple", "several"], "help": ["assist", "aid", "support"], "helps": ["assists", "supports"],
    "suggest": ["indicate", "imply"], "suggests": ["indicates", "implies"], "suggested": ["indicated", "implied"],
    "examine": ["investigate", "assess", "evaluate"], "examined": ["investigated", "assessed", "evaluated"],
    "found": ["observed", "identified", "detected"], "find": ["identify", "observe"], "method": ["approach", "technique"],
    "methods": ["approaches", "techniques"], "result": ["finding", "outcome"], "results": ["findings", "outcomes"],
    "aim": ["objective", "goal", "purpose"], "major": ["principal", "primary", "main"], "main": ["principal", "primary"],
    "also": ["additionally", "likewise"], "however": ["nevertheless", "nonetheless"], "because": ["since", "as"],
    "obtain": ["acquire", "gain"], "obtained": ["acquired", "gained"], "affect": ["influence", "alter"],
    "affects": ["influences", "alters"], "affected": ["influenced", "altered"], "different": ["distinct", "diverse"],
    "similar": ["comparable", "analogous"], "need": ["requirement", "necessity"], "role": ["function", "part"],
    "effect": ["impact", "influence"], "effects": ["impacts", "influences"], "clear": ["evident", "apparent"],
    "previous": ["prior", "earlier", "preceding"], "recent": ["current", "latest"], "novel": ["new", "innovative"],
    "potential": ["possible", "prospective"], "significantly": ["markedly", "substantially"],
    "improve": ["enhance", "strengthen"], "improved": ["enhanced", "strengthened"], "reduce": ["lower", "diminish"],
    "reduced": ["lowered", "diminished"], "evaluate": ["assess", "appraise"], "evaluated": ["assessed", "appraised"],
    "investigate": ["examine", "explore", "study"], "investigated": ["examined", "explored", "studied"],
}


def concise(sentence: str) -> str:
    s = sentence
    for table in (NOMINAL, WORDY, REDUNDANT, CONTRACTIONS):
        for phrase, rep in sorted(table.items(), key=lambda kv: -len(kv[0])):
            s = _replace_rx(phrase).sub(lambda m: _match_case(m.group(0), rep), s)
    s = re.sub(r"\s{2,}", " ", s).replace(" ,", ",").replace(" .", ".")
    s = re.sub(r"^(\s*)([a-z])", lambda m: m.group(1) + m.group(2).upper(), s)
    return s.strip()


def _swap(sentence, choice=0, protect=()):
    words = re.split(r"(\W+)", sentence)
    changed = 0
    for i, w in enumerate(words):
        lw = w.lower()
        if lw in SAFE_SWAP and lw not in protect:
            opts = SAFE_SWAP[lw]
            words[i] = _match_case(w, opts[(choice + changed) % len(opts)])
            changed += 1
    return "".join(words), changed


def _reorder(sentence):
    s = sentence.strip()
    end = s[-1] if s and s[-1] in ".!?" else ""
    core = s[:-1] if end else s
    m = re.match(r"(.+?),?\s+(because|since|although|while|when|whereas|after|before|if|unless)\s+(.+)$", core)
    if m and len(m.group(1).split()) > 3 and len(m.group(3).split()) > 3 and "," not in m.group(3):
        first = m.group(1)
        first = first[0].lower() + first[1:] if not re.match(r"[A-Z]{2}|[A-Z][a-z]*[A-Z]", first) else first
        return f"{m.group(2).capitalize()} {m.group(3)}, {first}{end}"
    m = re.match(r"(Because|Since|Although|While|When|Whereas|After|Before|If|Unless)\s+(.+?),\s+(.+)$", core)
    if m:
        rest = m.group(3)
        return f"{rest[0].upper() + rest[1:]} {m.group(1).lower()} {m.group(2)}{end}"
    return ""


SAFE_FIX = {"Spelling", "Grammar", "Punctuation", "Word choice", "Numbers & units"}


def fix_articles(text: str) -> str:
    text = re.sub(r"\b([Aa])\s+(?=[aeiouAEIOU](?!ni|se|su|ti|u|ne|nce|re))", lambda m: m.group(1) + "n ", text)
    text = re.sub(r"\b([Aa])n\s+(?=[b-df-hj-np-tv-zB-DF-HJ-NP-TV-Z])(?!hour|honest|hono|heir)",
                  lambda m: m.group(1) + " ", text)
    text = re.sub(r"\b([Aa])n\s+(?=(?:uni|use|usu|uti|eu|one\b|once)[a-z]*)", lambda m: m.group(1) + " ", text)
    return text


def polish(sentence: str, user_words=()) -> str:
    """Apply the safe automatic fixes (spelling, grammar, punctuation, word choice, units, contractions)."""
    iss = Checker(user_words).check([sentence])
    fixes = [i for i in iss if i.replacements and (i.category in SAFE_FIX or i.rule.startswith("phrase:") and
                                                    i.category == "Tone" and "'" in sentence[i.start:i.end])]
    for it in sorted(fixes, key=lambda i: -i.start):
        it.status, it.chosen = "approved", it.replacements[0]
    return apply_to_text(sentence, fixes)


def paraphrase(sentence: str, n=5, user_words=()) -> list[dict]:
    """Offline alternatives: corrected, concise, reordered clauses, transition variety and careful word swaps.
    Numbers, symbols, citations, acronyms and technical terms are never changed."""
    out = []
    original = sentence.strip()
    base = polish(original, user_words)
    if base != original:
        out.append({"text": base, "how": "Corrected"})

    def push(text, how):
        text = fix_articles(re.sub(r"\s{2,}", " ", text).strip())
        if text and text != base and text != original and text not in [o["text"] for o in out]:
            out.append({"text": text, "how": how})
    c = concise(base)
    push(c, "Concise")
    r = _reorder(c or base)
    push(r, "Clauses reordered")
    for t, alts in TRANSITIONS.items():
        if base.startswith(t):
            for a in alts[:2]:
                push(a + base[len(t):], "Different transition")
    for k in range(3):
        sw, nch = _swap(c or base, k)
        if nch:
            push(sw, "Alternative wording")
    if r:
        sw, nch = _swap(r, 1)
        if nch:
            push(sw, "Reordered + alternative wording")
    return out[:n]


# ======================================================================= readability
def _syllables(word):
    w = word.lower()
    w = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", w)
    w = re.sub(r"^y", "", w)
    return max(1, len(re.findall(r"[aeiouy]{1,2}", w)))


def readability(text: str) -> dict:
    sents = [text[s:e] for s, e in sentences(text)] or [text]
    words = WORD_RX.findall(text)
    if not words:
        return {"words": 0, "sentences": 0}
    syl = sum(_syllables(w) for w in words)
    wps, spw = len(words) / max(1, len(sents)), syl / len(words)
    complex_w = sum(1 for w in words if _syllables(w) >= 3)
    return {"words": len(words), "sentences": len(sents), "avg_sentence_length": round(wps, 1),
            "flesch_reading_ease": round(206.835 - 1.015 * wps - 84.6 * spw, 1),
            "flesch_kincaid_grade": round(0.39 * wps + 11.8 * spw - 15.59, 1),
            "gunning_fog": round(0.4 * (wps + 100 * complex_w / len(words)), 1),
            "long_sentences": sum(1 for s in sents if len(s.split()) > 35),
            "passive_estimate": len(re.findall(r"\b(?:is|are|was|were|been|being)\s+\w+ed\b", text, re.I))}


# ======================================================================= applying decisions
def apply_to_text(text: str, issues: list[Issue]) -> str:
    """Apply approved/edited issues to one paragraph (right to left so offsets stay valid)."""
    for it in sorted([i for i in issues if i.status in ("approved", "edited")], key=lambda i: -i.start):
        text = text[:it.start] + it.chosen + text[it.end:]
    return text


def full_check(paras, user_words=(), variety="auto", use_languagetool=True, log=None):
    """Tobofry's own rules plus LanguageTool (if its offline pack is installed). Duplicates and LanguageTool spelling
    alarms on scientific terms Tobofry knows are dropped. Returns Issue objects."""
    ck = Checker(set(user_words), variety=variety)
    own = ck.check(paras)
    if not use_languagetool:
        return own
    try:
        from . import ltpack
        if not ltpack.installed():
            return own
        ltpack.start()
        v = ck.variety if ck.variety in ("UK", "US") else ck._detect_variety(" ".join(paras))
        lang = "en-GB" if v == "UK" else "en-US"
        lt = ltpack.check_paragraphs(paras, lang)
    except Exception as e:  # noqa: BLE001 - LanguageTool is optional
        if log:
            log(f"LanguageTool not used ({e}); Tobofry's own rules only.")
        return own
    taken = {}
    for i in own:
        taken.setdefault(i.para, []).append((i.start, i.end))
    out = list(own)
    for i in lt:
        frag = paras[i.para][i.start:i.end]
        if i.category == "Spelling" and frag and all(ck.known(x) for x in re.split(r"[-']", frag) if x):
            continue                                     # a science term or name Tobofry recognises
        if i.category == "Spelling" and frag[:1].isupper():
            i.replacements = []                          # never change a name automatically
        if any(not (i.end <= a or i.start >= b) for a, b in taken.get(i.para, [])):
            continue                                     # the same place is already covered
        out.append(i)
    return out
