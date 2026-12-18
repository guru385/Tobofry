"""Figures & Models Studio: publication-quality plots chosen for the data."""
from __future__ import annotations

import re

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

# kind: (needed columns, description)
KINDS = {
    "Bar (mean ± SD)": ("y=numeric, group=categorical", "Compare group means"),
    "Box plot": ("y=numeric, group=categorical", "Distribution per group"),
    "Violin plot": ("y=numeric, group=categorical", "Distribution shape per group"),
    "Scatter + fit": ("x=numeric, y=numeric", "Relationship between two measures"),
    "Line": ("x=numeric/time, y=numeric, group optional", "Change over time"),
    "Histogram": ("y=numeric", "Distribution of one measure"),
    "Heatmap": ("all numeric columns", "Matrix of values"),
    "Correlation matrix": ("2+ numeric columns", "Pairwise correlations"),
    "Volcano": ("x=log2 fold change, y=p-value", "Differential expression"),
    "ROC curve": ("x=score, y=true label 0/1", "Classifier performance"),
    "Kaplan-Meier": ("x=time, y=event 0/1, group optional", "Survival"),
    "PCA": ("2+ numeric columns, group optional", "Sample structure"),
    "Forest plot": ("label column + estimate, lower, upper", "Effect sizes with CIs"),
    "Phylogenetic tree": ("Newick text", "Tree from Newick format"),
}

PALETTE = ["#1f5f8b", "#e07b39", "#3a9d5d", "#b8455a", "#7b5ea7", "#8c6d31", "#4c9bb8", "#999999"]


def _style():
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False,
                         "axes.titlesize": 11, "axes.titleweight": "bold", "figure.dpi": 100,
                         "savefig.bbox": "tight", "font.family": "DejaVu Sans"})


def make(df: pd.DataFrame | None, kind, x=None, y=None, group=None, title="", extra=None):
    _style()
    extra = extra or {}
    fig, ax = plt.subplots(figsize=(6.4, 4.4))
    if kind in ("Bar (mean ± SD)", "Box plot", "Violin plot"):
        groups = [(str(k), v[y].dropna().values) for k, v in df.groupby(group)] if group else [(y, df[y].dropna().values)]
        labels = [g for g, _ in groups]
        data = [v for _, v in groups]
        if kind.startswith("Bar"):
            ax.bar(labels, [d.mean() for d in data], yerr=[d.std(ddof=1) for d in data], capsize=4,
                   color=PALETTE[:len(data)], edgecolor="black", linewidth=0.6)
            for i, d in enumerate(data):
                ax.scatter(np.full(len(d), i) + np.random.default_rng(0).uniform(-0.12, 0.12, len(d)), d, s=10,
                           color="black", alpha=0.6, zorder=3)
        elif kind == "Box plot":
            bp = ax.boxplot(data, patch_artist=True, widths=0.55)
            ax.set_xticks(range(1, len(labels) + 1), labels)
            for p, c in zip(bp["boxes"], PALETTE):
                p.set_facecolor(c)
                p.set_alpha(0.6)
        else:
            vp = ax.violinplot(data, showmedians=True)
            ax.set_xticks(range(1, len(labels) + 1), labels)
            for b, c in zip(vp["bodies"], PALETTE):
                b.set_facecolor(c)
        ax.set_ylabel(y)
        ax.set_xlabel(group or "")
    elif kind == "Scatter + fit":
        d = df[[x, y]].dropna()
        if group:
            for (k, v), c in zip(df.groupby(group), PALETTE):
                ax.scatter(v[x], v[y], s=18, color=c, label=str(k))
            ax.legend(frameon=False)
        else:
            ax.scatter(d[x], d[y], s=18, color=PALETTE[0])
        if len(d) > 2:
            m, b = np.polyfit(d[x], d[y], 1)
            xs = np.linspace(d[x].min(), d[x].max(), 50)
            r = np.corrcoef(d[x], d[y])[0, 1]
            ax.plot(xs, m * xs + b, color="black", lw=1)
            ax.text(0.02, 0.96, f"r = {r:.2f}, n = {len(d)}", transform=ax.transAxes, va="top")
        ax.set_xlabel(x)
        ax.set_ylabel(y)
    elif kind == "Line":
        if group:
            for (k, v), c in zip(df.groupby(group), PALETTE):
                v = v.sort_values(x)
                ax.plot(v[x], v[y], marker="o", ms=3, color=c, label=str(k))
            ax.legend(frameon=False)
        else:
            v = df.sort_values(x)
            ax.plot(v[x], v[y], marker="o", ms=3, color=PALETTE[0])
        ax.set_xlabel(x)
        ax.set_ylabel(y)
    elif kind == "Histogram":
        ax.hist(df[y].dropna(), bins=extra.get("bins", "auto"), color=PALETTE[0], edgecolor="white")
        ax.set_xlabel(y)
        ax.set_ylabel("Count")
    elif kind in ("Heatmap", "Correlation matrix"):
        num = df.select_dtypes("number")
        mat = num.corr() if kind == "Correlation matrix" else num
        cmap = "RdBu_r" if kind == "Correlation matrix" else "viridis"
        vmin, vmax = (-1, 1) if kind == "Correlation matrix" else (None, None)
        im = ax.imshow(mat.values, cmap=cmap, vmin=vmin, vmax=vmax, aspect="auto")
        ax.set_xticks(range(mat.shape[1]), mat.columns, rotation=45, ha="right")
        if kind == "Correlation matrix" or mat.shape[0] <= 40:
            ax.set_yticks(range(mat.shape[0]), mat.index if kind == "Correlation matrix" else
                          (df[x] if x in df else mat.index))
        fig.colorbar(im, ax=ax, label="r" if kind == "Correlation matrix" else "value")
        if kind == "Correlation matrix" and mat.shape[0] <= 12:
            for i in range(mat.shape[0]):
                for j in range(mat.shape[1]):
                    ax.text(j, i, f"{mat.values[i, j]:.2f}", ha="center", va="center", fontsize=8)
    elif kind == "Volcano":
        fc, p = df[x].astype(float), df[y].astype(float).clip(lower=1e-300)
        nlp = -np.log10(p)
        fct, pt = extra.get("fc", 1.0), extra.get("p", 0.05)
        up, down = (fc >= fct) & (p < pt), (fc <= -fct) & (p < pt)
        ax.scatter(fc[~(up | down)], nlp[~(up | down)], s=6, color="#bbbbbb")
        ax.scatter(fc[up], nlp[up], s=8, color="#b8455a", label=f"up ({up.sum()})")
        ax.scatter(fc[down], nlp[down], s=8, color="#1f5f8b", label=f"down ({down.sum()})")
        ax.axhline(-np.log10(pt), ls="--", lw=0.8, color="gray")
        for v in (fct, -fct):
            ax.axvline(v, ls="--", lw=0.8, color="gray")
        if group and group in df:
            top = df.assign(_s=nlp)[up | down].nlargest(10, "_s")
            for _, r in top.iterrows():
                ax.annotate(str(r[group]), (r[x], -np.log10(max(r[y], 1e-300))), fontsize=7)
        ax.set_xlabel("log2 fold change")
        ax.set_ylabel("-log10 p")
        ax.legend(frameon=False)
    elif kind == "ROC curve":
        s, lab = df[x].astype(float).values, df[y].astype(int).values
        order = np.argsort(-s)
        tp = np.cumsum(lab[order] == 1)
        fp = np.cumsum(lab[order] == 0)
        tpr = np.r_[0, tp / max(1, (lab == 1).sum())]
        fpr = np.r_[0, fp / max(1, (lab == 0).sum())]
        auc = np.trapezoid(tpr, fpr) if hasattr(np, "trapezoid") else np.trapz(tpr, fpr)
        ax.plot(fpr, tpr, color=PALETTE[0], lw=2, label=f"AUC = {auc:.3f}")
        ax.plot([0, 1], [0, 1], ls="--", color="gray", lw=0.8)
        ax.set_xlabel("False positive rate")
        ax.set_ylabel("True positive rate")
        ax.legend(frameon=False, loc="lower right")
    elif kind == "Kaplan-Meier":
        sets = df.groupby(group) if group else [("all", df)]
        for (k, v), c in zip(sets, PALETTE):
            t, e = v[x].astype(float).values, v[y].astype(int).values
            times = np.sort(np.unique(t[e == 1]))
            surv, s = [1.0], 1.0
            for ti in times:
                n_at = (t >= ti).sum()
                d = ((t == ti) & (e == 1)).sum()
                s *= (1 - d / n_at) if n_at else 1
                surv.append(s)
            ax.step(np.r_[0, times], surv, where="post", color=c, label=f"{k} (n={len(v)})")
        ax.set_ylim(0, 1.05)
        ax.set_xlabel(x)
        ax.set_ylabel("Survival probability")
        ax.legend(frameon=False)
    elif kind == "PCA":
        num = df.select_dtypes("number").dropna()
        z = (num - num.mean()) / num.std(ddof=0).replace(0, 1)
        u, s, vt = np.linalg.svd(z.values, full_matrices=False)
        pcs = u[:, :2] * s[:2]
        var = s ** 2 / (s ** 2).sum()
        if group:
            gv = df.loc[num.index, group]
            for (k), c in zip(gv.unique(), PALETTE):
                m = (gv == k).values
                ax.scatter(pcs[m, 0], pcs[m, 1], s=20, color=c, label=str(k))
            ax.legend(frameon=False)
        else:
            ax.scatter(pcs[:, 0], pcs[:, 1], s=20, color=PALETTE[0])
        ax.set_xlabel(f"PC1 ({var[0] * 100:.1f}%)")
        ax.set_ylabel(f"PC2 ({var[1] * 100:.1f}%)")
    elif kind == "Forest plot":
        est, lo, hi = extra.get("est", y), extra.get("lower", "lower"), extra.get("upper", "upper")
        d = df[[x, est, lo, hi]].dropna().iloc[::-1]
        ys = np.arange(len(d))
        ax.errorbar(d[est], ys, xerr=[d[est] - d[lo], d[hi] - d[est]], fmt="s", color="black", ecolor="black", capsize=3)
        ax.axvline(extra.get("null", 1.0), ls="--", color="gray", lw=0.8)
        ax.set_yticks(ys, d[x])
        ax.set_xlabel(est)
        fig.set_size_inches(6.4, max(2.5, 0.35 * len(d) + 1))
    elif kind == "Phylogenetic tree":
        _tree(ax, extra.get("newick", ""))
    else:
        plt.close(fig)
        raise ValueError(f"Unknown figure type {kind}")
    if title:
        ax.set_title(title)
    fig.tight_layout()
    return fig


def save(fig, path_no_ext, formats=("png", "svg", "pdf"), dpi=300):
    out = []
    for f in formats:
        p = f"{path_no_ext}.{f}"
        fig.savefig(p, dpi=dpi)
        out.append(p)
    return out


# ------------------------------------------------------------------ Newick
def parse_newick(s):
    s = s.strip().rstrip(";")
    pos = 0

    def node():
        nonlocal pos
        children = []
        if s[pos] == "(":
            pos += 1
            children.append(node())
            while s[pos] == ",":
                pos += 1
                children.append(node())
            pos += 1  # ')'
        m = re.match(r"([^,():;]*)(?::([\d.eE+-]+))?", s[pos:])
        pos += m.end()
        return {"name": m.group(1).strip(), "len": float(m.group(2)) if m.group(2) else 1.0, "children": children}

    return node()


def _tree(ax, newick):
    if not newick.strip():
        raise ValueError("Paste a Newick tree, e.g. ((A:0.1,B:0.2):0.3,C:0.4);")
    root = parse_newick(newick)
    leaves = []

    def place(n, x):
        n["x"] = x
        if not n["children"]:
            n["y"] = len(leaves)
            leaves.append(n)
        else:
            for c in n["children"]:
                place(c, x + c["len"])
            n["y"] = np.mean([c["y"] for c in n["children"]])

    place(root, 0.0)

    def draw(n):
        for c in n["children"]:
            ax.plot([n["x"], n["x"]], [n["y"], c["y"]], color="black", lw=1)
            ax.plot([n["x"], c["x"]], [c["y"], c["y"]], color="black", lw=1)
            draw(c)
        if not n["children"]:
            ax.text(n["x"], n["y"], " " + n["name"], va="center", fontsize=9)

    draw(root)
    ax.set_yticks([])
    ax.spines["left"].set_visible(False)
    ax.set_xlabel("Branch length")
