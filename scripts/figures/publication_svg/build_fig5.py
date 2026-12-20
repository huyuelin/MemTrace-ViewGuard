#!/usr/bin/env python3
"""Build Figure 5 in place from vldb_verified_plot_data.json.

Run with Python 3.9+, playwright, pymupdf, Times New Roman and pdffonts.
FIG5_CHROMIUM may point to a local Chromium executable. A fresh headless
process is launched over a pipe. No existing browser session is used.
"""

import json
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import zlib
from html import escape
from pathlib import Path

import pymupdf as fitz
from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "vldb_verified_plot_data.json"
STEM = "fig5_systems_scaling"
W, H, SCALE, DPI = 1400, 620, 3, 600
PAPER = (W * SCALE * 72 / DPI, H * SCALE * 72 / DPI)
# Chromium quantizes paper at 300 dpi. Use whole printer dots for the sheet,
# then take the original 1400 by 620 CSS pixel region from its top left.
SHEET_H = ((H + 7) // 8) * 8
INK, SLATE, MUTED = "#19232D", "#485868", "#546377"
PAPER_FILL, HAIR, GRID = "#FAF9F5", "#CECBBF", "#D6D4CA"
WHITE = "#FFFFFF"
RED, OCHRE, BLUE, PLUM, GREEN = "#BB4939", "#BE7C29", "#255780", "#785B8A", "#087960"
DRED, DGOLD, DBLUE, DPLUM, DGREEN = "#A43529", "#945A10", "#1B4C75", "#68487D", "#075F4E"
SERIES = ("naive_not_exists_ms", "client_mat_ms", "except_l5_ms",
          "duckdb_hash_ms", "indexed_not_exists_ms")
PARTS = ("single_pk_spj_pct", "topk_pct", "composite_pk_pct", "having_pct")
METHODS = ("mat", "fixed", "adaptive")


def require(condition, problem):
    if not condition:
        raise ValueError(problem)


def numeric(value, key, percent=False):
    require(type(value) in (float, int) and math.isfinite(value) and
            (0 <= value <= 100 if percent else value > 0), f"Invalid {key}: {value!r}")
    return value


def load_data():
    data = json.loads(SOURCE.read_text(encoding="utf-8"))["fig5"]
    a, b, c = (data["panel_" + letter] for letter in "abc")
    labels = a["sizes_labels"]
    require(labels == ["1K", "10K", "100K", "1M rows"], "Unexpected row-count axis")
    for key in SERIES:
        values = a[key]
        require(len(values) == len(labels), f"Missing observations for {key}")
        for v in values:
            require(0.005 < numeric(v, key) <= 1e4, f"{key} outside log axis")
    naive = a[SERIES[0]]
    require(naive[2] == naive[3] == 5000 and max(naive[:2]) < naive[2],
            "Check the censored observations and benchmark cap")
    require(len(set(a[SERIES[4]])) == 1, "Indexed series needs a range label")
    rss = a["tpch_6m"]
    for key in ("adaptive_mb", "adaptive_ms", "client_mat_mb", "client_mat_ms"):
        numeric(rss[key], key)
    require(rss["ratio_mat"] == f"{rss['client_mat_mb'] / rss['adaptive_mb']:.1f}×",
            "RSS caption disagrees with measurements")
    require(len(b) == 4, "Expected four coverage cohorts")
    for row in b:
        require(row["label"].splitlines()[-1] == f"({row['shared_n']})",
                "Coverage label and sample size disagree")
        total = numeric(row["full_adaptive_pct"], "full coverage", True)
        base = numeric(row["spj_baseline_pct"], "SPJ", True)
        # Components have two decimal places, published totals one. Keep both.
        require(abs(sum(numeric(row[k], k, True) for k in PARTS) - total) <= .055,
                f"Invalid coverage stack for {row['label']}")
        require(abs(total - base - numeric(row["gain_pp"], "gain", True)) < .001,
                "Coverage gain disagrees with the two totals")
    c6, par = c["interleaved_c6"], c["paraphrase"]
    for quantile in ("p50_ms", "p95_ms"):
        for method in METHODS:
            require(numeric(c6[quantile][method], method) <= 2, "Timing outside axis")
    for key in ("lexical", "cuefree"):
        kept, n = map(int, par[key + "_frac"].split("/"))
        pct = numeric(par[key + "_ret_pct"], key, True)
        require(0 <= kept <= n and n > 0 and abs(100 * kept / n - pct) < .051,
                f"Inconsistent retention for {key}")
    return a, b, c6, par


def fmt(n):
    return f"{n:.5f}".rstrip("0").rstrip(".")


def url(name):
    return f"url(#{name})"


class SVG:
    """Native vector primitives in CSS pixels. Labels use a cap-height center."""

    def __init__(self, bounds=()):
        self.bounds = bounds
        self.items = []
        self.defs = []

    def gradient(self, name, light, dark, horizontal=False):
        direction = 'x2="1" y2="0"' if horizontal else 'x2="0" y2="1"'
        self.defs.append(f'<linearGradient id="{name}" {direction}>'
                         f'<stop stop-color="{light}"/><stop offset="1" stop-color="{dark}"/>'
                         '</linearGradient>')

    def group(self, name, title=None):
        self.items.append(f'<g id="{name}">')
        if title:
            self.items.append(f'<title>{escape(title)}</title>')

    def end(self):
        self.items.append('</g>')

    def draw(self, tag, content=None, **attrs):
        args = " ".join(f'{k.replace("_","-")}="{escape(v) if isinstance(v, str) else fmt(v)}"'
                        for k, v in attrs.items() if v is not None)
        suffix = "/>" if content is None else f">{escape(content)}</{tag}>"
        self.items.append(f"<{tag} {args}{suffix}")

    def rect(self, x, y, w, h, fill, r=0, edge=None, width=None, alpha=None):
        require(w > 0 and h > 0, "Empty rectangle")
        self.draw("rect", x=x, y=y, width=w, height=h, fill=fill, rx=r,
                  stroke=edge, stroke_width=width, fill_opacity=alpha)

    def line(self, x1, y1, x2, y2, color=HAIR, width=1, dash=None, alpha=None):
        self.draw("line", x1=x1, y1=y1, x2=x2, y2=y2, stroke=color, stroke_width=width,
                  stroke_dasharray=dash, stroke_opacity=alpha)

    def path(self, d, color=None, width=None, fill="none", dash=None):
        self.draw("path", d=d, fill=fill, stroke=color, stroke_width=width, stroke_dasharray=dash)

    def grid(self, x1, y1, x2, y2):
        """Interrupt fine rules at the actual ink bounds measured in Chromium."""
        vertical = x1 == x2
        a, b = (y1, y2) if vertical else (x1, x2)
        cuts = []
        for _, left, top, right, bottom in self.bounds:
            if vertical and left - 4 < x1 < right + 4:
                cuts.append((top - 4, bottom + 4))
            if not vertical and top - 4 < y1 < bottom + 4:
                cuts.append((left - 4, right + 4))
        for start, end in sorted(cuts) + [(b, b)]:
            if end < a or start > b:
                continue
            if start > a + 4:
                segment = (x1, a, x1, start) if vertical else (a, y1, start, y1)
                self.line(*segment, GRID, .95, "3 4.5")
            a = max(a, end)

    def label(self, x, cy, text, size=17, color=INK, bold=False, align="middle",
              italic=False, vertical=False):
        self.draw("text", str(text), x=x, y=cy + .33 * size, font_size=size,
                  fill=color, text_anchor=align, font_weight=700 if bold else None,
                  font_style="italic" if italic else None,
                  transform=f"rotate(-90 {x} {cy})" if vertical else None)

    def card(self, x, y, w, h, r, fill, edge):
        # A shallow offset in solid vector geometry avoids rasterized SVG filters.
        self.rect(x, y + 2.8, w, h, INK, r, alpha=.055)
        self.rect(x, y, w, h, fill, r, edge, 1.05)

    def column(self, cx, y, w, h, fill, radius=4):
        """Round only the upper corners, keeping both data boundaries exact."""
        require(h > 0 and w > 0, "Bad column dimensions")
        left, right, r = cx - w / 2, cx + w / 2, min(radius, h / 2, w / 2)
        d = (f"M{fmt(left)} {fmt(y+h)} V{fmt(y+r)} Q{fmt(left)} {fmt(y)} "
             f"{fmt(left+r)} {fmt(y)} H{fmt(right-r)} Q{fmt(right)} {fmt(y)} "
             f"{fmt(right)} {fmt(y+r)} V{fmt(y+h)} Z")
        self.path(d, fill=fill)

    def hatch(self, left, y, right, h, color, alpha, gap):
        # Explicit line segments keep the print stream free of pattern bitmaps.
        x = left - h + gap
        while x < right:
            u, v = max(left, x), min(right, x + h)
            self.line(u, y + h - (u - x), v, y + h - (v - x), color, 1.05, alpha=alpha)
            x += gap

    def html(self):
        defs, body = "\n".join(self.defs), "\n".join(self.items)
        return f"""<html lang="en"><head><meta charset="utf-8">
<title>Figure 5 · DB-Native Scaling, View-Mode Coverage, Timing and Paraphrase</title>
<style>
@page {{ size: {W}px {H}px; margin: 0 }}
html,body {{ width: {W}px; height: {H}px; margin: 0; background: white;
             print-color-adjust: exact; -webkit-print-color-adjust: exact }}
svg {{ display: block; font-family: "Times New Roman"; font-synthesis: none;
       text-rendering: geometricPrecision; stroke-linejoin: round; stroke-linecap: round }}
</style></head><body>
<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}"
     role="img" aria-labelledby="headline">
<title id="headline">DB-Native Scaling, View-Mode Coverage, Timing and Paraphrase</title>
<defs>
{defs}
</defs>
{body}
</svg></body></html>
"""


def heading(s, left, right, letter, title, subtitle):
    s.rect(left, 8, 28, 28, INK)
    s.label(left + 14, 22 if letter == "b" else 21, letter, 24, WHITE, True)
    s.label(left + 38, 22, title, 26.5, INK, True, "start")
    s.line(left, 44, right, 44, INK, 1.3)
    s.label(left, 61.5, subtitle, 20, MUTED, align="start", italic=True)


def axes(s, left, right, top, floor, ticks):
    s.rect(left, top, right-left, floor-top, PAPER_FILL, 4, HAIR, 1)
    for y, label in ticks:
        if y < floor:
            s.grid(left, y, right, y)
        s.line(left-5, y, left, y, SLATE, 1.25)
        if label is not None:
            s.label(left-10, y, label, 16.5, SLATE, align="end")


def spines(s, left, right, top, floor):
    s.line(left, top, left, floor, SLATE, 1.55)
    s.line(left, floor, right, floor, SLATE, 1.55)


def marker(s, kind, x, y, color, r=6):
    if kind == "cross":
        d = f"M{x-r} {y-r} l{2*r} {2*r} M{x-r} {y+r} l{2*r} {-2*r}"
        s.path(d, WHITE, 6.3)
        s.path(d, color, 3.8)
    elif kind == "square":
        s.rect(x-r, y-r, 2*r, 2*r, WHITE, .35, WHITE, 4.6)
        s.rect(x-r+1, y-r+1, 2*r-2, 2*r-2, WHITE, .35, color, 3)
    elif kind == "triangle":
        d = f"M{x} {y-7.2} l7 12.2 h-14 Z"
        s.path(d, WHITE, 5.2, WHITE)
        s.path(d, color, 2.65, WHITE)
    elif kind == "diamond":
        s.path(f"M{x} {y-r} l{r} {r} {-r} {r} {-r} {-r} Z", WHITE, 1.8, color)
    else:
        s.draw("circle", cx=x, cy=y, r=r, fill=color, stroke=WHITE, stroke_width=1.9)


def adjacent_marks(s, x, circle_y, diamond_y):
    """Share a halo when the two symbols would obscure one another."""
    gap = abs(circle_y - diamond_y)
    require(gap > 2, "The two markers need a different layout at this scale")
    s.draw("circle", cx=x, cy=(circle_y + diamond_y)/2, r=max(5.8, gap*1.18), fill=WHITE)
    s.draw("circle", cx=x, cy=circle_y, r=gap*.39, fill=BLUE)
    r = gap * .44
    s.path(f"M{x} {diamond_y-r} l{r} {r} {-r} {r} {-r} {-r} Z", fill=PLUM)


def scaling(s, a):
    s.group("scaling")
    heading(s, 10, 612, "a", "DB-Native Scaling (1K–1M) & OS RSS",
            "SQLite + DuckDB · Median Probe Latency (ms, log)")
    left, right, top, floor = 56, 612, 79, 434
    xs = [84 + 160*i for i in range(len(a["sizes_labels"]))]

    def ordinate(value):
        return 92 + (4 - math.log10(value)) * 53.4

    cap = a[SERIES[0]][-1]
    cy = ordinate(cap)
    axes(s, left, right, top, floor, [(ordinate(10**n), None) for n in range(-2, 4)])
    for n in range(-2, 5):
        y = ordinate(10**n)
        # Position the exponents explicitly, including the minus sign, in Times.
        s.label(23, y+1, "10", 17.5, SLATE)
        s.label(32.5, y-5, str(n).replace("-", "−"), 12.4, SLATE, align="start")
        if n == 4:
            s.line(left-5, y, left, y, SLATE, 1.25)
        if n < 4:
            for mult in range(2, 10):
                yy = ordinate(mult * 10**n)
                s.line(left-2.2, yy, left, yy, SLATE, .75)
    for x, label in zip(xs, a["sizes_labels"]):
        s.grid(x, cy, x, floor)
        s.line(x, floor, x, floor+5, SLATE, 1.2)
        s.label(x, 455, label, 18.5, INK, True)

    s.rect(left, top, right-left, cy-top, "#F9E8E2", 2)
    s.hatch(left+2, top+1, right-2, cy-top-2, RED, .10, 7)
    s.label(left+12, (cy+top)/2-1, f"{cap:,.0f} ms Bench Cap (unindexed O(N²); op. 3s)",
            16.25, DRED, True, "start")
    s.line(left, cy, xs[-2], cy, RED, 1.55, "6 5")
    s.line(xs[-1], cy, right, cy, RED, 1.55, "6 5")
    spines(s, left, right, top, floor)

    ys = [[ordinate(v) for v in a[key]] for key in SERIES]
    colors = (RED, OCHRE, BLUE, PLUM, GREEN)
    marks = ("square", "triangle", "circle", "diamond", "circle")
    for i, (key, ink) in enumerate(zip(SERIES, colors)):
        s.group(key, " · ".join(f"{name}: {v:g} ms" for name, v in zip(a["sizes_labels"], a[key])))
        if i == 4:
            y = ys[i][0]
            s.rect(xs[0], y-8, xs[-1]-xs[0], 16, GREEN, 2, alpha=.155)
            for dy in (-8, 8):
                s.line(xs[0], y+dy, xs[-1], y+dy, GREEN, 1, alpha=.42)
        xys = list(zip(xs, ys[i]))
        points = xys[:-1] if i == 0 else xys
        d = "M" + " L".join(f"{x} {fmt(y)}" for x, y in points)
        s.path(d, WHITE, 6.05)
        s.path(d, ink, 4.25 if i == 4 else 3.55)
        if i == 0:
            s.line(xs[-2], cy, xs[-1], cy, RED, 3.45, "9 8")
        s.end()
    for j, x in enumerate(xs):
        close = abs(ys[2][j] - ys[3][j]) < 12
        for i, kind in enumerate(marks):
            if close and i in (2, 3):
                continue
            y = ys[i][j]
            if i == 0 and y == cy:
                kind = "cross"
            radius = {"square": 5.2, "diamond": 6.5}.get(kind, 6)
            marker(s, kind, x, y, colors[i], radius)
        if close:
            adjacent_marks(s, x, ys[2][j], ys[3][j])

    s.label(157, 166, "Naive NOT EXISTS", 17.5, DRED, True)
    s.label(157, 186, "(unindexed O(N²))", 16.5, DRED, italic=True)
    s.path("M239 175 Q260 175 273 182", RED, 1.45)
    s.label(527, ys[1][-1]-24, f"Client Mat. ({a[SERIES[1]][-1]:.0f} ms)",
            17, DGOLD, True)
    s.label(557, ys[2][-1]+29, "EXCEPT L5", 16.5, DBLUE, True)
    s.label(557, ys[2][-1]+48, f"({a[SERIES[2]][-1]:.1f} ms)", 16.5, DBLUE, True)
    s.label(599, ys[3][-1]+33, f"DuckDB Hash ({a[SERIES[3]][-1]:.1f} ms)",
            17, DPLUM, True, "end")
    s.label((xs[0]+xs[-1])/2, ys[4][-1]-25,
            f"Indexed NOT EXISTS: {a[SERIES[4]][-1]:.3f} ms (early leak, O(k) xfer)",
            17.5, DGREEN, True)
    s.end()


def workloads(s, a):
    bird, rss = a["bird_1m"], a["tpch_6m"]
    s.group("real-workloads")
    s.gradient("rss-client", "#D77862", RED, True)
    s.gradient("rss-adaptive", "#40A184", GREEN, True)
    s.card(10, 477, 602, 131, 7, PAPER_FILL, HAIR)
    s.line(287, 484, 287, 601)
    for cx, title, color in ((148.5, bird["title"], DBLUE), (449.5, rss["title"], DPLUM)):
        s.label(cx, 496, title, 17, color, True)
    s.line(21, 512, 276, 512)
    s.line(299, 512, 600, 512)
    s.label(22, 535, f"Client Mat: {bird['client_mat']}", 16.5, DRED, align="start")
    s.line(22, 557, 275, 557, GRID, .85)
    s.label(22, 581, f"Adaptive: {bird['adaptive']}", 16, DGREEN, True, "start")
    client, adaptive = rss["client_mat_mb"], rss["adaptive_mb"]
    s.label(299, 529, f"Client Mat: {client:,} MB · {rss['client_mat_ms']:,} ms",
            16, DRED, True, "start")
    s.label(299, 574, f"Adaptive: {adaptive:,} MB ({rss['ratio_mat']} / {rss['ratio_except']})"
            f" · {rss['adaptive_ms']:g} ms", 16, DGREEN, True, "start")
    for y, mb, paint in ((541, client, "rss-client"), (586, adaptive, "rss-adaptive")):
        length = 301 * mb / max(client, adaptive)
        s.rect(299, y, 301, 11, "#E7E5DD", 2)
        s.rect(299, y, length, 11, url(paint), 2)
        if mb == client:
            s.hatch(300, y+.5, 298+length, 10, WHITE, .51, 7.5)
    s.end()


def swatch(s, x, y, paint, text, size=17):
    s.rect(x, y-7, 14, 14, url(paint), 1.5)
    s.label(x+21, y, text, size, INK, align="start")


def coverage(s, rows):
    s.group("coverage")
    heading(s, 636, 1012, "b", "View-Mode Coverage Jump", "Pushdown Coverage (%)")
    s.gradient("single", "#A7C4D9", "#739BB9")
    s.gradient("topk", "#469A84", "#217666")
    s.gradient("composite", "#9279A5", "#6F5687")
    s.gradient("having", "#DFA653", "#BD7729")
    s.gradient("gain", "#F2FAF6", "#E0F1E9")
    s.gradient("base", "#BD4B3D", "#A6382D")
    fills = ("single", "topk", "composite", "having")
    left, right, top, floor = 672, 1012, 79, 485
    step, width = (right - left)/len(rows), 60

    def y(pct):
        return floor - pct * (floor - 134) / 100

    axes(s, left, right, top, floor, [(y(t), t) for t in range(0, 101, 20)])
    for i, row in enumerate(rows):
        cx = left + step * (i + .5)
        name, count = row["label"].splitlines()
        s.group(f"cohort-{i}", f"{name} {count}")
        visible = [(k, fill) for k, fill in zip(PARTS, fills) if row[k] > 0]
        acc = 0
        for j, (key, paint) in enumerate(visible):
            pct = row[key]
            start, stop = y(acc), y(acc + pct)
            s.group(f"{paint}-{i}", f"{name} · {paint}: {pct:g}%")
            s.column(cx, stop, width, start-stop, url(paint), 3 if j == len(visible)-1 else 0)
            if j:
                # In a very thin component leave most of its color visible.
                s.line(cx-width/2+.5, start, cx+width/2-.5, start, WHITE, min(1.25, .38*(start-stop)))
            s.end()
            acc += pct
        total_y = y(row["full_adaptive_pct"])
        s.card(cx-35.5, total_y-54, 71, 22, 11, url("gain"), "#9EC5B6")
        s.label(cx, total_y-44, f"+{row['gain_pp']:.1f} pp", 15, DGREEN, True)
        s.label(cx, total_y-15, f"{row['full_adaptive_pct']:.1f}%", 21.5, DGREEN, True)
        baseline = row["spj_baseline_pct"]
        by = y(baseline)
        s.line(cx-36, by, cx+36, by, WHITE, 4.3)
        s.line(cx-36, by, cx+36, by, DRED, 2.75, "7 6")
        s.rect(cx-37.5, by+8, 75, 22, url("base"), 11, WHITE, 1.1)
        s.label(cx, by+19, f"SPJ {baseline:.1f}%", 14.15, WHITE, True)
        s.line(cx, floor, cx, floor+4.5, SLATE, 1.1)
        s.label(cx, 506, name, 18.5, INK, True)
        s.label(cx, 527.5, count, 17.5, SLATE)
        s.end()
    spines(s, left, right, top, floor)
    s.line(636, 547, 1012, 547)
    swatch(s, 654, 567, "single", "Single-PK SPJ", 18)
    swatch(s, 654, 596, "topk", "+ Top-K Views", 18)
    swatch(s, 827, 567, "composite", "+ Composite PK", 18)
    swatch(s, 827, 596, "having", "+ HAVING Views", 18)
    s.end()


def timing(s, c6):
    s.group("interleaved")
    heading(s, 1036, 1390, "c", "Timing & Paraphrase", c6["title"])
    s.gradient("mat", "#E4BF86", "#C78F47")
    s.gradient("fixed", "#35977F", "#096D59")
    s.gradient("adaptive", "#507FAB", "#255780")
    s.gradient("explain", "#F8FCFE", "#E4EFF6")
    left, right, top, floor = 1070, 1390, 79, 278
    unit = (floor - 118) / 2
    ticks = [(floor-v*unit, f"{v:.1f}") for v in (0, .5, 1, 1.5, 2)]
    axes(s, left, right, top, floor, ticks)
    for x, paint, name in zip((1103, 1197, 1290), METHODS, ("Mat.", "Fixed", "Adapt.")):
        swatch(s, x, 95, paint, name, 17.5)
    for mid, key in ((1156, "p50"), (1316, "p95")):
        for j, (method, color) in enumerate(zip(METHODS, (DGOLD, DGREEN, DBLUE))):
            v = c6[key + "_ms"][method]
            cx, h = mid + (j-1)*42, v * unit
            s.group(f"{key}-{method}", f"{key} · {method}: {v:g} ms")
            s.column(cx, floor-h, 37, h, url(method))
            s.label(cx, floor-h-13, f"{v:.2f}", 16.5, color, True)
            s.end()
        s.line(mid, floor, mid, floor+5, SLATE, 1.2)
        s.label(mid, 299, f"{key} (ms)", 18.5, INK, True)
    spines(s, left, right, top, floor)
    prefix, values = c6["explain_split"].split(": ", 1)
    s.card(1077.5, 135, 171, 55, 8, url("explain"), "#A5BFCF")
    s.label(1163, 151, prefix+":", 16.5, DBLUE, True)
    s.label(1163, 173, values, 14.5, DBLUE)
    s.end()


def paraphrase(s, par):
    s.group("paraphrase")
    s.line(1036, 318, 1390, 318, HAIR, 1.15)
    s.label(1036, 338, par["title"], 20, MUTED, align="start", italic=True)
    s.gradient("lexical", "#F2D6CA", "#DE9D86")
    s.gradient("cuefree", "#429D83", "#086851")
    left, right, top, floor = 1090, 1390, 356, 575
    unit = (floor - 367) / 100
    axes(s, left, right, top, floor, [(floor-v*unit, v) for v in range(0, 101, 20)])
    s.label(1045, 469, "Retention (%)", 18.5, INK, vertical=True)
    centers = (1165, 1315)
    width = 124
    tops = []
    for cx, key, color, name in zip(centers, ("lexical", "cuefree"),
                                    (DRED, DGREEN), ("Lexical Gate", "Cue-Free Semantic")):
        pct = par[key+"_ret_pct"]
        y = floor - pct * unit
        tops.append(y)
        s.column(cx, y, width, floor-y, url(key), 5)
        s.label(cx, y-16, f"{pct:.1f}% ({par[key+'_frac']})", 19.5, color, True)
        s.rect(cx-55.5, floor-39, 111, 25, WHITE, 12.5,
               "#D08C76" if key == "lexical" else "#A1CFBD", .95)
        s.label(cx, floor-26.5, "FP: " + par[key+"_fp"], 15.7, color, True)
        s.line(cx, floor, cx, floor+5, SLATE, 1.2)
        s.label(cx, 598, name, 17.25, INK, True)
    spines(s, left, right, top, floor)
    # Keep the matched-subset note distinct from the two full-sample fractions.
    start, end = tops[0] - 42, tops[1] + 9
    tip = centers[1] - width/2 - 8
    s.path(f"M1118 {start} C1118 {end+11} 1187 {end} {tip-10} {end}", GREEN, 2.8)
    s.path(f"M{tip} {end} l-13 -5.6 1.6 5.6 -1.6 5.6 Z", fill=GREEN)
    prefix, comparison = par["common14_note"].split(": ", 1)
    s.label(1186, end+36, prefix + ":", 16, DGREEN, True)
    s.label(1186, end+57, comparison, 16, DGREEN, True)
    s.end()


def artwork(data, bounds=()):
    a, b, c6, par = data
    s = SVG(bounds)
    s.rect(0, 0, W, H, WHITE)
    for x in (624, 1024):
        s.line(x, 8, x, 610, "#D6D3C9", 1)
    scaling(s, a)
    workloads(s, a)
    coverage(s, b)
    timing(s, c6)
    paraphrase(s, par)
    return s.html()


def measure(page):
    """Use the browser's Times metrics, including descenders and rotated type."""
    page.evaluate("document.fonts.ready")
    return page.evaluate("""() => {
      const c = document.createElement('canvas').getContext('2d');
      c.textRendering = 'geometricPrecision';
      return [...document.querySelectorAll('svg text')].map(t => {
        const cs = getComputedStyle(t), str = t.textContent;
        c.font = [cs.fontStyle,cs.fontWeight,cs.fontSize,cs.fontFamily].join(' ');
        const m = c.measureText(str), w = t.getComputedTextLength();
        const x = t.x.baseVal[0].value - w*({start:0,middle:0.5,end:1}[cs.textAnchor]);
        const y = t.y.baseVal[0].value;
        const pts = [];
        for (const dx of [-m.actualBoundingBoxLeft, m.actualBoundingBoxRight])
          for (const dy of [-m.actualBoundingBoxAscent, m.actualBoundingBoxDescent])
            pts.push(new DOMPoint(x+dx*w/m.width, y+dy).matrixTransform(t.getCTM()));
        const xs = pts.map(p => p.x), ys = pts.map(p => p.y);
        return [str, Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
      });
    }""")


def check_labels(bounds):
    require(bounds, "Missing SVG text")
    for i, (text, left, top, right, bottom) in enumerate(bounds):
        require(0 < left < right < W and 0 < top < bottom < H, f"Clipped label: {text}")
        require(not re.search(r"V(?:9|10)|Engine|!", text), f"Unexpected label: {text}")
        for other, x, y, r, b in bounds[:i]:
            # Superscripts are part of the same tick label.
            gap = .5 if other == "10" and re.fullmatch("−?[0-4]", text) else 4
            require(max(left-r, x-right, top-b, y-bottom) >= gap,
                    f"Check label spacing: {text} and {other}")


def png_with_dpi(raw):
    """Add a single pHYs record while preserving Chromium's pixel stream."""
    require(raw[:8] == b"\x89PNG\r\n\x1a\n" and
            struct.unpack(">II", raw[16:24]) == (W*SCALE, H*SCALE), "Invalid PNG size")
    dots = round(DPI / .0254)
    chunk = b"pHYs" + struct.pack(">IIB", dots, dots, 1)
    out = bytearray(raw[:8])
    offset = 8
    while offset < len(raw):
        length = struct.unpack_from(">I", raw, offset)[0]
        kind = raw[offset+4:offset+8]
        end = offset + 12 + length
        require(end <= len(raw), "Truncated PNG")
        if kind != b"pHYs":
            out.extend(raw[offset:end])
        if kind == b"IHDR":
            out.extend(struct.pack(">I", 9) + chunk + struct.pack(">I", zlib.crc32(chunk)))
        offset = end
    require(kind == b"IEND" and out.count(b"pHYs") == 1, "PNG resolution check failed")
    return out


def export_pdf(raw, path):
    # Apply one uniform transform to Chromium's vector page and live glyphs.
    with fitz.open(stream=raw, filetype="pdf") as document, fitz.open() as scaled:
        require(len(document) == 1, "Unexpected pagination")
        box = document[0].rect
        require(abs(box.width - .75*W) < .02 and abs(box.height - .75*SHEET_H) < .02,
                f"Unexpected print area {box}")
        dst = scaled.new_page(width=PAPER[0], height=PAPER[1])
        dst.show_pdf_page(dst.rect, document, 0, clip=fitz.Rect(0, 0, W*.75, H*.75))
        scaled.set_metadata({"title": "Figure 5 · DB-Native Scaling, Coverage and Robustness",
                             "creator": Path(__file__).name})
        scaled.save(path, garbage=4, deflate=True)


def verify_pdf(path, bounds):
    pattern = re.compile(r"(?:[A-Z]{6}\+)?TimesNewRomanPS(?:-Bold|-Italic|-BoldItalic)?MT")
    with fitz.open(path) as doc:
        page = doc[0]
        require(len(doc) == 1 and abs(page.rect.width-PAPER[0]) < .001 and
                abs(page.rect.height-PAPER[1]) < .001, f"Wrong paper size {page.rect}")
        operations = [item[0] for item in page.get_bboxlog()]
        require("fill-image" not in operations and not page.get_images(full=True)
                and not any(doc.xref_get_key(i, "Subtype")[1] == "/Image"
                            for i in range(1, doc.xref_length())), "Raster data in PDF")
        require("fill-shade" in operations, "No vector gradients")
        fonts = page.get_fonts(full=True)
        require(fonts, "No live fonts")
        for xref, _, kind, name, *_ in fonts:
            require(pattern.fullmatch(name) and kind in ("TrueType", "Type0") and
                    doc.extract_font(xref)[3], f"Unembedded or unexpected font: {kind} {name}")
        require(all(g[1] > 0 for s in page.get_texttrace() for g in s["chars"]),
                "Missing glyph in PDF")
        rendered = "".join(page.get_text().split())
        expected = "".join("".join(s.split()) for s, *_ in bounds)
        require(rendered == expected, "PDF text differs from the SVG labels")
        print(f"PDF {PAPER[0]:g} × {PAPER[1]:g} pt, 0 images, "
              f"{operations.count('fill-shade')} vector shadings, {len(bounds)} labels")
    rows = subprocess.check_output(["pdffonts", str(path)], text=True, timeout=25).splitlines()[2:]
    require(rows, "pdffonts found no fonts")
    for row in rows:
        fields = row.split()
        require(pattern.fullmatch(fields[0]) and fields[-5] == "yes" and "Type 3" not in row,
                f"Unexpected pdffonts result: {row}")
    print(f"pdffonts verified {len(rows)} embedded TimesNewRomanPS fonts, 0 Type 3, 0 fallback")


def render(folder, data):
    html, png, pdf = [folder / f"{STEM}.{suffix}" for suffix in ("html", "png", "pdf")]
    with sync_playwright() as pw:
        candidates = [pw.chromium.executable_path,
                      "/Applications/Chromium.app/Contents/MacOS/Chromium",
                      "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                      shutil.which("chromium"), shutil.which("google-chrome")]
        if os.environ.get("FIG5_CHROMIUM"):
            candidates = [os.path.expanduser(os.environ["FIG5_CHROMIUM"])]
        binary = next((p for p in candidates if p and Path(p).is_file() and os.access(p, os.X_OK)), None)
        require(binary, "Set FIG5_CHROMIUM to a Chromium executable")
        browser = pw.chromium.launch(headless=True, executable_path=binary, args=[
            "--no-first-run", "--no-default-browser-check", "--disable-background-networking",
            "--disable-component-update", "--force-color-profile=srgb", "--disable-gpu",
            "--num-raster-threads=1"])
        try:
            page = browser.new_page(viewport={"width": W, "height": H},
                                    device_scale_factor=SCALE, offline=True)
            page.set_content(artwork(data))
            bounds = measure(page)
            check_labels(bounds)
            html.write_text(artwork(data, bounds), encoding="utf-8")
            page.set_content(html.read_text(encoding="utf-8"))
            require(measure(page) == bounds, "Label geometry changed after refining gridlines")
            png.write_bytes(png_with_dpi(page.screenshot(type="png", scale="device")))
            print(f"PNG {W*SCALE} × {H*SCALE} px, {DPI} dpi")
            page.add_style_tag(content=f"@page {{size: {W}px {SHEET_H}px}}")
            export_pdf(page.pdf(prefer_css_page_size=True, print_background=True), pdf)
        finally:
            browser.close()
    verify_pdf(pdf, bounds)
    for result in (html, png, pdf):
        result.replace(ROOT / result.name)


def build():
    data = load_data()
    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".fig5-") as folder:
        previous = os.environ.get("TMPDIR")
        os.environ["TMPDIR"] = folder
        try:
            render(Path(folder), data)
        finally:
            if previous is None:
                os.environ.pop("TMPDIR", None)
            else:
                os.environ["TMPDIR"] = previous


if __name__ == "__main__":
    build()
