"""Lab tools: sample size and power, instrument file import (plate readers, qPCR), and offline transcription."""
from __future__ import annotations

import math
import re
from pathlib import Path

from scipy import optimize, stats

# ======================================================================= power and sample size
DESIGNS = {
    "Two independent means (t-test)": "two_means",
    "Paired means (paired t-test)": "paired",
    "Two proportions": "two_props",
    "Correlation": "corr",
    "One-way ANOVA (k groups)": "anova",
    "Chi-square (contingency)": "chisq",
}


def _nct_power(df, nc, tcrit, sides):
    up = stats.nct.sf(tcrit, df, nc)
    if not math.isfinite(up):
        up = 1.0 if nc > tcrit else 0.0
    lo = stats.nct.cdf(-tcrit, df, nc) if sides == 2 else 0.0
    if not math.isfinite(lo):
        lo = 0.0
    return min(1.0, up + lo)


def _power_two_means(n, d, alpha, sides=2):
    df = 2 * n - 2
    return _nct_power(df, abs(d) * math.sqrt(n / 2), stats.t.ppf(1 - alpha / sides, df), sides)


def _power_paired(n, d, alpha, sides=2):
    df = n - 1
    return _nct_power(df, abs(d) * math.sqrt(n), stats.t.ppf(1 - alpha / sides, df), sides)


def _power_two_props(n, p1, p2, alpha, sides=2):
    h = abs(2 * math.asin(math.sqrt(p1)) - 2 * math.asin(math.sqrt(p2)))   # Cohen's h
    z = stats.norm.ppf(1 - alpha / sides)
    return stats.norm.cdf(h * math.sqrt(n / 2) - z)


def _power_corr(n, r, alpha, sides=2):
    z = stats.norm.ppf(1 - alpha / sides)
    return stats.norm.cdf(abs(math.atanh(r)) * math.sqrt(n - 3) - z)


def _power_anova(n, f, alpha, k):
    df1, df2 = k - 1, k * (n - 1)
    lam = f * f * n * k
    return stats.ncf.sf(stats.f.ppf(1 - alpha, df1, df2), df1, df2, lam)


def _power_chisq(n, w, alpha, df):
    return stats.ncx2.sf(stats.chi2.ppf(1 - alpha, df), df, w * w * n)


def power(design, n, alpha=0.05, sides=2, **e):
    d = DESIGNS.get(design, design)
    if d == "two_means":
        return _power_two_means(n, e["d"], alpha, sides)
    if d == "paired":
        return _power_paired(n, e["d"], alpha, sides)
    if d == "two_props":
        return _power_two_props(n, e["p1"], e["p2"], alpha, sides)
    if d == "corr":
        return _power_corr(n, e["r"], alpha, sides)
    if d == "anova":
        return _power_anova(n, e["f"], alpha, int(e["k"]))
    if d == "chisq":
        return _power_chisq(n, e["w"], alpha, int(e["df"]))
    raise ValueError(design)


def sample_size(design, target=0.8, alpha=0.05, sides=2, dropout=0.0, **e):
    """Smallest n (per group, or total for correlation/chi-square; pairs for paired) reaching the target power."""
    lo = 3 if DESIGNS.get(design, design) != "corr" else 5
    hi = lo
    while power(design, hi, alpha, sides, **e) < target:
        hi *= 2
        if hi > 10_000_000:
            raise ValueError("The effect is too small: the sample size would be over 10 million.")
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if power(design, mid, alpha, sides, **e) >= target:
            hi = mid
        else:
            lo = mid
    n = hi
    n_adj = math.ceil(n / (1 - dropout)) if dropout else n
    unit = {"two_means": "per group", "two_props": "per group", "anova": "per group", "paired": "pairs",
            "corr": "in total", "chisq": "in total"}[DESIGNS.get(design, design)]
    return {"n": n, "n_with_dropout": n_adj, "unit": unit, "achieved_power": power(design, n, alpha, sides, **e)}


def detectable_effect(design, n, target=0.8, alpha=0.05, sides=2, **e):
    """Smallest standardised effect detectable with n (for d, r, f or w designs)."""
    key = {"two_means": "d", "paired": "d", "corr": "r", "anova": "f", "chisq": "w"}[DESIGNS.get(design, design)]
    hi = 0.995 if key == "r" else 3.0
    return optimize.brentq(lambda x: power(design, n, alpha, sides, **{**e, key: x}) - target, 1e-4, hi)


def methods_sentence(design, res, alpha, target, sides, **e):
    eff = ", ".join(f"{k} = {v}" for k, v in e.items())
    return (f"A sample size of {res['n']} {res['unit']} provides {res['achieved_power'] * 100:.0f}% power to detect "
            f"an effect of {eff} using a {'two' if sides == 2 else 'one'}-sided {design.lower()} at α = {alpha}"
            + (f"; allowing for dropout, {res['n_with_dropout']} {res['unit']} will be recruited" if
               res["n_with_dropout"] != res["n"] else "") + ".")


# ======================================================================= instrument files
WELL = re.compile(r"^([A-Pa-p])\s*0?(\d{1,2})$")


def read_table(path):
    import pandas as pd
    p = Path(path)
    if p.suffix.lower() in (".xlsx", ".xls"):
        return pd.read_excel(p, header=None)
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            txt = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    sep = "\t" if txt.count("\t") > txt.count(",") else ("," if txt.count(",") >= txt.count(";") else ";")
    import csv
    import io
    rows = list(csv.reader(io.StringIO(txt), delimiter=sep))      # instrument files have ragged header lines
    width = max((len(r) for r in rows), default=0)
    return pd.DataFrame([r + [""] * (width - len(r)) for r in rows])


def plate_to_long(path):
    """Plate reader export: finds 8x12 (96) or 16x24 (384) grids with row letters / column numbers, or a
    'Well, Value' list. Returns a tidy table (plate, well, row, col, value)."""
    import pandas as pd
    df = read_table(path).astype(str).apply(lambda c: c.str.strip())
    out = []
    # layout A: well-value list
    for i in range(min(len(df), 200)):
        row = [x.lower() for x in df.iloc[i].tolist()]
        if "well" in row:
            wi = row.index("well")
            vi = next((j for j, x in enumerate(row) if j != wi and x not in ("", "nan")), None)
            for k in range(i + 1, len(df)):
                w = df.iat[k, wi]
                m = WELL.match(w or "")
                if not m:
                    continue
                try:
                    val = float(df.iat[k, vi])
                except (TypeError, ValueError):
                    continue
                out.append({"plate": 1, "well": f"{m.group(1).upper()}{int(m.group(2))}", "row": m.group(1).upper(),
                            "col": int(m.group(2)), "value": val})
            if out:
                return pd.DataFrame(out)
    # layout B: grids
    plate = 0
    i = 0
    while i < len(df):
        cells = df.iloc[i].tolist()
        nums = [(j, c) for j, c in enumerate(cells) if re.fullmatch(r"\d{1,2}", c or "")]
        if len(nums) >= 8 and [int(c) for _, c in nums[:3]] == [1, 2, 3]:
            plate += 1
            cols = {j: int(c) for j, c in nums}
            r = i + 1
            while r < len(df):
                lab = next((c for c in df.iloc[r].tolist() if re.fullmatch(r"[A-Pa-p]", c or "")), None)
                if not lab:
                    break
                for j, cn in cols.items():
                    try:
                        val = float(df.iat[r, j])
                    except (TypeError, ValueError):
                        continue
                    out.append({"plate": plate, "well": f"{lab.upper()}{cn}", "row": lab.upper(), "col": cn,
                                "value": val})
                r += 1
            i = r
        else:
            i += 1
    if not out:
        raise ValueError("No plate layout found (expected a Well/Value list or an 8x12 / 16x24 grid).")
    return pd.DataFrame(out)


def apply_layout(long_df, layout: dict):
    """layout: {'A1': 'Blank', 'A2': 'Control', ...}; blank-subtract and summarise per group."""
    df = long_df.copy()
    df["group"] = df["well"].map(lambda w: layout.get(w, ""))
    blank = df[df["group"].str.lower() == "blank"]["value"].mean() if (df["group"].str.lower() == "blank").any() else 0.0
    df["corrected"] = df["value"] - blank
    g = df[df["group"] != ""].groupby("group")["corrected"].agg(["count", "mean", "std"]).reset_index()
    return df, g, blank


def ddct(rows, ref_gene, control_group):
    """qPCR relative quantification (Livak 2^-ddCt). rows: dicts with sample, group, gene, ct."""
    import pandas as pd
    df = pd.DataFrame(rows)
    df["ct"] = pd.to_numeric(df["ct"], errors="coerce")
    df = df.dropna(subset=["ct"])
    mean = df.groupby(["sample", "group", "gene"])["ct"].mean().reset_index()
    ref = mean[mean["gene"] == ref_gene][["sample", "ct"]].rename(columns={"ct": "ct_ref"})
    tgt = mean[mean["gene"] != ref_gene].merge(ref, on="sample")
    if tgt.empty:
        raise ValueError(f"No samples have both the reference gene '{ref_gene}' and a target gene.")
    tgt["dct"] = tgt["ct"] - tgt["ct_ref"]
    cal = tgt[tgt["group"] == control_group].groupby("gene")["dct"].mean()
    if cal.empty:
        raise ValueError(f"No samples in the control group '{control_group}'.")
    tgt["ddct"] = tgt.apply(lambda r: r["dct"] - cal.get(r["gene"], float("nan")), axis=1)
    tgt["fold_change"] = 2 ** (-tgt["ddct"])
    summary = tgt.groupby(["gene", "group"])["fold_change"].agg(["count", "mean", "std"]).reset_index()
    return tgt, summary


def qpcr_from_file(path):
    """Reads a qPCR export with columns like Sample, Target/Gene/Detector, Cq/Ct (QuantStudio, Bio-Rad CFX, etc.)."""
    import pandas as pd
    df = read_table(path)
    hdr = None
    for i in range(min(len(df), 80)):
        row = [str(x).strip().lower() for x in df.iloc[i].tolist()]
        if any(x in ("ct", "cq", "cт", "c_t", "ct mean", "cq mean") for x in row) and \
                any(x in ("sample", "sample name") for x in row):
            hdr = i
            break
    if hdr is None:
        raise ValueError("Could not find the header row (needs 'Sample' and 'Ct'/'Cq' columns).")
    t = df.iloc[hdr + 1:].copy()
    t.columns = [str(x).strip().lower() for x in df.iloc[hdr].tolist()]
    sc = "sample name" if "sample name" in t.columns else "sample"
    gc = next(c for c in ("target name", "target", "gene", "detector", "detector name") if c in t.columns)
    cc = next(c for c in ("ct", "cq", "c_t", "cт") if c in t.columns)
    rows = [{"sample": r[sc], "gene": r[gc], "ct": r[cc], "group": ""} for _, r in t.iterrows()
            if str(r[sc]).strip() not in ("", "nan")]
    return pd.DataFrame(rows)


# ======================================================================= transcription (offline)
WHISPER_RELEASE_API = "https://api.github.com/repos/ggml-org/whisper.cpp/releases/latest"
WHISPER_MODEL_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-{size}.bin"
SPEECH_MODELS = {"base": "about 150 MB, good for clear recordings", "small": "about 470 MB, better accuracy",
                 "tiny": "about 75 MB, fastest, rough drafts"}


def speech_dir():
    from .. import config
    d = config.app_dir() / "speech"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cli():
    for name in ("whisper-cli.exe", "main.exe", "whisper-cli", "main"):
        for p in speech_dir().rglob(name):
            return p
    return None


def speech_installed(size="base"):
    return _cli() is not None and (speech_dir() / f"ggml-{size}.bin").exists()


def install_speech(size="base", progress=None):
    """One-time download of the whisper.cpp engine (Windows) and a Whisper model."""
    import zipfile
    import requests
    d = speech_dir()
    if _cli() is None:
        rel = requests.get(WHISPER_RELEASE_API, timeout=30, headers={"Accept": "application/vnd.github+json"}).json()
        asset = next((a for a in rel.get("assets", []) if re.fullmatch(r"whisper-bin-x64\.zip", a["name"])), None)
        if not asset:
            raise RuntimeError("The whisper.cpp release has no Windows x64 build right now. Try again later.")
        z = d / "whisper.zip"
        _download(asset["browser_download_url"], z, progress, "Speech engine")
        with zipfile.ZipFile(z) as zf:
            zf.extractall(d / "bin")
        z.unlink(missing_ok=True)
    m = d / f"ggml-{size}.bin"
    if not m.exists():
        _download(WHISPER_MODEL_URL.format(size=size), m.with_suffix(".part"), progress, f"Whisper {size} model")
        m.with_suffix(".part").rename(m)
    return speech_installed(size)


def _download(url, dest, progress, label):
    import requests
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        total, got = int(r.headers.get("content-length") or 0), 0
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
                got += len(chunk)
                if progress:
                    progress(got / total if total else 0, f"{label}: {got / 1e6:.0f} MB")


def transcribe(path, model_size="base", language="auto", log=None):
    """Offline speech-to-text with whisper.cpp. Audio: WAV, MP3, FLAC or OGG."""
    import json
    import os
    import subprocess
    import tempfile
    cli = _cli()
    model = speech_dir() / f"ggml-{model_size}.bin"
    if cli is None or not model.exists():
        raise RuntimeError("The speech pack is not installed yet.")
    if Path(path).suffix.lower() not in (".wav", ".mp3", ".flac", ".ogg"):
        raise RuntimeError("Use a WAV, MP3, FLAC or OGG file (convert other formats, e.g. M4A, first).")
    outbase = Path(tempfile.mkdtemp()) / "out"
    flags = 0x08000000 if os.name == "nt" else 0
    cmd = [str(cli), "-m", str(model), "-f", str(path), "-l", language or "auto", "-oj", "-of", str(outbase),
           "-t", str(max(1, (os.cpu_count() or 2) - 1))]
    if log:
        log("Transcribing (about 1-3x the recording length on a normal PC)...")
    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=flags)
    jf = Path(str(outbase) + ".json")
    if r.returncode != 0 or not jf.exists():
        raise RuntimeError(f"Transcription failed: {(r.stderr or r.stdout)[-400:]}")
    return parse_whisper_json(json.loads(jf.read_text(encoding="utf-8", errors="replace")))


def parse_whisper_json(j):
    segs = []
    for t in j.get("transcription", []):
        off = t.get("offsets", {})
        segs.append({"start": off.get("from", 0) / 1000, "end": off.get("to", 0) / 1000, "text": t.get("text", "").strip()})
    lang = j.get("result", {}).get("language", "")
    return {"language": lang, "duration": segs[-1]["end"] if segs else 0, "segments": segs}


def _ts(sec):
    h, m = int(sec // 3600), int(sec % 3600 // 60)
    return f"{h:02d}:{m:02d}:{sec % 60:05.2f}"


def transcript_docx(res, out_path, title):
    from docx import Document
    d = Document()
    d.add_heading(title, 0)
    d.add_paragraph(f"Language: {res['language']} · Duration: {_ts(res['duration'])} · Transcribed offline by Tobofry "
                    "(Whisper). Check names, numbers and technical terms against the recording.")
    for s in res["segments"]:
        p = d.add_paragraph()
        r = p.add_run(f"[{_ts(s['start'])}] ")
        r.bold = True
        p.add_run(s["text"])
    d.save(str(out_path))
    return out_path
