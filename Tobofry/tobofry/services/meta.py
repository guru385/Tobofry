"""Meta-analysis: effect sizes, inverse-variance fixed effect, DerSimonian-Laird random effects, heterogeneity,
prediction interval, Egger's test, forest and funnel plots."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy import stats

MEASURES = {
    "MD": "Mean difference (continuous: mean, SD, n per group)",
    "SMD": "Standardised mean difference, Hedges' g (continuous)",
    "OR": "Odds ratio (binary: events and totals per group)",
    "RR": "Risk ratio (binary: events and totals per group)",
    "RD": "Risk difference (binary)",
    "GEN": "Generic: estimate with 95% CI or SE (log scale for ratios)",
}
RATIO = {"OR", "RR"}


@dataclass
class Study:
    name: str
    yi: float      # effect (log scale for OR/RR)
    vi: float      # variance
    subgroup: str = ""


def effect(measure, row) -> tuple[float, float]:
    """row: dict with m1,sd1,n1,m2,sd2,n2 or e1,n1,e2,n2 or est,lo,hi / est,se (and 'log' for ratios)."""
    g = lambda k: float(row[k])  # noqa
    if measure == "MD":
        yi = g("m1") - g("m2")
        vi = g("sd1") ** 2 / g("n1") + g("sd2") ** 2 / g("n2")
        return yi, vi
    if measure == "SMD":
        n1, n2 = g("n1"), g("n2")
        sp = math.sqrt(((n1 - 1) * g("sd1") ** 2 + (n2 - 1) * g("sd2") ** 2) / (n1 + n2 - 2))
        d = (g("m1") - g("m2")) / sp
        j = 1 - 3 / (4 * (n1 + n2) - 9)
        yi = j * d
        vi = (n1 + n2) / (n1 * n2) + yi ** 2 / (2 * (n1 + n2))
        return yi, vi
    if measure in ("OR", "RR", "RD"):
        a, n1, c, n2 = g("e1"), g("n1"), g("e2"), g("n2")
        b, d = n1 - a, n2 - c
        if measure != "RD" and min(a, b, c, d) == 0:       # continuity correction for zero cells
            a, b, c, d = a + .5, b + .5, c + .5, d + .5
            n1, n2 = a + b, c + d
        if measure == "OR":
            return math.log(a * d / (b * c)), 1 / a + 1 / b + 1 / c + 1 / d
        if measure == "RR":
            return math.log((a / n1) / (c / n2)), 1 / a - 1 / n1 + 1 / c - 1 / n2
        p1, p2 = a / n1, c / n2
        return p1 - p2, p1 * (1 - p1) / n1 + p2 * (1 - p2) / n2
    if measure == "GEN":
        est = g("est")
        islog = str(row.get("log", "")).lower() in ("1", "true", "yes", "ratio")
        if islog:
            est = math.log(est)
        if row.get("se") not in (None, ""):
            return est, g("se") ** 2
        lo, hi = g("lo"), g("hi")
        if islog:
            lo, hi = math.log(lo), math.log(hi)
        return est, ((hi - lo) / (2 * 1.959964)) ** 2
    raise ValueError(measure)


def pool(studies: list[Study], model="random", measure="MD") -> dict:
    y = np.array([s.yi for s in studies], float)
    v = np.array([s.vi for s in studies], float)
    k = len(y)
    if k == 0:
        raise ValueError("No studies with usable data.")
    w = 1 / v
    fe = float(np.sum(w * y) / np.sum(w))
    q = float(np.sum(w * (y - fe) ** 2))
    df = k - 1
    c = float(np.sum(w) - np.sum(w ** 2) / np.sum(w))
    tau2 = max(0.0, (q - df) / c) if (k > 1 and c > 0) else 0.0
    i2 = max(0.0, (q - df) / q) * 100 if q > 0 and k > 1 else 0.0
    if model == "random":
        wr = 1 / (v + tau2)
    else:
        wr = w
    est = float(np.sum(wr * y) / np.sum(wr))
    se = float(math.sqrt(1 / np.sum(wr)))
    z = est / se
    p = float(2 * stats.norm.sf(abs(z)))
    lo, hi = est - 1.959964 * se, est + 1.959964 * se
    pi_lo = pi_hi = None
    if model == "random" and k >= 3:
        t = stats.t.ppf(0.975, k - 2)
        half = t * math.sqrt(tau2 + se ** 2)
        pi_lo, pi_hi = est - half, est + half
    weights = (wr / np.sum(wr) * 100).tolist()
    res = {"model": model, "measure": measure, "k": k, "estimate": est, "se": se, "ci": (lo, hi), "z": z, "p": p,
           "Q": q, "df": df, "p_Q": float(stats.chi2.sf(q, df)) if df > 0 else None, "I2": i2, "tau2": tau2,
           "pi": (pi_lo, pi_hi) if pi_lo is not None else None, "weights": weights,
           "study_ci": [(s.yi - 1.959964 * math.sqrt(s.vi), s.yi + 1.959964 * math.sqrt(s.vi)) for s in studies]}
    return res


def egger(studies: list[Study]) -> dict | None:
    """Egger's regression test for small-study effects (needs 10+ studies to be meaningful)."""
    if len(studies) < 3:
        return None
    y = np.array([s.yi for s in studies])
    se = np.sqrt([s.vi for s in studies])
    x, yy = 1 / se, y / se
    slope, intercept, r, p, stderr = stats.linregress(x, yy)
    n = len(y)
    resid = yy - (intercept + slope * x)
    s2 = np.sum(resid ** 2) / (n - 2)
    se_int = math.sqrt(s2 * (1 / n + np.mean(x) ** 2 / np.sum((x - np.mean(x)) ** 2)))
    t = intercept / se_int
    p_int = float(2 * stats.t.sf(abs(t), n - 2))
    return {"intercept": float(intercept), "p": p_int, "k": n, "reliable": n >= 10}


def back(x, measure):
    return math.exp(x) if measure in RATIO else x


def fmt(x, measure, d=2):
    return f"{back(x, measure):.{d}f}"


def summary_text(res, measure, eg=None):
    lo, hi = res["ci"]
    lab = {"MD": "mean difference", "SMD": "Hedges' g", "OR": "odds ratio", "RR": "risk ratio", "RD": "risk difference",
           "GEN": "pooled estimate"}[measure]
    s = (f"{res['k']} studies; {'random-effects (DerSimonian-Laird)' if res['model'] == 'random' else 'fixed-effect'} "
         f"{lab} = {fmt(res['estimate'], measure)} (95% CI {fmt(lo, measure)} to {fmt(hi, measure)}), "
         f"p = {res['p']:.3g}. Heterogeneity: Q = {res['Q']:.2f} (df = {res['df']}"
         + (f", p = {res['p_Q']:.3g}" if res['p_Q'] is not None else "") + f"), I² = {res['I2']:.0f}%, "
         f"τ² = {res['tau2']:.4g}.")
    if res["pi"]:
        s += f" 95% prediction interval {fmt(res['pi'][0], measure)} to {fmt(res['pi'][1], measure)}."
    if eg:
        s += (f" Egger's test intercept = {eg['intercept']:.2f}, p = {eg['p']:.3g}"
              + ("" if eg["reliable"] else " (fewer than 10 studies: interpret with caution)") + ".")
    return s


# ======================================================================= plots
def forest_plot(studies, res, measure, path, title="", labels=("Favours control", "Favours intervention")):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    k = len(studies)
    fig, ax = plt.subplots(figsize=(9.5, 1.2 + 0.38 * (k + 3)), dpi=200)
    ys = list(range(k, 0, -1))
    null = 0.0
    for i, (s, y) in enumerate(zip(studies, ys)):
        lo, hi = res["study_ci"][i]
        ax.plot([lo, hi], [y, y], color="#333", lw=1.2)
        size = 20 + res["weights"][i] * 6
        ax.scatter([s.yi], [y], marker="s", s=size, color="#1f4e79", zorder=3)
        ax.text(1.02, y, f"{fmt(s.yi, measure)} [{fmt(lo, measure)}, {fmt(hi, measure)}]   {res['weights'][i]:.1f}%",
                transform=ax.get_yaxis_transform(), va="center", fontsize=8)
    est, (lo, hi) = res["estimate"], res["ci"]
    yd = -0.4
    ax.fill([lo, est, hi, est], [yd, yd + 0.35, yd, yd - 0.35], color="#c0392b", zorder=3)
    ax.text(1.02, yd, f"{fmt(est, measure)} [{fmt(lo, measure)}, {fmt(hi, measure)}]  100%",
            transform=ax.get_yaxis_transform(), va="center", fontsize=8, fontweight="bold")
    if res.get("pi"):
        ax.plot(res["pi"], [yd - 0.7, yd - 0.7], color="#c0392b", lw=1, ls="--")
    ax.axvline(null, color="#888", lw=0.8)
    ax.set_yticks(ys + [yd])
    ax.set_yticklabels([s.name for s in studies] + [("Random" if res["model"] == "random" else "Fixed") +
                                                    "-effects model"], fontsize=8)
    ax.set_ylim(yd - 1.2, k + 0.8)
    if measure in RATIO:
        ticks = ax.get_xticks()
        ax.set_xticks(ticks)
        ax.set_xticklabels([f"{math.exp(t):.2g}" for t in ticks], fontsize=8)
        ax.set_xlabel({"OR": "Odds ratio (log scale)", "RR": "Risk ratio (log scale)"}[measure], fontsize=9)
    else:
        ax.set_xlabel({"MD": "Mean difference", "SMD": "Hedges' g", "RD": "Risk difference"}.get(measure, "Estimate"),
                      fontsize=9)
    ax.text(0.25, -0.13, labels[0], transform=ax.transAxes, ha="center", fontsize=8, color="#555")
    ax.text(0.75, -0.13, labels[1], transform=ax.transAxes, ha="center", fontsize=8, color="#555")
    ax.set_title(title or "Forest plot", fontsize=10)
    ax.text(0, -0.2, f"Heterogeneity: I² = {res['I2']:.0f}%, τ² = {res['tau2']:.3g}, Q = {res['Q']:.2f} "
                     f"(df = {res['df']}); test for overall effect p = {res['p']:.3g}",
            transform=ax.transAxes, fontsize=7.5, color="#333")
    for sp in ("top", "right", "left"):
        ax.spines[sp].set_visible(False)
    fig.tight_layout()
    fig.subplots_adjust(right=0.68)
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return path


def funnel_plot(studies, res, measure, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    y = np.array([s.yi for s in studies])
    se = np.sqrt([s.vi for s in studies])
    fig, ax = plt.subplots(figsize=(6, 5), dpi=200)
    ax.scatter(y, se, color="#1f4e79", zorder=3)
    est = res["estimate"]
    m = max(se) * 1.1 if len(se) else 1
    ax.plot([est - 1.96 * m, est, est + 1.96 * m], [m, 0, m], color="#888", ls="--", lw=0.8)
    ax.axvline(est, color="#c0392b", lw=1)
    ax.set_ylim(m, 0)
    ax.set_ylabel("Standard error")
    ax.set_xlabel("Log " + measure if measure in RATIO else "Effect size")
    ax.set_title("Funnel plot")
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path


# ======================================================================= PRISMA 2020 flow diagram
def prisma_diagram(c, path):
    """c: dict with identified, duplicates, screened, excluded_ta, sought, not_retrieved, assessed, excluded_ft
    (dict reason -> n), included."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyBboxPatch
    fig, ax = plt.subplots(figsize=(8.5, 9), dpi=200)
    ax.axis("off")
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 12)

    def box(x, y, w, h, text, fc="#ffffff"):
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.05", fc=fc, ec="#1f4e79", lw=1.2))
        ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=8.5, wrap=True)

    def arrow(x1, y1, x2, y2):
        ax.annotate("", xy=(x2, y2), xytext=(x1, y1), arrowprops=dict(arrowstyle="->", color="#1f4e79", lw=1.2))
    for y, lab in ((10.3, "Identification"), (6.9, "Screening"), (1.4, "Included")):
        ax.text(0.1, y, lab, rotation=90, fontsize=9, fontweight="bold", color="#1f4e79", va="center")
    box(0.6, 9.8, 4.4, 1.4, f"Records identified from databases\n(n = {c['identified']})", "#eaf2fb")
    box(5.6, 9.8, 4.0, 1.4, f"Records removed before screening:\nDuplicates (n = {c['duplicates']})")
    box(0.6, 7.8, 4.4, 1.2, f"Records screened\n(n = {c['screened']})")
    box(5.6, 7.8, 4.0, 1.2, f"Records excluded\n(n = {c['excluded_ta']})")
    box(0.6, 5.8, 4.4, 1.2, f"Reports sought for retrieval\n(n = {c['sought']})")
    box(5.6, 5.8, 4.0, 1.2, f"Reports not retrieved\n(n = {c['not_retrieved']})")
    box(0.6, 3.4, 4.4, 1.6, f"Reports assessed for eligibility\n(n = {c['assessed']})")
    reasons = "\n".join(f"{k} (n = {v})" for k, v in list(c["excluded_ft"].items())[:6]) or "none"
    box(5.6, 3.0, 4.0, 2.4, f"Reports excluded:\n{reasons}")
    box(0.6, 0.8, 4.4, 1.4, f"Studies included in review\n(n = {c['included']})", "#e8f5e9")
    arrow(2.8, 9.8, 2.8, 9.0)
    arrow(5.0, 10.5, 5.6, 10.5)
    arrow(2.8, 7.8, 2.8, 7.0)
    arrow(5.0, 8.4, 5.6, 8.4)
    arrow(2.8, 5.8, 2.8, 5.0)
    arrow(5.0, 6.4, 5.6, 6.4)
    arrow(2.8, 3.4, 2.8, 2.2)
    arrow(5.0, 4.2, 5.6, 4.2)
    ax.set_title("PRISMA 2020 flow diagram", fontsize=11, fontweight="bold")
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return path
