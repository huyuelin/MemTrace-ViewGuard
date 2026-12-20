#!/usr/bin/env python3
"""Build Figure 3 from the adjacent verified plot data.

Requirements: Python 3.9+, Playwright, Chromium (or Chrome), PyMuPDF, fontTools,
Times New Roman and Poppler's pdffonts. On macOS run
`/usr/bin/python3 -B build_fig3.py`. For a non-system installation set
FIG3_TNR_DIR to the directory containing the four Times New Roman TTFs.
All staging files, including the temporary browser profile, stay here.
"""
from __future__ import annotations

import base64
import json
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import zlib
from dataclasses import dataclass
from html import escape
from pathlib import Path
from xml.etree import ElementTree

import pymupdf as fitz
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
STEM = "fig3_causal_pareto"
W, H, SCALE = 1400, 725, 3
DPI = 600
PAPER = (W*SCALE*72/DPI, H*SCALE*72/DPI)
FONT_DIR = Path(os.getenv("FIG3_TNR_DIR", "/System/Library/Fonts/Supplemental")).expanduser()
INK, MUTED, RULE, IVORY = "#19232D", "#4F6070", "#D1D1C8", "#FAF9F5"
TEAL, FOREST, RED, OCHRE = "#137B65", "#075A4B", "#AF4132", "#935008"
ARMS = ("s1_naive", "blind", "exec_rows", "unified_full", "witness_only")
ARM_LABELS = ("S1+Naive", "Unified Blind", "Exec+Rows", "Unified Full", "Witness-Only")
METHODS = ("pv1", "pv3", "vg")
METHOD_LABELS = ("PV-SQL B=1", "PV-SQL B≤3", "ViewGuard")
PIPES = {"one_shot": "#3D6E96", "mtsql_selfcheck": "#437F76",
         "cqr_rewrite": "#78648F", "coe_edit": "#AE7548"}
WITNESS = {"EMPTY_COLLAPSE": "#B14C39", "DISJOINT_BASE_TABLES": "#356F9C",
           "PUSHDOWN_VIEW_LEAKAGE": "#775784", "SETOP_COMPOSITION_WITNESS": "#B17422",
           "OTHER": "#495D73"}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def finite(n):
    return type(n) in (int, float) and math.isfinite(n)


def validate_counts(record, keys):
    for k in keys:
        check(type(record[k]) is int and record[k] >= 0, f"Invalid count {k}")


def read_data():
    fig = json.loads((ROOT/"vldb_verified_plot_data.json").read_text(encoding="utf-8"))["fig3"]
    a, b, c = fig["panel_a"], fig["panel_b"]["tracks"], fig["panel_c"]["groups"]
    t, pipes, witnesses = a["totals"], a["pipelines"], a["witnesses"]
    check([p["key"] for p in pipes] == list(PIPES), "Unexpected pipeline order")
    check([w["key"] for w in witnesses] == list(WITNESS), "Unexpected witness order")
    validate_counts(t, [k for k in t if not k.endswith("_pct")])
    mappings = {"N":"N", "pass_through":"pass_through", "stage1":"stage1_edits",
                "flagged":"flagged", "s1_fix":"s1_fix", "s3_fix":"s3_fix",
                "rollbacks":"rollbacks", "regressions":"s3_reg"}
    for p in pipes:
        validate_counts(p, (*mappings.values(), "s3_edits"))
        check(p["N"] == p["pass_through"]+p["stage1_edits"]+p["flagged"] > 0 and
              p["stage1_edits"] >= p["s1_fix"] and
              p["s3_fix"]+p["s3_reg"] <= p["s3_edits"] <= p["flagged"]-p["rollbacks"],
              f"Inconsistent pipeline {p['key']}")
    for key, field in mappings.items():
        check(t[key] == sum(p[field] for p in pipes), f"Bad pooled {key}")
    check(t["stage1"] == t["s1_fix"]+t["s1_neu"] and
          t["exact_fixes"] == t["s1_fix"]+t["s3_fix"] and
          t["valid_neutral"] == t["s1_neu"]+t["s3_neu"] and
          t["s3_fix"]+t["s3_neu"]+t["regressions"] == sum(p["s3_edits"] for p in pipes) and
          t["active_total"] == t["stage1"]+t["flagged"] ==
          sum(t[k] for k in ("exact_fixes", "valid_neutral", "abstain", "rollbacks", "regressions")),
          "Unbalanced stages or outcomes")
    for key in ("pass_through", "stage1", "flagged", "active"):
        n = t["active_total" if key == "active" else key]
        check(n > 0 and round(100*n/t["N"], 1) == t[key+"_pct"], f"Bad {key} percentage")
    for row in witnesses:
        validate_counts(row, ("count", "orig_vg_fix"))
        check(0 < row["count"] and row["orig_vg_fix"] <= row["count"], "Bad witness count")
    # The file provides two different margins and no witness x outcome table.
    # Do not apportion the outcomes or treat orig_vg_fix as S3 fixes.
    print("Witness counts / flagged turns:", sum(w["count"] for w in witnesses), "/", t["flagged"],
          "  orig_vg_fix / S3 fixes:", sum(w["orig_vg_fix"] for w in witnesses), "/", t["s3_fix"])
    check(len(b) == 5 and len(c) == 2, "Expected five tracks and two PV-SQL comparisons")
    for track in b:
        g = track["gains_pp"]
        validate_counts(track, ["N"])
        check(track["N"] > 0 and f"(N={track['N']:,})" in track["line2"]
              and type(track["is_single_pipeline"]) is bool and set(g) == set(ARMS)
              and all(finite(v) and 0 <= v for v in g.values()), "Bad five-arm track")
        label = "1-shot" if track["is_single_pipeline"] else f"{len(pipes)}-pipe"
        check(track["line2"].startswith(label+" "), "Pipeline label and significance scope disagree")
        for comp, arm in (("naive", "s1_naive"), ("rows", "exec_rows")):
            prefix = "wit_vs_"+comp
            sig, p = track[prefix+"_sig"], track[prefix+"_p"]
            check(finite(p) and 0 <= p <= 1 and
                  sig is (track["is_single_pipeline"] and p < .05), f"Invalid significance: {prefix}")
            net = (g["witness_only"]-g[arm])*track["N"]/100
            # Each input gain was rounded to four places in percentage points.
            # Compare in task units with the resulting quantization tolerance.
            check(type(track[prefix+"_net"]) is int and
                  abs(net-track[prefix+"_net"]) <= track["N"]*1e-6 + 1e-9,
                  f"Inconsistent task delta: {prefix}")
    for group in c:
        validate_counts(group, ["N", *(m+"_calls" for m in METHODS)])
        check(group["N"] > 0 and f"(N={group['N']:,})" == group["label2"] and
              all(finite(group[m+"_pp"]) for m in METHODS) and
              group["pv1_pp"] < 0 and group["pv3_pp"] < 0 < group["vg_pp"] and
              isinstance(group["p_str"], str) and 0 < float(group["p_str"]) <= 1 and
              finite(group["repair_tok_pct"]) and 0 <= group["repair_tok_pct"] <= 100 and
              type(group["net_vs_pv3"]) is int and
              abs((group["vg_pp"]-group["pv3_pp"])*group["N"]/100 - group["net_vs_pv3"])
              <= group["N"]*1e-6 + 1e-9,
              "Inconsistent PV-SQL comparison")
    return a, b, c


def signed(n, decimals=0):
    return f"{n:+.{decimals}f}".replace("-", "−")


def mix(c1, c2, t):
    return "#" + "".join(f"{round(int(c1[i:i+2],16)*(1-t) + int(c2[i:i+2],16)*t):02x}"
                         for i in (1, 3, 5))


def fmt(value):
    return f"{value:.4f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value)


def attrs(**options):
    return " ".join(f'{k.replace("_","-")}="{escape(fmt(v))}"'
                    for k, v in options.items() if v is not None)


def span(text, color=None, weight=None, style=None, size=None):
    return f'<tspan {attrs(fill=color, font_weight=weight, font_style=style, font_size=size)}>{escape(text)}</tspan>'


class SVG:
    """Small SVG vocabulary. Only paths, shapes, axial shadings and live type."""
    def __init__(self):
        self.body = []
        self.defs = {}
        self.gradient("pill", [(0, "#F7FEFA"), (.44, "#E8F6EF"), (1, "#CCE9DE")], True)
        self.gradient("active", [(0, "#FAF3EA"), (.5, "#FFFCF7"), (1, "#FBF7EF")])
        self.gradient("highway", [(0, "#ACD7CB"), (.12, "#EDF7F0"), (.30, "#C3E7DB"),
                                  (.51, "#D4F0E4"), (.76, "#DFF2ED"), (1, "#9AC7BC")])
        self.gradient("range", [(0, "#516B87"), (.23, "#93ABBE"), (.49, "#D5D5C9"),
                                (.69, "#B7D3C2"), (.88, "#63B59F"), (1, "#157762")])
        self.gradient("gem", [(0, "#2F9D80"), (.48, "#11816B"), (1, "#065848")], True)
        self.gradient("pv1", [(0, "#FFF2E9"), (.56, "#F7D9CC"), (1, "#EFBCA9")], True)
        self.gradient("pv3", [(0, "#DB8564"), (.34, "#BE543D"), (.70, "#AD422F"),
                              (1, "#8E3229")], True)
        self.gradient("vg", [(0, "#36A38B"), (.33, "#12806C"), (.77, "#096554"),
                             (1, "#075243")], True)

    def gradient(self, name, stops, vertical=False):
        if name not in self.defs:
            dest = 'x2="0" y2="1"' if vertical else 'x2="1" y2="0"'
            inner = "".join(f'<stop offset="{v}" stop-color="{color}"/>' for v, color in stops)
            self.defs[name] = f'<linearGradient id="{name}" {dest}>{inner}</linearGradient>'
        return f"url(#{name})"

    def item(self, tag, **options):
        self.body.append(f"<{tag} {attrs(**options)}/>")

    def rect(self, x, y, width, height, fill, r=0, **kw):
        self.item("rect", x=x, y=y, width=width, height=height, rx=r, fill=fill, **kw)

    def line(self, x1, y1, x2, y2, color, width=.85, **kw):
        self.item("line", x1=x1, y1=y1, x2=x2, y2=y2, stroke=color, stroke_width=width, **kw)

    def path(self, d, fill="none", **kw):
        self.item("path", d=d, fill=fill, **kw)

    def txt(self, x, cy, value, size, color=INK, bold=False, at="start",
            italic=False, halo=0, **kw):
        opts = attrs(x=x, y=cy+size*.323, font_size=size, fill=color,
                     font_weight=700 if bold else 400, text_anchor=at,
                     font_style="italic" if italic else None, **kw)
        if halo:
            opts += f' stroke="#fff" stroke-width="{halo}" paint-order="stroke fill"'
        content = "".join(value) if isinstance(value, list) else escape(str(value))
        self.body.append(f"<text {opts}>{content}</text>")

    def pill(self, cx, y, w, h):
        for offset, op in ((2.2, .055), (1.3, .105)):
            self.rect(cx-w/2, y+offset, w, h, "#174D44", h/2, opacity=op)
        self.rect(cx-w/2, y, w, h, "url(#pill)", h/2,
                  stroke="#84B6A5", stroke_width=1, data_pill="true")
        self.line(cx-w/2+h/2, y+1.4, cx+w/2-h/2, y+1.4, "#FFFFFF", .9, opacity=.85)

    def header(self, x, x2, y, badge, title, subtitle):
        self.rect(x, y, 25, 25, INK)
        self.txt(x+12.5, y+11.5, badge, 22, "white", True, "middle")
        self.txt(x+34, y+12.5, title, 21.5, INK, True)
        self.txt(x2-1, y+13.5, subtitle, 16.5, MUTED, False, "end", True)
        self.line(x, y+30, x2, y+30, INK, 1.15)

    def html(self):
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}"
viewBox="0 0 {W} {H}" role="img" aria-labelledby="title desc"
stroke-linecap="round" stroke-linejoin="round">
<title id="title">Live-DB verification, causal decomposition and pinned PV-SQL comparison</title>
<desc id="desc">The dashed lens expands active turns. Paired bars mark the change
between turn counts and witness frequencies. The inner ribbons use a common scale for
witness counts. Only pooled outcomes are available for Stage 3.
Coincident estimates share an x coordinate and are vertically separated.</desc>
<defs>{chr(10).join(self.defs.values())}</defs>
{chr(10).join(self.body)}
</svg>"""
        ElementTree.fromstring(svg)
        return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Figure 3 · Live-DB verification and witness routing</title>
<style>
@page {{ size: {W}px {H}px; margin: 0 }}
html, body {{ margin: 0; width: {W}px; height: {H}px; background: white }}
svg {{ display: block; font-family: "Times New Roman"; font-synthesis: none;
       text-rendering: geometricPrecision; print-color-adjust: exact;
       -webkit-print-color-adjust: exact }}
</style></head><body>{svg}</body></html>
"""


@dataclass(frozen=True)
class Band:
    top: float
    height: float

    @property
    def bottom(self):
        return self.top+self.height

    @property
    def mid(self):
        return self.top+self.height/2

    def split(self, counts):
        check(all(n >= 0 for n in counts) and sum(counts) > 0, "Empty flow partition")
        unit = self.height/sum(counts)
        return [Band(self.top+sum(counts[:i])*unit, n*unit) for i, n in enumerate(counts)]


def stack(counts, y1, y2, label_heights, gutter, line_gap):
    """Largest common count-to-height ratio with legible inter-label spacing."""
    def place(scale):
        bands = []
        for i, n in enumerate(counts):
            h = scale*n
            mid = y1+max(h, label_heights[i])/2
            if i:
                prev = bands[-1]
                mid = max(mid, prev.bottom+gutter+h/2,
                          prev.mid+(label_heights[i-1]+label_heights[i])/2+line_gap)
            bands.append(Band(mid-h/2, h))
        return bands
    lo, hi = 0., (y2-y1)/sum(counts)
    for _ in range(48):
        mid = (lo+hi)/2
        last = place(mid)[-1]
        if last.mid+max(last.height, label_heights[-1])/2 <= y2:
            lo = mid
        else:
            hi = mid
    check(lo > 0, "Insufficient vertical space for labels")
    return place(lo)


def node(s, x, w, b, color):
    """White keyline behind each node preserves the width of tiny flows."""
    if not b.height:
        return
    fill = s.gradient("n"+color[1:], [(0, mix(color, "#FFFFFF", .19)), (.45, color),
                                      (1, mix(color, "#0B2130", .12))])
    r = min(2, b.height/4)
    s.rect(x-.95, b.top-.95, w+1.9, b.height+1.9, "white", r+.8)
    s.rect(x, b.top, w, b.height, fill, r, data_node="true")
    if b.height > 4:
        s.line(x+1, b.top+1.4, x+1, b.bottom-1.4, "white", .75, opacity=.34)


def ribbon(s, x1, x2, left, right, color1, color2, opacity, count, bow=.46, soft=False,
           unit="turns"):
    """Match both end widths exactly, with a horizontal tangent at each port."""
    if left.height == 0 and right.height == 0:
        return
    check(x2 > x1 and min(left.height, right.height, count) > 0, "Invalid ribbon geometry")
    mid = mix(color1, color2, .5)
    if soft:
        # Reserve two light regions for the routing and path labels. The
        # intervening bend changes hue where the curves are unobscured.
        stops = [(0, color1), (.10, mix(color1, "#FFFFFF", .71)),
                 (.27, mix(color1, "#FFFFFF", .74)), (.47, mix(mid, "#FFFFFF", .18)),
                 (.57, color2), (.76, mix(color2, "#FFFFFF", .68)),
                 (.91, mix(color2, "#FFFFFF", .67)), (1, color2)]
    else:
        stops = [(0, color1), (.17, mix(color1, "#FFFFFF", .16)),
                 (.40, mix(mid, "#FFFFFF", .56)), (.63, mix(color2, "#FFFFFF", .36)),
                 (.86, mix(color2, "#FFFFFF", .12)), (1, color2)]
    fill = s.gradient("r"+color1[1:]+color2[1:]+str(int(soft)), stops)
    dx = (x2-x1)*bow
    a, b = x1+dx, x2-dx
    shape = (f"M{x1} {left.top:.4f} C{a:.3f} {left.top:.4f} {b:.3f} {right.top:.4f} {x2} {right.top:.4f}"
             f" V{right.bottom:.4f} C{b:.3f} {right.bottom:.4f} {a:.3f} {left.bottom:.4f} {x1} {left.bottom:.4f} Z")
    s.path(shape, fill, fill_opacity=opacity, stroke=mid, stroke_opacity=opacity*.64,
           stroke_width=.38, data_count=count, data_unit=unit)
    if min(left.height, right.height) > 7:
        # A fine inset glint distinguishes adjoining streams in print.
        s.path(f"M{x1} {left.top+1:.4f} C{a:.3f} {left.top+1:.4f} "
               f"{b:.3f} {right.top+1:.4f} {x2} {right.top+1:.4f}",
               stroke="#FFFFFF", stroke_width=.65, stroke_opacity=.49)


def arrow(s, x1, x2, y, color="#92998F", width=.9):
    s.line(x1, y, x2-1, y, color, width)
    s.path(f"M{x2-5} {y-3} L{x2} {y} L{x2-5} {y+3}", stroke=color, stroke_width=width)


def panel_a(s, data, model):
    pipes, t, ws = data["pipelines"], data["totals"], data["witnesses"]
    n, active = t["N"], t["active_total"]
    flagged, local = t["flagged"], t["stage1"]
    counts = [w["count"] for w in ws]
    total_w = sum(counts)
    outcomes = [t[k] for k in ("exact_fixes", "valid_neutral", "abstain", "rollbacks", "regressions")]
    fast = [t["s1_fix"], t["s1_neu"], 0, 0, local-t["s1_fix"]-t["s1_neu"]]
    stage3 = [n1-n2 for n1, n2 in zip(outcomes, fast)]
    check(sum(stage3) == flagged, "Stage 3 imbalance")
    positive = sum(p["s1_fix"]+p["s3_fix"] > p["s3_reg"] for p in pipes)
    pass_label = f"{t['pass_through']:,} ({t['pass_through_pct']:.1f}% · 0 calls)"
    s.body.append('<g id="routing">')
    s.header(10, 1390, 5, "a",
             f"Live-DB Verification & Witness Routing Flow (Blind Reserve-61 · {model} · N = {n:,})",
             f"{t['pass_through_pct']:.1f}% zero-call pass-through · {t['active_pct']:.1f}% active lens expanded")
    s.rect(10, 41, 1380, 275, IVORY, 4, stroke=RULE)
    x0, x1, x2, x3, w = 149, 363, 796, 1110, 17
    rail, gap = 8, 3
    freq_l = x1+w+gap
    freq_r = round(x2+(x3-x2)*.425)
    pool_x = freq_r+rail+gap
    for x, label in [(x0, f"1. Agent Pipelines ({n:,})"), (438, "2. Stage 1–2 Routing"),
                    (x2, f"3. Active Witness / Path ({active:,})"), (1207, "4. Verified Outcome")]:
        s.txt(x, 55.2, label, 17.5, INK, True, "middle")
    for l, r in [(270, 327), (553, 646), (970, 1070)]:
        arrow(s, l, r, 55.2)
    lens = x1+w/2
    s.rect(lens, 126, 1383-lens, 184, "url(#active)", 7,
           stroke="#BD9A77", stroke_width=1, stroke_dasharray="5 4")
    # Break the upper rule around both captions to keep the narrow S1 lane clear.
    s.rect(386, 118, 340, 16, IVORY, 4)
    s.rect(974, 118, 402, 16, IVORY, 4)
    s.txt(394, 126, [span(f"Expanded {t['active_pct']:.1f}% Active Lens", OCHRE, 700),
                   span(f" ({active:,} / {n:,} turns)", MUTED)], 16.2)
    s.txt(1370, 126, f"{total_w:,} witness counts · S3 outcomes pooled over {flagged:,} flagged turns",
          15.2, MUTED, False, "end", True)

    # Each column is an independent scale. At the source every turn has the
    # same width, including pass-through. The second column magnifies the lens.
    mint, gold, rust, steel = "#488A7C", "#C1842B", "#BD523F", "#59778A"
    out_colors = [TEAL, "#457E9F", "#8494A7", "#C1802B", "#BD4939"]
    out_ink = [FOREST, "#285F80", "#45586C", OCHRE, RED]
    sources = stack([p["N"] for p in pipes], 70, 303, [32]*len(pipes), 10, 3)
    highway = Band(70, 46*t["pass_through"]/n)
    end_nodes = stack(outcomes, 144, 303, [30, 30, 30, 14, 14], 7, 7)
    # The three active-turn columns use the same scale wherever possible.
    k = end_nodes[0].height/outcomes[0]
    ast = Band(end_nodes[0].mid-local*k/2, local*k)
    flags = Band(300-flagged*k, flagged*k)
    witness_nodes = stack(counts, 174, 304, [15.4]*len(ws), 6.5, 5.2)
    # Two distinct units: the paired rails have a visible white break.
    # Each witness keeps its exact width all the way from the frequency
    # inlet to the outlet. Neither turn margin is split by tag frequencies.
    freq_height = sum(b.height for b in witness_nodes)
    frequency = Band(flags.mid-freq_height/2, freq_height)
    route_nodes = [highway, ast, flags]
    route_fields = ["pass_through", "stage1_edits", "flagged"]
    left_parts = [band.split([p[key] for key in route_fields]) for band, p in zip(sources, pipes)]
    right_parts = [band.split([p[key] for p in pipes]) for band, key in zip(route_nodes, route_fields)]
    for j, (destination, opacity) in enumerate([(mint, .38), (gold, .85), (rust, .66)]):
        for i, p in enumerate(pipes):
            tone = mix(PIPES[p["key"]], destination, .08 if j==0 else .89)
            ribbon(s, x0+w, x1, left_parts[i][j], right_parts[j][i], tone,
                   destination, opacity, p[route_fields[j]], .49)
    # Pass-through is one continuous lane from routing to unchanged output.
    s.rect(x1+w, highway.top, x3-x1-w, highway.height, "url(#highway)",
           data_count=t["pass_through"], data_unit="turns")
    for yy in (highway.top, highway.bottom):
        s.line(x1+w, yy, x3, yy, "#96BCB2", .6)
    ribbon(s, x1+w, x2, ast, ast, gold, gold, .63, local, soft=True)
    for a0, b0, record in zip(frequency.split(counts), witness_nodes, ws):
        color = WITNESS[record["key"]]
        ribbon(s, freq_l+rail, x2, a0, b0, rust, color, .61, record["count"], .52, True, "witnesses")
        ribbon(s, x2+w, freq_r, b0, a0, color, steel, .66, record["count"], .49, unit="witnesses")
    # Only the two observed source stages feed the verified outcomes.
    end_parts = [b.split([f, v]) for b, f, v in zip(end_nodes, fast, stage3)]
    for i, (a0, b0) in enumerate(zip(ast.split(fast), flags.split(stage3))):
        if fast[i]:
            ribbon(s, x2+w, x3, a0, end_parts[i][0], gold, out_colors[i], .78, fast[i], .48)
        if stage3[i]:
            ribbon(s, pool_x+rail, x3, b0, end_parts[i][1],
                   mix(steel, out_colors[i], .63), out_colors[i], .76, stage3[i], .48)
    for p, band in zip(pipes, sources):
        node(s, x0, w, band, PIPES[p["key"]])
        s.txt(x0-11, band.mid-8, p["label"], 17.7, INK, True, "end")
        s.txt(x0-11, band.mid+9.5, f"N={p['N']:,} · {p['flagged']:,} flagged", 14.8, MUTED, False, "end")
    for x in (x1, x3):
        node(s, x, w, highway, mint)
    node(s, x1, w, ast, gold)
    node(s, x1, w, flags, rust)
    node(s, x2, w, ast, gold)
    node(s, freq_l, rail, frequency, "#D5957C")
    node(s, freq_r, rail, frequency, "#93A4AE")
    node(s, pool_x, rail, flags, steel)
    for r, b in zip(ws, witness_nodes):
        node(s, x2, w, b, WITNESS[r["key"]])
    for b, color in zip(end_nodes, out_colors):
        node(s, x3, w, b, color)

    route_x, result_x = freq_l+rail+10, x3+w+11
    for x, heading in ((route_x, "Pass-Through (|W|=0):"), (result_x, "Unchanged Verbatim")):
        s.txt(x, highway.mid-8.5, heading, 17, FOREST, True, halo=2)
        s.txt(x, highway.mid+9, pass_label, 15.5, "#28594F", halo=2)
    s.txt(837, highway.mid, [span("Zero-Call Highway", FOREST, 700),
                            span(" (draft returned byte-identically)", "#28594F", 400, "italic")],
          17, at="middle", halo=2.1)
    arrow(s, 589, 641, highway.mid, "#628F84", 1.2)
    arrow(s, 1030, 1082, highway.mid, "#628F84", 1.2)
    for b, label, num, pct, calls, color in [
        (ast, "Stage-1 Fast-Commit", local, t["stage1_pct"], "0 calls", OCHRE),
        (flags, "Witness Flagged", flagged, t["flagged_pct"], "1 call", RED)]:
        s.txt(route_x, b.mid-8.7, label+":", 17.1, color, True, halo=2.5)
        s.txt(route_x, b.mid+9.1, f"{num:,} ({pct:.1f}% · {calls})", 15.8, INK, halo=2.5)
    s.txt(x2-11, ast.mid, f"Local AST Fast-Commit ({local:,})", 15.9, OCHRE, True, "end", halo=2.5)
    for record, band in zip(ws, witness_nodes):
        ink = mix(WITNESS[record["key"]], INK, .23)
        s.txt(x2-11, band.mid, f"{record['label']} ({record['count']:,})", 16, ink, True, "end", halo=2.55)
    s.txt((freq_r+pool_x+rail)/2, min(flags.top, frequency.top)-10.5, "Pooled S3",
          14.6, MUTED, True, "middle", halo=2.3)
    details = [(signed(outcomes[0]), f"{fast[0]} S1 + {stage3[0]} S3"),
               (str(outcomes[1]), f"{fast[1]} S1 + {stage3[1]} S3"),
               (str(outcomes[2]), "safe keep")]
    for i, label in enumerate(("Exact Fixes", "Valid Neutral Edits", "Abstain Verbatim")):
        b = end_nodes[i]
        s.txt(result_x, b.mid-8, label, 16.9, out_ink[i], True)
        s.txt(result_x, b.mid+8.7, [span(details[i][0], out_ink[i], 700),
                                  span(f" ({details[i][1]})", MUTED)], 15.6)
    for i, title, note in [(3, "Atomic Rollback", "Prop. 2 saved"), (4, "Regressions", f"{fast[4]} S1 + {stage3[4]} S3")]:
        s.txt(result_x, end_nodes[i].mid, [span(f"{title}: {outcomes[i]}", out_ink[i], 700),
                                         span(f" ({note})", out_ink[i])], 15.1)
    s.pill(W/2, 322, 944, 27)
    s.txt(W/2, 335.5, [
        span("Pooled Blind Reserve-61 Impact:  ", FOREST),
        span(f"{signed(t['exact_fixes'])} Exact Fixes", FOREST), span("  :  ", MUTED),
        span(f"{signed(-t['regressions'])} Regressions", RED),
        span(f"  ({signed(t['exact_fixes']-t['regressions'])} Net · {positive}/{len(pipes)} Pipelines Positive · "
             f"{t['rollbacks']} Atomic Rollbacks)", FOREST)], 17, FOREST, True, "middle")
    s.body.append("</g>")


def marker(s, arm, x, y, gain=None):
    """Use the same glyphs for the legend and data, with paper-white keylines."""
    s.body.append(f'<g {attrs(data_arm=arm, data_gain_pp=gain)}>')
    if gain is not None:
        label = ARM_LABELS[ARMS.index(arm)]
        s.body.append(f"<title>{label} {signed(gain, 4)} pp</title>")

    def polygon(d, edge, fill):
        s.path(d, fill, stroke="white", stroke_width=6)
        s.path(d, fill, stroke=edge, stroke_width=2.35)
    if arm == "s1_naive":
        polygon(f"M{x-5.5} {y-5.5} h11 v11 h-11 Z", "#364E62", "white")
    elif arm == "blind":
        polygon(f"M{x} {y-7} l7 7 -7 7 -7 -7 Z", "#766083", "white")
    elif arm == "unified_full":
        polygon(f"M{x} {y-6.85} l6.65 12 h-13.3 Z", "#BB7723", "#FFF4D9")
    elif arm == "exec_rows":
        s.item("circle", cx=x, cy=y, r=6.7, fill="#26689A", stroke="white", stroke_width=2)
    elif arm == "witness_only":
        s.item("circle", cx=x, cy=y, r=8.6, fill="url(#gem)", stroke="white", stroke_width=2.1)
        s.path(f"M{x-5.3} {y-2.9} a6.1 6.1 0 0 1 8.9 -2.05",
               stroke="#DCFFF5", stroke_width=.8, opacity=.56)
    else:
        raise ValueError(arm)
    s.body.append("</g>")


def panel_b(s, tracks):
    s.body.append('<g id="decomposition">')
    L, R, top, base = 10, 817, 426, 673
    zero, end, table = 196, 634, 647
    step = (base-top)/len(tracks)
    maximum = max(max(r["gains_pp"].values()) for r in tracks)
    ceiling = math.ceil((maximum+.065)*10)/10
    def x(v):
        return zero+(end-zero)*v/ceiling

    s.header(L, R, 358, "b", "Unconfounded Five-Arm Causal Decomposition", "identical prompt & flagged subset")
    for pos, key, label in zip((24, 136, 272, 398, 529), ARMS, ARM_LABELS):
        marker(s, key, pos, 407.5)
        primary = key == "witness_only"
        s.txt(pos+14, 407.5, label, 16.6, FOREST if primary else INK, primary)
    s.txt((table+R)/2, 399.5, "Wit-Only net vs.", 15.9, INK, True, "middle")
    col_x = tuple(table+(R-table)*part+12 for part in (.25,.75))
    for xx, label in zip(col_x, ("Naive", "Rows")):
        s.txt(xx-12, 415.7, label, 15.9, MUTED, False, "middle", True)
    s.rect(L, top, R-L, base-top, IVORY, 3.5)
    for i in range(1, len(tracks), 2):
        s.rect(L, top+i*step, R-L, step, "#F0EEE7")
    s.rect(L, top, R-L, base-top, "none", 3.5, stroke=RULE, stroke_width=1)
    s.line(table, top, table, base, "#C3C8BE", 1.1)
    s.line(zero, top, zero, base, "#6B7780", 1.25)
    s.line(zero, base, table, base, "#495966", 1.25)
    for i in range(math.floor(ceiling*2)+1):
        v = i/2
        xx = x(v)
        if i:
            s.line(xx, top+2, xx, base, "#CFCFC4", .95, stroke_dasharray="2.4 3.9")
        s.line(xx, base, xx, base+5.5, "#495966", 1.1)
        s.txt(xx, 690, "0" if v == 0 else f"{v:.1f}", 16, MUTED, at="middle")
    for i, r in enumerate(tracks):
        s.body.append(f'<g id="track-{i+1}">')
        mid = top+(i+.5)*step
        g = r["gains_pp"]
        tied_end = sum(v == g["witness_only"] for v in g.values()) > 1
        y = mid if tied_end else mid+5.1
        s.txt(zero-13, mid-8.7, r["line1"], 16.2, INK, True, "end")
        s.txt(zero-13, mid+9.4, r["line2"], 15.8, MUTED, False, "end")
        lo, hi = x(min(g.values())), x(max(g.values()))
        witness = x(g["witness_only"])
        s.rect(lo, y-4.9, hi-lo, 9.8, "#D8DCD7", 3, opacity=.58)
        s.rect(lo, y-3.75, witness-lo, 7.5, "url(#range)", 2)
        # On the Coder track the amber triangle extends beyond the emerald dot.
        if witness < hi:
            tail = s.gradient("tail", [(0, "#21836D"), (.58, "#D3CBA6"), (1, "#C78B41")])
            s.rect(witness, y-3.75, hi-witness, 7.5, tail)
        s.line(lo, y-3, hi, y-3, "white", .65, opacity=.54)
        # Tie dodge acts solely on y. Every x uses the unrounded JSON gain.
        points = {}
        center = mid if tied_end else mid+1.5
        for v in sorted(set(g.values())):
            same = [a for a in ARMS if g[a] == v]
            check(len(same) <= 2, "More than two tied markers")
            if len(same) == 2:
                if "witness_only" in same:
                    same.reverse()
                s.line(x(v), center-11.15, x(v), center+11.15, "#809091", 1.7)
            for j, key in enumerate(same):
                points[key] = (x(v), y if len(same)==1 else center+22.3*(j-.5))
        for key, (xx, yy) in points.items():
            marker(s, key, xx, yy, g[key])
        wx, wy = points["witness_only"]
        value = signed(g["witness_only"], 2)
        if wy == y:
            # Keep the upper label clear of the jewel and nearby tied markers.
            s.txt(wx, y-17.8, value, 17.4, FOREST, True, "middle", halo=2.45)
        else:
            s.txt(wx+14, wy, value, 17.4, FOREST, True, halo=2.45)
        if i == 1:
            tx, ty = points["unified_full"]
            delta = round((g["unified_full"]-g["witness_only"])*r["N"]/100)
            label_x = table-12
            x0 = wx+30
            ex, ey = tx+5.3, ty+9.3
            s.path(f"M{x0} {mid+10} C{x0-21} {mid+21} {ex+29} {mid+24} {ex+5} {ey+2}",
                   stroke="#A96116", stroke_width=1.45)
            s.path(f"M{ex} {ey} l8.6 -.1 -2.3 5.6 Z", "#A96116")
            s.txt(label_x, mid, f"{signed(delta)} tasks dilution", 15.3, OCHRE, True, "end", True, halo=2.3)
        for xx, comp in zip(col_x, ("naive", "rows")):
            prefix = "wit_vs_"+comp
            sig = r[prefix+"_sig"]
            net = r[prefix+"_net"]
            text = signed(net)+("*" if sig else "")
            # Hang the star outside the common right edge of the digits.
            number_size = 18.4
            s.txt(xx+(number_size/2 if sig else 0), mid, text, number_size,
                  FOREST if sig else "#324557", sig, "end", data_comparison=comp)
        s.body.append("</g>")
    s.txt((zero+table)/2, 711, "Strict EX gain over Stage 1 (pp)", 17.3, INK, True, "middle")
    s.txt(R, 710.5, "* single-pipe p<0.05 (Table 5)", 15.2, MUTED, False, "end", True)
    s.body.append("</g>")


EDGES = {"pv1":"#BA5141", "pv3":"#99392B", "vg":"#066251"}


def bar(s, key, cx, w, zero, tip):
    """The free end is rounded. Each bar meets the baseline with square corners."""
    x = cx-w/2
    sign = 1 if tip > zero else -1
    r = min(4.1, abs(tip-zero)/3)
    def outline(inset):
        left, right, cap = x+inset, x+w-inset, tip-sign*inset
        return (f"M{left} {zero} V{cap-sign*r} Q{left} {cap} {left+r} {cap}"
                f" H{right-r} Q{right} {cap} {right} {cap-sign*r} V{zero}")
    s.path(outline(0)+" Z", f"url(#{key})", stroke=EDGES[key], stroke_width=1.2, data_method=key)
    s.path(outline(1.55), stroke="white", stroke_width=.8, opacity=.32)


def panel_c(s, groups, model):
    s.body.append('<g id="pinned-comparison">')
    L, R, top, base = 841, 1390, 426, 673
    s.header(L, R, 358, "c", "vs. Pinned PV-SQL (ACL'26)", f"same {model} drafts · bar = calls")
    for xx, key, label in zip((900, 1061, 1222), METHODS, METHOD_LABELS):
        s.rect(xx, 401, 19, 13, f"url(#{key})", 2, stroke=EDGES[key], stroke_width=1.25)
        s.txt(xx+26, 407.5, label, 16.6, FOREST if key=="vg" else INK, key=="vg")
    axis = L+52
    s.rect(axis, top, R-axis, base-top, IVORY, 3.5, stroke=RULE)
    group_w = (R-axis)/len(groups)
    s.line(axis+group_w, top+7, axis+group_w, base-6, RULE, .85)
    extent = math.ceil(max(abs(g[key+"_pp"]) for g in groups for key in METHODS))
    # Fit the full tick interval and leave clearance at both extremes for the
    # pp labels, including the highest positive bar below the callout.
    callout_height, top_pad, cap_gap = 40, 6, 20
    plot_top = top+top_pad+callout_height+8
    upper = max(g[m+"_pp"] for g in groups for m in METHODS)
    lower = min(g[m+"_pp"] for g in groups for m in METHODS)
    # Constrain the available height by the labeled extrema and full ticks.
    constraints = ((extent, 6), (upper, cap_gap))
    unit = min((base-plot_top-p1-p2)/(v1+v2)
               for v1, p1 in constraints for v2, p2 in ((extent, 6), (-lower, cap_gap)))
    origin = plot_top+max(v*unit+pad for v, pad in constraints)
    check(unit > 0, "Insufficient space for PV-SQL bars")
    def y(v):
        return origin-v*unit
    for t in range(-extent, extent+1):
        if t and t > -extent:
            s.line(axis+1, y(t), R-1, y(t), "#D1D2CA", .9, stroke_dasharray="2.4 3.6")
        s.line(axis-5, y(t), axis, y(t), "#50616F", 1.05)
        s.txt(axis-10, y(t), str(t).replace("-", "−"), 16, MUTED, at="end")
    s.line(axis, y(extent), axis, base, "#5F6B75", 1.2)
    axis_x, axis_y = L+9, (base+y(extent))/2
    s.txt(axis_x, axis_y, "Strict EX vs. Base (pp)", 17, INK, True, "middle",
          transform=f"rotate(-90 {axis_x} {axis_y})")
    for i, g in enumerate(groups):
        s.body.append(f'<g id="pv-group-{i+1}">')
        cx = axis+group_w*(i+.5)
        s.pill(cx, top+top_pad, group_w*.91, callout_height)
        s.txt(cx, top+17.5, f"{signed(g['net_vs_pv3'])} tasks", 18.1, FOREST, True, "middle")
        s.txt(cx, top+34.9, [span(f"(p={g['p_str']}) · ", "#294F48"),
                           span(f"{g['repair_tok_pct']:.0f}%", FOREST, 700),
                           span(" repair tokens", "#294F48")], 15, at="middle")
        for j, m in enumerate(METHODS):
            xx = cx+(j-1)*group_w*.276
            gain = g[m+"_pp"]
            tip = y(gain)
            s.body.append(f'<g {attrs(data_gain_pp=gain, data_calls=g[m+"_calls"])}>')
            s.body.append(f"<title>{METHOD_LABELS[j]} {signed(gain, 4)} pp</title>")
            bar(s, m, xx, group_w*.236, origin, tip)
            cy = (origin+tip)/2
            text = "#902F23" if m=="pv1" else "white"
            s.txt(xx, cy-7.7, str(g[m+"_calls"]), 17.4, text, True, "middle", data_call_text="true")
            s.txt(xx, cy+8.9, "calls", 15, text, True, "middle", data_call_text="true")
            s.txt(xx, tip+(-11.8 if gain>0 else 11.8), signed(gain, 2), 18,
                  FOREST if gain>0 else "#A03E2E", True, "middle", halo=2.4)
            s.body.append("</g>")
        s.txt(cx, 690.1, g["label1"], 17.1, INK, True, "middle")
        s.txt(cx, 710.5, g["label2"], 16, MUTED, False, "middle")
        s.body.append("</g>")
    s.line(axis, origin, R, origin, INK, 1.8)
    s.body.append("</g>")


def document():
    a, b, c = read_data()
    # Only panel b carries the name of the shared model. Verify the cross-panel
    # sample sizes before using that name in the other two headers.
    model = b[0]["line1"].partition(" · ")[2]
    check(model and all(r["line1"].endswith(" · "+model) for r in b[:3]) and
          b[0]["N"] == c[0]["N"] and b[2]["N"] == a["totals"]["N"] and
          all(r["N"] == c[1]["N"] for r in a["pipelines"]), "Model or sample size mismatch")
    s = SVG()
    s.rect(0, 0, W, H, "white")
    panel_a(s, a, model)
    s.line(829, 357, 829, 716, RULE, .9)
    panel_b(s, b)
    panel_c(s, c, model)
    return s.html()


def load_fonts(page):
    # Reuse one font instance per style. The HTML contains no copied font files.
    faces = {}
    for suffix, weight, style in [("", 400, "normal"), (" Bold", 700, "normal"),
                                (" Italic", 400, "italic"), (" Bold Italic", 700, "italic")]:
        path = FONT_DIR/f"Times New Roman{suffix}.ttf"
        check(path.is_file(), f"Missing {path}. Set FIG3_TNR_DIR to the Times New Roman directory.")
        faces[str(weight)+style] = TTFont(path)
        page.evaluate("""async ([bytes, weight, style]) => {
            const face = new FontFace('Times New Roman',
                'url(data:font/ttf;base64,' + bytes + ')', {weight: String(weight), style});
            document.fonts.add(await face.load());
        }""", [base64.b64encode(path.read_bytes()).decode("ascii"), weight, style])
    page.evaluate("document.fonts.ready")
    return faces


def print_halos(page, faces):
    """Skia turns stroked SVG text into Type 3 fonts. Paint only the white
    underlay as a path using the browser's actual kerned glyph origins. The
    foreground keeps a single searchable instance of each Times label.
    """
    labels = page.evaluate("""() => [...document.querySelectorAll('text[stroke]')].map(el => {
        const runs = el.children.length ? [...el.children] : [el];
        return runs.flatMap(run => {
            const style = getComputedStyle(run);
            const text = run.textContent;
            if (text.length !== run.getNumberOfChars()) throw Error('Ambiguous halo: '+text);
            return [...text].map((letter,i) => {
                const pt = run.getStartPositionOfChar(i);
                return [style.fontWeight+style.fontStyle, parseFloat(style.fontSize),letter,pt.x,pt.y];
            });
        });
    })""")
    pens = {key:(face.getGlyphSet(), face.getBestCmap(), face["head"].unitsPerEm)
            for key, face in faces.items()}
    outlines = []
    for label in labels:
        parts = []
        for key, sz, ch, x, y in label:
            glyphs, cmap, em = pens[key]
            pen = SVGPathPen(glyphs, ntos=lambda v: fmt(round(v, 3)))
            glyphs[cmap[ord(ch)]].draw(TransformPen(pen, (sz/em, 0, 0, -sz/em, x, y)))
            parts.append(pen.getCommands())
        outlines.append("".join(parts))
    page.evaluate("""paths => [...document.querySelectorAll('text[stroke]')].forEach((el,i) => {
        const path=document.createElementNS(el.namespaceURI,'path');
        path.setAttribute('d',paths[i]);
        path.setAttribute('fill','none');
        for(const attr of ['stroke','stroke-width']) {
            path.setAttribute(attr,el.getAttribute(attr));
            el.removeAttribute(attr);
        }
        el.before(path);
    })""", outlines)


def audit_layout(page):
    # SVG getBBox uses full line boxes. Measure the ink for adjacent baselines,
    # including the white halos, variable-weight spans and marker keylines.
    issues = page.evaluate("""() => {
        const ctx = document.createElement('canvas').getContext('2d');
        const issues = [];
        function contained(box, container, minGap, label) {
            const c = container.getBoundingClientRect();
            if (Math.min(box.x-c.left, c.right-box.X, box.y-c.top, c.bottom-box.Y)<minGap)
                issues.push('Insufficient space in '+label+' for '+box.t);
        }
        const rows = [...document.querySelectorAll('svg text')].map(el => {
            const r = el.getBoundingClientRect(), t = el.textContent;
            if (el.hasAttribute('transform'))
                return {t, x:r.left, y:r.top, X:r.right, Y:r.bottom};
            const pad = +el.getAttribute('stroke-width')/2, y = +el.getAttribute('y');
            const runs = el.children.length ? [...el.children] : [el];
            const sizes = runs.map(run => {
                const st = getComputedStyle(run);
                ctx.font = st.fontStyle+' '+st.fontWeight+' '+st.fontSize+' "Times New Roman"';
                return ctx.measureText(run.textContent);
            });
            const box = {t, x:r.left-pad, X:r.right+pad,
                         y:y-Math.max(...sizes.map(m=>m.actualBoundingBoxAscent))-pad,
                         Y:y+Math.max(...sizes.map(m=>m.actualBoundingBoxDescent))+pad};
            if (el.dataset.callText)
                contained(box,el.parentNode.querySelector('path[data-method]'),3,'bar');
            for(const pill of document.querySelectorAll('[data-pill]')){
                const p = pill.getBoundingClientRect();
                if (p.top < y && y < p.bottom && r.left < p.right && r.right > p.left)
                    contained(box,pill,2,'pill');
            }
            return box;
        });
        for (const mark of document.querySelectorAll('g[data-arm],rect[data-node]')) {
            const r = mark.getBoundingClientRect();
            const pad = mark.dataset.node ? .95 : (mark.querySelector('circle') ? 1.05 : 3);
            rows.push({t:mark.dataset.arm || 'flow node', x:r.left-pad, X:r.right+pad,
                       y:r.top-pad, Y:r.bottom+pad});
        }
        for (const [index,a] of rows.entries()) {
            if(a.x < 0 || a.y < 0 || a.X > innerWidth || a.Y > innerHeight)
                issues.push('Clipped: '+a.t);
            for(const b of rows.slice(0,index)) {
                if (Math.min(a.X,b.X) - Math.max(a.x,b.x) > 0.25 &&
                    Math.min(a.Y,b.Y) - Math.max(a.y,b.y) > 0.25)
                    issues.push('Layout collision: '+a.t+' / '+b.t);
            }
        }
        return issues;
    }""")
    check(not issues, "; ".join(issues))


def png_at_print_density(raw):
    # Replace pHYs only. The original 3x screenshot pixels stay intact.
    check(raw.startswith(b"\x89PNG\r\n\x1a\n") and
          struct.unpack_from(">II", raw, 16) == (W*SCALE, H*SCALE), "Wrong screenshot dimensions")
    ppm = round(DPI/.0254)
    phys = b"pHYs"+struct.pack(">IIB", ppm, ppm, 1)
    chunk = struct.pack(">I", 9)+phys+struct.pack(">I", zlib.crc32(phys))
    pieces, pos = [raw[:8]], 8
    while pos < len(raw):
        length = 12+struct.unpack_from(">I", raw, pos)[0]
        kind = raw[pos+4:pos+8]
        check(pos+length <= len(raw), "Truncated PNG")
        if kind != b"pHYs":
            pieces.append(raw[pos:pos+length])
        if kind == b"IHDR":
            pieces.append(chunk)
        pos += length
    return b"".join(pieces)


def vector_page(raw, target):
    # Chromium rounds print dimensions to whole printer units. Trim only that
    # overhang, placing the original page as one vector Form XObject.
    box = fitz.Rect(0, 0, W*.75, H*.75)
    with fitz.open(stream=raw, filetype="pdf") as source, fitz.open() as pdf:
        check(len(source) == 1 and abs(source[0].rect.width-box.width) < 1
              and abs(source[0].rect.height-box.height) < 1, "Unexpected print dimensions")
        # Some Poppler backends use the preceding stroke opacity when painting
        # a gradient. Skia's fill-only states leave it implicit. Match the two
        # alphas there and preserve every explicitly defined stroke state.
        for xref in range(1, source.xref_length()):
            kind, alpha = source.xref_get_key(xref, "ca")
            if kind in ("float", "real", "int") and source.xref_get_key(xref, "CA")[0]=="null":
                source.xref_set_key(xref, "CA", alpha)
        page = pdf.new_page(width=PAPER[0], height=PAPER[1])
        page.show_pdf_page(page.rect, source, 0, clip=box, keep_proportion=False)
        pdf.set_metadata({"title":"Figure 3 - Live-DB verification and witness routing",
                          "creator":Path(__file__).name})
        pdf.save(target, deflate=True, garbage=4, no_new_id=True)


def audit_pdf(path, html):
    with fitz.open(path) as pdf:
        page = pdf[0]
        check(len(pdf)==1 and page.rect == fitz.Rect(0, 0, *PAPER), "Wrong physical PDF size")
        # Inspect operators and image XObjects explicitly. Some MuPDF versions
        # synthesize image blocks for native shadings during text extraction.
        ops = [tag for tag, *_ in page.get_bboxlog()]
        check(not page.get_images(full=True) and "fill-image" not in ops and
              all(pdf.xref_get_key(i, "Subtype")[1] != "/Image" for i in range(1, pdf.xref_length())) and
              "fill-shade" in ops, "Expected image-free PDF with vector shading")
        names = set()
        for xref, _, subtype, name, *_ in page.get_fonts(full=True):
            ps = name.split("+")[-1]
            check(re.fullmatch(r"TimesNewRomanPS(?:-Bold|-Italic|-BoldItalic)?MT", ps)
                  and subtype in ("Type0", "TrueType") and pdf.extract_font(xref)[3],
                  f"Unexpected PDF font {name} ({subtype})")
            names.add(ps)
        check(names, "Missing live fonts")
        raw = html.read_text(encoding="utf-8")
        svg = ElementTree.fromstring(raw[raw.index("<svg"):raw.index("</svg>")+6])
        labels = [" ".join("".join(el.itertext()).split()) for el in svg.findall(".//{*}text")]
        plain = " ".join(page.get_text().split())
        check(plain == " ".join(labels), "Searchable text differs between SVG and PDF")
        print(f"All {len(labels)} SVG text labels verified in the PDF.")
        print(f"PDF {page.rect.width:g} x {page.rect.height:g} pt, {ops.count('fill-shade')} native shadings,"
              f" no raster images, embedded fonts: {', '.join(sorted(names))}")
    fonts = subprocess.check_output(["pdffonts", str(path)], text=True).splitlines()[2:]
    check(fonts and all("TimesNewRomanPS" in row and "Type 3" not in row
                        and row.split()[-5] == "yes" for row in fonts), f"pdffonts failed: {fonts}")
    if shutil.which("pdfimages"):
        rows = subprocess.check_output(["pdfimages", "-list", str(path)], text=True).splitlines()[2:]
        check(not rows, "Poppler found raster images")


def render(html, png, pdf):
    with sync_playwright() as pw:
        choices = (pw.chromium.executable_path, "/Applications/Chromium.app/Contents/MacOS/Chromium",
                   "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                   shutil.which("chromium"), shutil.which("google-chrome"))
        binary = next((v for v in choices if v and os.access(v, os.X_OK)), None)
        check(binary, "Install Playwright Chromium or Chrome")
        browser = pw.chromium.launch(headless=True, executable_path=binary,
            args=["--disable-gpu", "--disable-gpu-rasterization", "--force-color-profile=srgb",
                  "--no-first-run", "--disable-background-networking", "--disable-sync",
                  "--no-default-browser-check", "--disable-component-update"])
        try:
            page = browser.new_page(viewport={"width":W, "height":H}, device_scale_factor=SCALE, offline=True)
            page.set_content(html.read_text(encoding="utf-8"))
            faces = load_fonts(page)
            audit_layout(page)
            raw = page.screenshot(type="png", scale="device", animations="disabled")
            png.write_bytes(png_at_print_density(raw))
            page.emulate_media(media="print")
            audit_layout(page)
            print_halos(page, faces)
            vector_page(page.pdf(print_background=True, prefer_css_page_size=True), pdf)
            print(f"Chromium {browser.version}: {W*SCALE} x {H*SCALE} px, {DPI} dpi. SVG bounds checked.")
        finally:
            browser.close()


def main():
    with tempfile.TemporaryDirectory(prefix=".fig3-", dir=ROOT) as folder:
        files = [Path(folder)/f"{STEM}.{ext}" for ext in ("html", "png", "pdf")]
        files[0].write_text(document(), encoding="utf-8")
        prev = os.environ.get("TMPDIR")
        os.environ["TMPDIR"] = folder
        try:
            render(*files)
        finally:
            if prev is None:
                os.environ.pop("TMPDIR", None)
            else:
                os.environ["TMPDIR"] = prev
        audit_pdf(files[-1], files[0])
        for path in files:
            path.replace(ROOT/path.name)


if __name__ == "__main__":
    main()
