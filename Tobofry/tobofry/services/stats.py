"""Data & Statistics Lab: load tables, recommend a test from the design, run it, save a reproducible record."""
from __future__ import annotations

import datetime as _dt
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats as st

TESTS = ["Welch t-test", "Paired t-test", "Mann-Whitney U", "Wilcoxon signed-rank", "One-way ANOVA",
         "Kruskal-Wallis", "Chi-square", "Fisher exact", "Pearson correlation", "Spearman correlation",
         "Linear regression", "Descriptive statistics"]


def load_table(path, sheet=None) -> pd.DataFrame:
    p = Path(path)
    ext = p.suffix.lower()
    if ext in (".csv", ".txt"):
        return pd.read_csv(p, sep=None, engine="python")
    if ext == ".tsv":
        return pd.read_csv(p, sep="\t")
    if ext in (".xlsx", ".xls"):
        return pd.read_excel(p, sheet_name=sheet or 0)
    if ext == ".sav":
        return pd.read_spss(p)
    if ext == ".mat":
        from scipy.io import loadmat

        m = {k: v for k, v in loadmat(p).items() if not k.startswith("__")}
        cols = {k: np.ravel(v) for k, v in m.items() if np.ndim(v) <= 2 and np.size(v) > 1}
        n = max(len(v) for v in cols.values())
        return pd.DataFrame({k: pd.Series(v) for k, v in cols.items() if len(v) == n})
    if ext == ".docx":
        from docx import Document

        d = Document(str(p))
        if not d.tables:
            raise ValueError("No tables in this Word file.")
        t = d.tables[0]
        rows = [[c.text.strip() for c in r.cells] for r in t.rows]
        return _coerce(pd.DataFrame(rows[1:], columns=rows[0]))
    if ext == ".pdf":
        raise ValueError("Copy the table from the PDF into Excel or CSV first (PDF tables are not reliable to read).")
    raise ValueError(f"Unsupported data file: {ext}")


def _coerce(df):
    for c in df.columns:
        conv = pd.to_numeric(df[c], errors="coerce")
        if conv.notna().mean() > 0.8:
            df[c] = conv
    return df


def is_num(s: pd.Series) -> bool:
    return pd.api.types.is_numeric_dtype(s) and s.nunique() > 5


def recommend(df, outcome, group=None, paired=False):
    """Return (test, reasons[])."""
    y = df[outcome]
    reasons = []
    if group:
        g = df[group]
        if is_num(y) and not is_num(g):
            levels = g.dropna().unique()
            reasons.append(f"'{outcome}' is numeric and '{group}' has {len(levels)} groups.")
            normal = True
            for lv in levels:
                vals = y[g == lv].dropna()
                if len(vals) >= 3:
                    p = st.shapiro(vals[:5000]).pvalue
                    if p < 0.05:
                        normal = False
                        reasons.append(f"Group '{lv}' departs from normality (Shapiro-Wilk p = {p:.3g}).")
                if len(vals) < 15:
                    reasons.append(f"Group '{lv}' is small (n = {len(vals)}).")
            if normal:
                reasons.append("No group departs clearly from normality.")
            if len(levels) == 2:
                if paired:
                    return ("Paired t-test" if normal else "Wilcoxon signed-rank"), reasons + ["Measurements are paired."]
                return ("Welch t-test" if normal else "Mann-Whitney U"), reasons + (
                    ["Welch's version does not assume equal variances."] if normal else [])
            return ("One-way ANOVA" if normal else "Kruskal-Wallis"), reasons
        if not is_num(y) and not is_num(g):
            tab = pd.crosstab(y, g)
            exp = st.contingency.expected_freq(tab.values)
            reasons.append(f"Both variables are categorical ({tab.shape[0]} x {tab.shape[1]} table).")
            if tab.shape == (2, 2) and (exp < 5).any():
                return "Fisher exact", reasons + ["Some expected counts are below 5."]
            return "Chi-square", reasons + ["All expected counts are adequate." if (exp >= 5).all()
                                            else "Some expected counts are below 5: interpret with care."]
        if is_num(y) and is_num(g):
            reasons.append(f"Both '{outcome}' and '{group}' are numeric.")
            ok = all(st.shapiro(df[c].dropna()[:5000]).pvalue >= 0.05 for c in (outcome, group) if df[c].count() >= 3)
            return ("Pearson correlation" if ok else "Spearman correlation"), reasons + [
                "Both look approximately normal." if ok else "At least one variable is not normal, so a rank correlation is used."]
    return "Descriptive statistics", ["No grouping variable selected."]


def _d(a, b):
    sp = np.sqrt(((len(a) - 1) * a.var(ddof=1) + (len(b) - 1) * b.var(ddof=1)) / (len(a) + len(b) - 2))
    return (a.mean() - b.mean()) / sp if sp else float("nan")


def run(df, test, outcome, group=None):
    y = df[outcome]
    res = {"test": test, "outcome": outcome, "group": group}
    if test == "Descriptive statistics":
        res["table"] = df.describe(include="all").round(4).astype(str).to_dict()
        res["text"] = f"Descriptive statistics for {len(df)} rows."
        return res
    g = df[group] if group else None
    if test in ("Welch t-test", "Mann-Whitney U", "Paired t-test", "Wilcoxon signed-rank"):
        lv = list(g.dropna().unique())[:2]
        a, b = y[g == lv[0]].dropna(), y[g == lv[1]].dropna()
        if test == "Welch t-test":
            r = st.ttest_ind(a, b, equal_var=False)
            res.update(statistic=r.statistic, p=r.pvalue, effect=("Cohen's d", _d(a, b)))
        elif test == "Mann-Whitney U":
            r = st.mannwhitneyu(a, b, alternative="two-sided")
            res.update(statistic=r.statistic, p=r.pvalue, effect=("rank-biserial r", 1 - 2 * r.statistic / (len(a) * len(b))))
        else:
            n = min(len(a), len(b))
            r = st.ttest_rel(a.values[:n], b.values[:n]) if test == "Paired t-test" else st.wilcoxon(a.values[:n], b.values[:n])
            res.update(statistic=r.statistic, p=r.pvalue)
        res["groups"] = {str(lv[0]): _summ(a), str(lv[1]): _summ(b)}
    elif test in ("One-way ANOVA", "Kruskal-Wallis"):
        groups = {str(k): v.dropna() for k, v in y.groupby(g)}
        r = st.f_oneway(*groups.values()) if test == "One-way ANOVA" else st.kruskal(*groups.values())
        res.update(statistic=r.statistic, p=r.pvalue, groups={k: _summ(v) for k, v in groups.items()})
        if test == "One-way ANOVA":
            allv = pd.concat(groups.values())
            ssb = sum(len(v) * (v.mean() - allv.mean()) ** 2 for v in groups.values())
            res["effect"] = ("eta squared", ssb / ((allv - allv.mean()) ** 2).sum())
    elif test in ("Chi-square", "Fisher exact"):
        tab = pd.crosstab(y, g)
        if test == "Fisher exact":
            r = st.fisher_exact(tab.values)
            res.update(statistic=r.statistic, p=r.pvalue)
        else:
            r = st.chi2_contingency(tab.values)
            n = tab.values.sum()
            res.update(statistic=r.statistic, p=r.pvalue, dof=int(r.dof),
                       effect=("Cramer's V", np.sqrt(r.statistic / (n * (min(tab.shape) - 1)))))
        res["table"] = tab.to_dict()
    elif test in ("Pearson correlation", "Spearman correlation"):
        d = df[[outcome, group]].dropna()
        r = st.pearsonr(d[outcome], d[group]) if test.startswith("Pearson") else st.spearmanr(d[outcome], d[group])
        res.update(statistic=float(r[0]), p=float(r[1]), n=len(d), effect=("r", float(r[0])))
    elif test == "Linear regression":
        d = df[[outcome, group]].dropna()
        r = st.linregress(d[group], d[outcome])
        res.update(statistic=r.slope, p=r.pvalue, intercept=r.intercept, r2=r.rvalue ** 2, n=len(d))
    else:
        raise ValueError(f"Unknown test {test}")
    res["text"] = interpret(res)
    return res


def _summ(v):
    return {"n": int(len(v)), "mean": float(v.mean()), "sd": float(v.std(ddof=1)) if len(v) > 1 else float("nan"),
            "median": float(v.median())}


def interpret(res):
    p = res.get("p")
    t = f"{res['test']}: statistic = {res.get('statistic', float('nan')):.4g}, p = {p:.3g}"
    if res.get("effect"):
        t += f", {res['effect'][0]} = {res['effect'][1]:.3g}"
    t += ". "
    t += ("The difference/association is statistically significant at alpha = 0.05."
          if p is not None and p < 0.05 else "No statistically significant difference/association at alpha = 0.05.")
    t += " Statistical significance alone does not show practical importance; report the effect size and confidence intervals."
    return t


SCRIPT = '''"""Reproducible analysis saved by Tobofry {date}.
Run: python analysis.py   (needs pandas and scipy)"""
import pandas as pd
from scipy import stats as st

df = pd.read_csv("data.csv")
y, g = "{outcome}", {group!r}
test = "{test}"
print("Test:", test)
'''

SNIPPETS = {
    "Welch t-test": 'lv = df[g].dropna().unique()[:2]\nprint(st.ttest_ind(df[df[g]==lv[0]][y].dropna(), df[df[g]==lv[1]][y].dropna(), equal_var=False))',
    "Mann-Whitney U": 'lv = df[g].dropna().unique()[:2]\nprint(st.mannwhitneyu(df[df[g]==lv[0]][y].dropna(), df[df[g]==lv[1]][y].dropna()))',
    "One-way ANOVA": 'print(st.f_oneway(*[v.dropna() for _, v in df[y].groupby(df[g])]))',
    "Kruskal-Wallis": 'print(st.kruskal(*[v.dropna() for _, v in df[y].groupby(df[g])]))',
    "Chi-square": 'print(st.chi2_contingency(pd.crosstab(df[y], df[g]).values))',
    "Fisher exact": 'print(st.fisher_exact(pd.crosstab(df[y], df[g]).values))',
    "Pearson correlation": 'd = df[[y, g]].dropna(); print(st.pearsonr(d[y], d[g]))',
    "Spearman correlation": 'd = df[[y, g]].dropna(); print(st.spearmanr(d[y], d[g]))',
    "Linear regression": 'd = df[[y, g]].dropna(); print(st.linregress(d[g], d[y]))',
    "Descriptive statistics": 'print(df.describe(include="all"))',
}


def save_analysis(folder, df, src_path, res, reasons):
    """Save data, script, versions and results together (reproducibility rule)."""
    import scipy

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    df.to_csv(folder / "data.csv", index=False)
    if src_path:
        try:
            shutil.copy2(src_path, folder / ("source_" + Path(src_path).name))
        except Exception:
            pass
    code = SCRIPT.format(date=_dt.datetime.now().strftime("%Y-%m-%d %H:%M"), outcome=res["outcome"],
                         group=res.get("group"), test=res["test"])
    code += SNIPPETS.get(res["test"], "") + "\n"
    (folder / "analysis.py").write_text(code, encoding="utf-8")
    versions = {"python": sys.version.split()[0], "pandas": pd.__version__, "numpy": np.__version__,
                "scipy": scipy.__version__}
    out = {"result": {k: (v if not isinstance(v, (np.floating, np.integer)) else float(v)) for k, v in res.items()},
           "recommendation_reasons": reasons, "versions": versions}
    (folder / "results.json").write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    return folder
