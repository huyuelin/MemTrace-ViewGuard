#!/usr/bin/env python3
"""Build the three Figure 4 files next to this script, entirely offline.

Requires Python 3.9+, Playwright, Chromium, Times New Roman, PyMuPDF and
pdffonts. FIG4_CHROMIUM can select a local Chromium executable. Playwright
owns a private temporary profile and pipe for the duration of the render.
"""
from __future__ import annotations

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
from itertools import combinations
from pathlib import Path
from xml.etree import ElementTree as ET

import pymupdf as fitz
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
STEM = "fig4_reserve61_generalization"
W, H, SCALE, DPI = 1400, 760, 3, 600
PAPER = (W * SCALE * 72 / DPI, H * SCALE * 72 / DPI)
# Cohort metadata and target zone are specified in the figure brief.
N, DBS = 723, 61
ZONE = (.88, 1.32)
INK, SLATE, MUTED = "#1C2530", "#3E5060", "#566677"
IVORY, WHITE, HAIR, GRID = "#FAF9F5", "#FFFFFF", "#D3D1C6", "#DCDAD0"
TEAL, BLUE, BRICK = "#156E5E", "#2B629D", "#AC3927"
GREEN_TEXT, BLUE_TEXT = "#0E594B", "#204F81"
PIPES = {"1-Shot": (TEAL, GREEN_TEXT), "MTSQL": (BLUE, BLUE_TEXT),
         "CQR": ("#76518D", "#65417F"), "CoE": ("#B86A19", "#954C0D")}
TRACKS = [(BLUE, BLUE_TEXT, "#E6EFF7"), (TEAL, GREEN_TEXT, "#E0F0E9"),
          ("#B84C31", "#933823", "#F9E7DD")]


def check(ok, message):
    if not ok:
        raise ValueError(message)


def number(v):
    return type(v) in (float, int) and math.isfinite(v)


def count(v):
    return type(v) is int and v >= 0


def load_data():
    """Validate the supplied cohort, including independent cross-panel checks."""
    f = json.loads((ROOT / "vldb_verified_plot_data.json").read_text("utf-8"))["fig4"]
    groups = f["panel_a"]["groups"]
    b, facets = f["panel_b"], f["panel_c"]["facets"]
    check(len(groups) == 4 and len(facets) == 3, "Unexpected model or facet count")
    for group in groups:
        check([r["pipe"] for r in group["rows"]] == ["1-shot", "MTSQL"],
              f"Unexpected pipes for {group['model']}")
        for r in group["rows"]:
            lo, hi = r["ci95"]
            check(all(map(number, [lo, hi, r["delta_pp"], r["naive_pp"]]))
                  and lo <= r["delta_pp"] <= hi and hi >= 0, f"Invalid CI: {r}")
            check(count(r["fixes"]) and count(r["regs"]) and r["fixes"] + r["regs"] <= N,
                  f"Invalid contingency counts: {r}")
            check(abs((r["fixes"] - r["regs"]) * 100 / N - r["delta_pp"]) < .0001,
                  f"Net gain does not match counts: {r}")

    rows = b["rows"]
    check(len(rows) == 6 and len(b["tracks"]) == 3 and b["arms"] == ["Bld", "Row", "Wit"],
          "Expected six witnesses and three Bld/Row/Wit tracks")
    for r in rows:
        values = r["values"]
        check(len(values) == 9 and all(map(count, values)), f"Bad matrix row: {r}")
        check(sum(values[2::3]) == r["wit_only_sum"], f"Wit sum mismatch: {r['witness']}")
    totals = list(map(sum, zip(*(r["values"] for r in rows))))
    check(totals == b["col_sums"] and all(totals), "Bad heatmap column totals")

    shares = []
    for i, facet in enumerate(facets):
        lo, hi = facet["ylim"]
        check(number(lo) and number(hi) and lo < hi, "Invalid accuracy domain")
        points = facet["points"]
        check([p["pipe"] for p in points] == list(PIPES)[:4 if i == 0 else 2],
              "Unexpected Pareto series")
        check(facet["title"].startswith(groups[i]["model"]), "Model ordering mismatch")
        for j, p in enumerate(points):
            check(all(number(p[k]) for k in ("base_x", "base_y", "vg_x", "vg_y"))
                  and 0 < p["base_x"] < p["vg_x"]
                  and lo < p["base_y"] < p["vg_y"] < hi, f"Bad Pareto pair: {p}")
            if j < 2:
                delta = groups[i]["rows"][j]["delta_pp"]
                check(abs(p["vg_y"] - p["base_y"] - delta) < .00011,
                      f"Forest gain and Pareto gain differ for {facet['title']}, {p['pipe']}")
        one, two = points[:2]
        check(one["base_x"] == 1 and ZONE[0] < one["vg_x"] < ZONE[1]
              and one["vg_y"] > two["base_y"], "Takeaway not supported by data")
        shares.append(round(100 * one["vg_x"] / two["base_x"]))
        check(len(facet["pvsql"]) == (2 if i == 0 else 0), "Unexpected PV-SQL series")
        for p in facet["pvsql"]:
            check(number(p["x"]) and number(p["y"]) and p["x"] > one["base_x"]
                  and lo < p["y"] < one["base_y"], f"Bad PV-SQL point: {p}")
    check(len(set(shares)) == 1, "A shared rounded token cost is no longer valid")
    return groups, b, facets, shares[0]


def fmt(n):
    return f"{n:.4f}".rstrip("0").rstrip(".") or "0"


def mix(a, b, t):
    def channel(i):
        return round(int(a[i:i+2], 16) * (1-t) + int(b[i:i+2], 16) * t)
    return "#" + "".join(f"{channel(i):02x}" for i in (1, 3, 5))


def linear(a, b, first, last):
    return lambda v: first + (v-a) / (b-a) * (last-first)


class SVG:
    """Coordinates are CSS pixels. Text positions specify the visual centerline."""
    def __init__(self, labels=()):
        self.defs = []
        self.body = []
        self.labels = labels

    def gradient(self, name, start, end, horizontal=False):
        direction = 'x2="1" y2="0"' if horizontal else 'x2="0" y2="1"'
        self.defs.append(f'<linearGradient id="{name}" {direction}>'
                         f'<stop stop-color="{start}"/><stop offset="1" stop-color="{end}"/>'
                         '</linearGradient>')
        return f"url(#{name})"

    def add(self, tag, **attrs):
        bits = " ".join(f'{k.replace("_","-")}="{fmt(v) if number(v) else v}"'
                        for k, v in attrs.items() if v is not None)
        self.body.append(f'<{tag} {bits}/>')

    def group(self, name, description=None):
        self.body.append(f'<g id="{name}">')
        if description:
            # Native tooltips expose unrounded source data without adding ink.
            self.body.append(f'<title>{escape(description)}</title>')

    def end(self):
        self.body.append('</g>')

    def rect(self, x, y, w, h, fill, r=0, stroke=None, sw=None):
        self.add("rect", x=x, y=y, width=w, height=h, rx=r, fill=fill,
                 stroke=stroke, stroke_width=sw)

    def line(self, x1, y1, x2, y2, color=HAIR, sw=1, dash=None):
        self.add("line", x1=x1, y1=y1, x2=x2, y2=y2, stroke=color,
                 stroke_width=sw, stroke_dasharray=dash)

    def guide(self, x1, y1, x2, y2, color=GRID, sw=.95, dash="3 4", avoid=()):
        """Break gridlines around the measured ink, keeping the tint continuous."""
        vertical = x1 == x2
        start, end = (y1, y2) if vertical else (x1, x2)
        cuts = []
        for _, l, t, r, b in (*self.labels, *avoid):
            if vertical and l-3 < x1 < r+3:
                cuts.append((t-3, b+3))
            if not vertical and t-3 < y1 < b+3:
                cuts.append((l-3, r+3))
        for lo, hi in sorted(cuts) + [(end, end)]:
            if hi < start or lo > end:
                continue
            if lo-start > 4:
                if vertical:
                    self.line(x1, start, x2, lo, color, sw, dash)
                else:
                    self.line(start, y1, lo, y2, color, sw, dash)
            start = max(start, hi)

    def circle(self, x, y, r, fill, stroke=None, sw=None, dash=None):
        self.add("circle", cx=x, cy=y, r=r, fill=fill, stroke=stroke,
                 stroke_width=sw, stroke_dasharray=dash)

    def path(self, d, fill="none", stroke=None, sw=None, dash=None):
        self.add("path", d=d, fill=fill, stroke=stroke, stroke_width=sw,
                 stroke_dasharray=dash)

    def text(self, x, y, label, size=16, color=INK, anchor="start", bold=False,
             italic=False, rotate=False):
        attrs = (' font-weight="700"' if bold else '') + (' font-style="italic"' if italic else '')
        if rotate:
            attrs += f' transform="rotate(-90 {fmt(x)} {fmt(y)})"'
        self.body.append(f'<text x="{fmt(x)}" y="{fmt(y+.332*size)}" font-size="{size}" '
                         f'fill="{color}" text-anchor="{anchor}"{attrs}>{escape(str(label))}</text>')

    def heading(self, letter, x1, x2, y, title, subtitle):
        self.rect(x1, y, 24, 24, INK, .9)
        self.text(x1+12, y+10.6, letter, 21, WHITE, "middle", True)
        self.text(x1+34, y+11.7, title, 21.5, bold=True)
        self.text(x2-1, y+13.4, subtitle, 16.5, MUTED, "end", italic=True)
        self.line(x1, y+31.5, x2, y+31.5, INK, 1.3)

    def document(self):
        defs, body = "\n".join(self.defs), "\n".join(self.body)
        title = f"Figure 4 · Blind Reserve-{DBS} Generalization"
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}"
 height="{H}" role="img" aria-labelledby="title" stroke-linecap="round" stroke-linejoin="round">
<title id="title">{title}</title>
<defs>
{defs}
</defs>
{body}
</svg>"""
        ET.fromstring(svg)
        return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<style>
@page {{size:{W}px {H}px; margin:0}}
html,body {{margin:0; width:{W}px; height:{H}px; background:white}}
svg {{display:block; font-family:"Times New Roman"; font-synthesis:none;
      text-rendering:geometricPrecision; -webkit-print-color-adjust:exact; print-color-adjust:exact}}
</style></head><body>
{svg}
</body></html>
"""


def whisker(s, left, mid, right, y, color):
    s.line(left, y, right, y, mix(IVORY, color, .13), 7.2)
    s.line(left, y, right, y, color, 4.1)
    s.circle(mid, y, 6.1, color, WHITE, 2.1)


def diamond(s, x, y):
    outline = f"M{fmt(x)} {fmt(y-4.9)}l4.9 4.9 -4.9 4.9 -4.9 -4.9Z"
    s.path(outline, WHITE, WHITE, 4.4)
    s.path(outline, WHITE, SLATE, 1.9)


def forest(s, groups):
    s.group("a-forest")
    s.heading("a", 12, 664, 9, f"Blind Reserve-{DBS} Generalization ({DBS} DBs)",
              f"95% DB-cluster CI · N = {N}")
    y0, dy, left, right = 84, 32.5, 198, 514
    bottom = y0 + 8*dy
    rows = [r for group in groups for r in group["rows"]]
    extrema = [v for r in rows for v in (*r["ci95"], r["naive_pp"])]
    low, high = math.floor(min(0, *extrema)), math.ceil(2*max(extrema))/2
    x = linear(low-.24, high, left, right)
    s.rect(12, 49, 652, 345, IVORY, 5, HAIR, 1)
    s.rect(13, 50, 650, y0-50, "#F2F0E8", 4)
    for i in (1, 3):
        s.rect(12.6, y0+i*dy*2, 650.8, 2*dy, "#F3F2EB")
    for i in range(5):
        y = y0 + 2*i*dy
        s.line(13, y, 663, y, HAIR, .96)
    s.line(right+6, 50, right+6, bottom, HAIR, .95)
    s.line(left-3, y0, left-3, bottom, HAIR, .9)

    whisker(s, 25, 40, 55, 66.7, TEAL)
    s.text(64, 66.7, "ViewGuard (CI>0)", 15.8, GREEN_TEXT, bold=True)
    whisker(s, 230, 245, 260, 66.7, BLUE)
    s.text(269, 66.7, "CI spans 0", 15.8, BLUE_TEXT, bold=True)
    diamond(s, 384, 66.7)
    s.text(398, 66.7, "Naive Retry", 15.8, SLATE, bold=True)
    s.text(579, 66.7, "Δ pp", 16, INK, "end", True)
    s.text(650, 66.7, "fix:reg", 16, INK, "end", True)
    for t in range(low, math.floor(high)+1):
        # Keep a dash gap level with the retry diamonds closest to zero.
        if t == 0:
            s.line(x(t), y0+3.9, x(t), bottom, SLATE, 1.6, f"5 {fmt(dy/3-5)}")
        else:
            s.line(x(t), y0+1, x(t), bottom, GRID, 1, "2.2 4")
        s.line(x(t), bottom, x(t), bottom+4, SLATE, 1.2)
        s.text(x(t), bottom+15, f"{t:+}".replace("-", "−") if t else "0",
               14.7, INK if not t else SLATE, "middle", t == 0)
    s.line(left-3, bottom, right+6, bottom, SLATE, 1.35)
    s.text((left+right)/2, 379, "Strict EX gain over Base (pp)", 16.3, INK, "middle", True)
    for i, group in enumerate(groups):
        center = y0 + (2*i+1)*dy
        s.text(24, center-10, group["model"], 17.5, bold=True)
        s.text(24, center+11, group["role"], 15.5, MUTED, italic=True)
        for j, r in enumerate(group["rows"]):
            cy = center + (j-.5)*dy
            lo, hi = r["ci95"]
            color, ink = (TEAL, GREEN_TEXT) if lo > 0 else (BLUE, BLUE_TEXT)
            s.group(f"gain-{i}-{j}", f"{group['model']} · {r['pipe']} · "
                    f"ViewGuard {r['delta_pp']:+} pp (95% CI {lo} to {hi}) · "
                    f"Naive Retry {r['naive_pp']:+} pp")
            s.text(185, cy, r["pipe"], 15.5, SLATE, "end")
            whisker(s, x(lo), x(r["delta_pp"]), x(hi), cy-5.6, color)
            diamond(s, x(r["naive_pp"]), cy+6.9)
            s.text(579, cy, f"{r['delta_pp']:+.2f}", 17.5, ink, "end", True)
            s.text(650, cy, f"+{r['fixes']}:−{r['regs']}", 16, SLATE, "end")
            s.end()
    s.end()


def heat(t):
    # The same linear fraction of each track's peak drives tiles and key.
    stops = [(0., "#FFF5DF"), (.12, "#F6D39C"), (.30, "#ECAA66"),
             (.54, "#DF7944"), (.62, "#D96B36"), (.72, "#BF4F2D"),
             (.84, "#AC4026"), (1., "#862817")]
    for (a, ca), (b, cb) in zip(stops, stops[1:]):
        if t <= b:
            return mix(ca, cb, (t-a)/(b-a))
    raise ValueError("Heat value outside its track")


def tile_ink(light, dark):
    """Choose text against the least favorable end of the tile's gradient."""
    def luminance(hex_color):
        levels = [v/255 for v in bytes.fromhex(hex_color[1:])]
        rgb = [v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4 for v in levels]
        return sum(v*c for v, c in zip(rgb, (.2126, .7152, .0722)))

    brown = "#231309"
    white_ratio = 1.05/(luminance(light)+.05)
    brown_ratio = (luminance(dark)+.05)/(luminance(brown)+.05)
    check(max(white_ratio, brown_ratio) >= 4.5, "Insufficient tile contrast")
    return WHITE if white_ratio > brown_ratio else brown


def matrix(s, b):
    s.group("b-witness")
    s.heading("b", 688, 1388, 9, "Per-Witness Causal Fix Intensity & Marginals",
              "exact fixes (see Table 5 for net)")
    s.rect(688, 49, 700, 345, IVORY, 5, HAIR, 1)
    rows = b["rows"]
    totals = list(map(sum, zip(*(r["values"] for r in rows))))
    wit = [sum(r["values"][2::3]) for r in rows]
    peaks = [max(max(r["values"][i:i+3]) for r in rows) for i in range(0, 9, 3)]
    pitch, gap, step = 44.5, 12, 33.5
    x0, y0, base = 822, 134.5, 127.5

    def cx(j):
        return x0 + pitch*(j+.5) + gap*(j//3)

    s.text(x0-11, base-13, "Σ Fixes", 16.5, INK, "end", True)
    s.text(1315.5, base-13, "Wit Fixes Σ", 16, INK, "middle", True)
    for k, (color, ink, pale) in enumerate(TRACKS):
        start = x0 + k*(3*pitch+gap)
        s.line(start, base, start+3*pitch, base, "#A09F93", 1.1)
        for a, arm in enumerate(b["arms"]):
            j = k*3+a
            x, h = cx(j), (base-73)*totals[j]/max(totals)
            tint = mix(WHITE, color, (.44, .70, 1.)[a])
            fill = s.gradient(f"col{j}", mix(tint, WHITE, .19), tint)
            radius = min(3.35, h/2)
            s.group(f"column-{j}", f"{b['tracks'][k]} · {arm} · {totals[j]} fixes")
            s.path(f"M{fmt(x-16)} {base-.55}v-{fmt(h-radius)}q0 -{fmt(radius)} {fmt(radius)} -{fmt(radius)}"
                   f"h{fmt(32-2*radius)}q{fmt(radius)} 0 {fmt(radius)} {fmt(radius)}v{fmt(h-radius)}Z", fill)
            s.line(x-12, base-h+.55, x+12, base-h+.55, mix(tint, WHITE, .48), .8)
            s.text(x, base-h-10.8, totals[j], 16, ink if a == 2 else SLATE, "middle", a == 2)
            s.text(x, 347.5, arm, 15.6, GREEN_TEXT if a == 2 else SLATE, "middle", a == 2)
            s.end()
        s.rect(start+.4, 361, 3*pitch-.8, 25, pale, 10, mix(color, WHITE, .18), 1)
        s.text(start+1.5*pitch, 373.3, b["tracks"][k], 15.7, ink, "middle", True)
        if k:
            s.line(start-gap/2, 83, start-gap/2, 354, HAIR, .8)

    right = 1259
    s.line(right, y0, right, y0+6*step, "#B8B5A9", 1)
    bar_fill = s.gradient("wit-bar", "#E9995B", "#AD3E26", True)
    for i, r in enumerate(rows):
        y = y0 + (i+.5)*step
        s.text(x0-11, y, r["witness"], 16.1, INK, "end", True)
        for j, value in enumerate(r["values"]):
            x, active = cx(j), value > 0 and j % 3 == 2
            t = value/peaks[j//3]
            s.group(f"fix-{i}-{j}", f"{r['witness']} · {b['tracks'][j//3]} · "
                    f"{b['arms'][j%3]} = {value} · track maximum {peaks[j//3]}")
            if not value:
                s.rect(x-20.5, y-14.6, 41, 29.2, "#F2EFE7", 4, "#E3DED2", .75)
                s.circle(x, y, 1.4, "#ADA99C")
                s.end()
                continue
            tile = heat(t)
            light, dark = mix(tile, WHITE, .045), mix(tile, "#602310", .03)
            fill = s.gradient(f"tile{i}-{j}", light, dark)
            if active:
                s.rect(x-20.2, y-14.4, 40.4, 28.8, WHITE, 4.8, TEAL, 2.05)
                s.rect(x-18.1, y-12.3, 36.2, 24.6, fill, 2.95)
            else:
                s.rect(x-20.5, y-14.6, 41, 29.2, fill, 4, mix(tile, "#6B3320", .10), .65)
            s.text(x, y, value, 17.5 if active else 16.7, tile_ink(light, dark), "middle", active)
            s.end()

        # Width is exactly proportional even for the single-fix row.
        full = 85
        width = full*wit[i]/max(wit)
        rad = min(3.3, width/2)
        s.line(right, y, right+full, y, "#E3DBCC", 1)
        s.path(f"M{right} {fmt(y-9.3)}h{fmt(width-rad)}q{fmt(rad)} 0 {fmt(rad)} {fmt(rad)}"
               f"v{fmt(18.6-2*rad)}q0 {fmt(rad)} -{fmt(rad)} {fmt(rad)}H{right}Z", bar_fill)
        s.text(1374, y, wit[i], 16.6, INK, "end", True)
    s.text(1315.5, 350, "Within track", 14.8, MUTED, "middle", italic=True)
    s.text(1265, 373, "0", 14.5, SLATE, "middle")
    s.rect(1274, 366.4, 11.7, 13.2, "#F2EFE7", 1.8, "#E3DED2", .75)
    s.circle(1279.85, 373, 1.4, "#ADA99C")
    for i in range(1, 5):
        s.rect(1274+i*13.1, 366.4, 11.7, 13.2, heat(i/4), 1.8)
    s.text(1344, 373, "max", 14.5, SLATE)
    s.end()


def star(s, x, y):
    s.circle(x, y, 14.2, "#BEE4D7", "#55A590", 1, "2.5 3")
    pts = []
    for i in range(10):
        angle, radius = i*math.pi/5, (11.7 if i % 2 == 0 else 5.2)
        pts.append(f"{fmt(x+radius*math.sin(angle))} {fmt(y-radius*math.cos(angle))}")
    s.path("M"+"L".join(pts)+"Z", TEAL, WHITE, 1.7)


def arrow(s, x1, y1, x2, y2, color, clearance, regression=False):
    # Trim both ends in screen units. The declining path bends clear of B=1.
    cx = (x1+x2)/2
    cy = (y1+y2)/2 - (16 if regression else 0)
    angle = math.atan2(y2-cy, x2-cx)
    u, v = math.cos(angle), math.sin(angle)
    xb, yb = x2-clearance*u, y2-clearance*v
    length = min(8.5, (math.hypot(x2-x1, y2-y1)-clearance-6)*.54)
    check(length > 2, "Point pair has no space for its arrow")
    xe, ye = xb-(length-2)*u, yb-(length-2)*v
    s.path(f"M{fmt(x1)} {fmt(y1)}Q{fmt(cx)} {fmt(cy)} {fmt(xe)} {fmt(ye)}",
           "none", color, 2.3 if regression else 3.2, "6 4" if regression else None)
    p = [(xb-l*u-w*v, yb-l*v+w*u) for l, w in
         [(0, 0), (length, 3.9), (length*.8, 0), (length, -3.9)]]
    s.path("M"+"L".join(f"{fmt(x)} {fmt(y)}" for x, y in p)+"Z", color, color, .8)


def takeaway(s, center, share):
    x, y, w = center-82, 627, 164
    s.rect(x+.4, y+2.7, w, 56, "#DCE6DE", 7.5)
    s.rect(x, y, w, 56, "url(#badge)", 7.5, "#659D89", 1.1)
    s.text(center, y+15.5, "Beats 2-call MTSQL", 16, GREEN_TEXT, "middle", True)
    s.body.append(f'<text x="{fmt(center)}" y="{fmt(y+45.5)}" font-size="16.6" '
                  f'fill="{GREEN_TEXT}" text-anchor="middle">at '
                  f'<tspan font-size="22" font-weight="700">{share}%</tspan> token cost</text>')


def axes(s, i, facet, left, right, x, y, top, bottom):
    s.text((left+right)/2, 455.5, facet["title"], 18.3, INK, "middle", True)
    s.rect(left, top, right-left, bottom-top, IVORY, 3.5, HAIR, 1)
    a, b = map(x, ZONE)
    s.rect(a, top+.6, b-a, bottom-top-1, "url(#zone)")
    for tick in (1., 1.5, 2., 2.5):
        tx = x(tick)
        s.guide(tx, top+.8, tx, bottom, GRID, .95, "2.5 4")
        s.line(tx, bottom, tx, bottom+5, SLATE, 1.1)
        s.text(tx, bottom+16.5, f"{tick:.1f}×", 15, SLATE, "middle")
    lo, hi = facet["ylim"]
    step = math.ceil((hi-lo)/7)
    for t in range(math.ceil(lo/step)*step, math.floor(hi)+1, step):
        ty = y(t)
        if ty > top+1 and abs(ty-y(facet["points"][0]["vg_y"])) > 6:
            s.guide(left, ty, right-.5, ty)
        s.line(left-4.5, ty, left, ty, SLATE, 1.1)
        s.text(left-9, ty, t, 15, SLATE, "end")
    # B=1 lies just inside the shaded region. Leave both crosses unobscured.
    crosses = [(p["label"], x(p["x"])-8, y(p["y"])-15, x(p["x"])+8, y(p["y"])+8)
               for p in facet["pvsql"]]
    s.guide(b, top+.5, b, bottom, "#69A18D", 1.15, "4.3 5.3", avoid=crosses)
    s.line(left, top, left, bottom, SLATE, 1.2)
    s.line(left, bottom, right, bottom, SLATE, 1.2)
    if i == 0:
        s.text(17, (top+bottom)/2, "Strict EX (%)", 16.7, INK, "middle", True, rotate=True)
    s.text((left+right)/2, 741, "Normalized Token Cost (× 1-Shot Base)", 16.6,
           INK, "middle", True)


def pareto(s, facets, share):
    s.group("c-token-cost")
    s.heading("c", 12, 1388, 405,
              f"Accuracy vs. Token Cost Pareto Frontier on Blind Reserve-{DBS} (N = {N})",
              f"1-Shot + ViewGuard matches/beats 2-call MTSQL at {share}% token cost")
    s.gradient("zone", "#EFF7EF", "#D2EBDF", True)
    s.gradient("badge", "#FDFFFC", "#DCEFE6")
    top, bottom = 472, 698
    xlim = (ZONE[0]-.04, max(p["vg_x"] for f in facets for p in f["points"])+.20)
    for i, (facet, (left, right)) in enumerate(zip(facets, [(58, 558), (609, 972), (1024, 1388)])):
        s.group(f"facet-{i+1}", facet["title"])
        x = linear(*xlim, left, right)
        y = linear(*facet["ylim"], bottom, top)
        zone_mid = x(sum(ZONE)/2)
        axes(s, i, facet, left, right, x, y, top, bottom)
        one, two = facet["points"][:2]
        sx, sy = x(one["vg_x"]), y(one["vg_y"])
        mx, my = x(two["base_x"]), y(two["base_y"])
        # Project the single-shot result to the *unaugmented* two-call point.
        elbow = min(5, (my-sy)/2)
        s.path(f"M{fmt(sx)} {fmt(sy)}H{fmt(mx-14-elbow)}"
               f"q{fmt(elbow)} 0 {fmt(elbow)} {fmt(elbow)}V{fmt(my-elbow)}"
               f"q0 {fmt(elbow)} {fmt(elbow)} {fmt(elbow)}H{fmt(mx)}",
               "none", TEAL, 1.85, ".42 4.1")
        if facet["pvsql"]:
            pv1, pv3 = facet["pvsql"]
            arrow(s, x(one["base_x"]), y(one["base_y"]), x(pv3["x"]), y(pv3["y"]),
                  BRICK, 10, True)
            for index, pv in enumerate(facet["pvsql"]):
                px, py = x(pv["x"]), y(pv["y"])
                s.group(f"pv-{index}", f"{pv['label']} · {pv['y']}% at {pv['x']}×")
                for sign in (-1, 1):
                    s.line(px-4.4, py-4.4*sign, px+4.4, py+4.4*sign, WHITE, 6.4)
                for sign in (-1, 1):
                    s.line(px-4.4, py-4.4*sign, px+4.4, py+4.4*sign, BRICK, 3.3)
                s.end()
            delta = pv3["y"] - one["base_y"]
            s.text(x(pv1["x"])-12, y(pv1["y"])+10, pv1["label"].split()[-1],
                   14.7, BRICK, "end")
            s.text(x(pv3["x"])+14, y(pv3["y"])+10,
                   f"{pv3['label']}: {pv3['y']:.1f}% (−{abs(delta):.2f} pp)",
                   15.3, BRICK, bold=True)

        for p in facet["points"]:
            name = p["pipe"]
            color, dark = PIPES[name]
            bx, by = x(p["base_x"]), y(p["base_y"])
            vx, vy = x(p["vg_x"]), y(p["vg_y"])
            s.group(f"pair-{i}-{name}", f"{name} · Base {p['base_y']}% at {p['base_x']}× · "
                    f"ViewGuard {p['vg_y']}% at {p['vg_x']}×")
            arrow(s, bx, by, vx, vy, color, 16.5 if name == "1-Shot" else 9.3)
            s.circle(bx, by, 5.8, WHITE, color, 3)
            if name == "1-Shot":
                star(s, vx, vy)
            else:
                s.circle(vx, vy, 6.8, color, WHITE, 2)
            vg, acc = f"{name}+VG", f"{p['vg_y']:.1f}%"
            base = f"Base {p['base_y']:.1f}%"
            if name == "1-Shot":
                detail = f"{acc} ({p['vg_x']:.2f}×)"
                if i == 0:
                    s.text(vx+22, vy-15, f"{vg} {detail}", 16.3, dark, bold=True)
                    s.text(bx+8, by+19, base, 14.7, SLATE, "middle")
                else:
                    s.text(zone_mid, top+17, vg, 15.6, dark, "middle", True)
                    s.text(zone_mid, top+36, acc, 19.5, dark, "middle", True)
                    s.text(zone_mid, top+54, f"{p['vg_x']:.2f}×", 15.6, dark, "middle")
                    s.text(zone_mid, by+19, base, 14.7, SLATE, "middle")
            elif name == "MTSQL":
                s.text(vx+10, vy-21, f"{vg} ({acc})", 15.8, dark, "end", True)
                s.text(bx+2 if i == 0 else bx-24, by+19 if i == 0 else by-3,
                       f"2-call Base ({p['base_y']:.1f}%, {p['base_x']:.2f}×)",
                       14.5, SLATE, "end")
            else:
                cqr = name == "CQR"
                s.text(vx if cqr else vx+12, vy-20 if cqr else vy-2, f"{vg} ({acc})",
                       15.2, dark, "middle" if cqr else "start", True)
                s.text(bx+13, by+2, f"{name} {base}", 14.6, SLATE)
            s.end()
        takeaway(s, left+96 if i == 0 else x(1.88), share)
        s.end()
    s.end()


def artwork(data, labels=()):
    groups, b, facets, share = data
    s = SVG(labels)
    s.rect(0, 0, W, H, WHITE)
    s.line(676, 9, 676, 394, HAIR, 1)
    forest(s, groups)
    matrix(s, b)
    pareto(s, facets, share)
    return s.document()


def png_with_dpi(raw):
    """Insert true-size print metadata without re-encoding any pixel data."""
    check(raw[:8] == b"\x89PNG\r\n\x1a\n" and raw[12:16] == b"IHDR", "Bad PNG")
    w, h = struct.unpack_from(">II", raw, 16)
    check((w, h) == (W*SCALE, H*SCALE), "Unexpected PNG size")
    ppm = round(DPI/.0254)
    info = b"pHYs" + struct.pack(">IIB", ppm, ppm, 1)
    out, pos = bytearray(raw[:8]), 8
    while pos < len(raw):
        end = pos+12+struct.unpack_from(">I", raw, pos)[0]
        kind = raw[pos+4:pos+8]
        check(end <= len(raw), "Truncated PNG")
        if kind != b"pHYs":
            out.extend(raw[pos:end])
        if kind == b"IHDR":
            out.extend(struct.pack(">I", 9) + info + struct.pack(">I", zlib.crc32(info)))
        pos = end
    check(kind == b"IEND", "Missing PNG end")
    print(f"PNG {w} x {h}, {DPI} dpi")
    return out


def check_svg(page):
    # Use ink bounds instead of font line boxes, including italic overhangs.
    bounds = page.evaluate("""() => {
        const ctx = document.createElement('canvas').getContext('2d');
        return Array.from(document.querySelectorAll('svg text'), node => {
            const xs = [], ys = [], ctm = node.getCTM();
            let offset = 0;
            for (const run of node.childNodes) {
                const cs = getComputedStyle(run.nodeType === Node.TEXT_NODE ? node : run);
                ctx.font = [cs.fontStyle,cs.fontWeight,cs.fontSize,cs.fontFamily].join(' ');
                const m = ctx.measureText(run.textContent);
                const {x, y} = node.getStartPositionOfChar(offset);
                const a = new DOMPoint(x-m.actualBoundingBoxLeft,y-m.actualBoundingBoxAscent)
                               .matrixTransform(ctm);
                const b = new DOMPoint(x+m.actualBoundingBoxRight,y+m.actualBoundingBoxDescent)
                               .matrixTransform(ctm);
                xs.push(a.x,b.x);
                ys.push(a.y,b.y);
                offset += run.textContent.length;
            }
            return [node.textContent,Math.min(...xs),Math.min(...ys),Math.max(...xs),Math.max(...ys)];
        });
    }""")
    for text, x, y, r, b in bounds:
        check(0 <= x < r <= W and 0 <= y < b <= H, f"Label outside page: {text}")
        check(not re.search(r"[\U00010000-\U0010ffff*]|\bV10\b", text), "Unexpected symbol")
    for (u, x, y, r, b), (v, xx, yy, rr, bb) in combinations(bounds, 2):
        dx, dy = max(x, xx)-min(r, rr), max(y, yy)-min(b, bb)
        check(dx >= 4 or dy >= 4, f"Tight labels: {u!r} / {v!r}: gaps {dx:.2f}, {dy:.2f}")
    return bounds


def check_marks(page, bounds):
    """Check the actual trajectories, including the elbow and regression curve."""
    errors = page.evaluate("""labels => {
        const selector = [
            'g[id^="gain-"] :is(line,circle,path)', 'g[id^="column-"] path',
            '#c-token-cost :is(circle,path)', 'g[id^="pv-"] line'
        ].join(',');
        const errors = [];
        for (const mark of document.querySelectorAll(selector)) {
            const pad = 4 + Number(mark.getAttribute('stroke-width'))/2;
            const bb = mark.getBoundingClientRect();
            const nearby = labels.filter(([,l,t,r,b]) => bb.left < r+pad && bb.right > l-pad &&
                                                        bb.top < b+pad && bb.bottom > t-pad);
            if (!nearby.length) continue;
            const length = mark.getTotalLength();
            for (const [label,l,t,r,b] of nearby) {
                // A curve's bounding box often includes deliberately empty space.
                for (let d = 0; d <= Math.ceil(length); d++) {
                    const {x,y} = mark.getPointAtLength(d);
                    if (Math.hypot(Math.max(l-x,0,x-r), Math.max(t-y,0,y-b)) < pad) {
                        errors.push([label,mark.closest('g').id,x,y]);
                        break;
                    }
                }
            }
        }
        return errors;
    }""", bounds)
    check(not errors, f"Text within 4 px of a data mark: {errors[:4]}")


def vector_pdf(raw, dest):
    # Preserve live text and native vector shadings during the single page transform.
    with fitz.open(stream=raw, filetype="pdf") as source, fitz.open() as out:
        check(len(source) == 1, "Chromium split the figure")
        box = source[0].rect
        check(abs(box.width-W*.75) < .02 and abs(box.height-H*.75) < .02,
              f"Wrong Chromium paper size: {box}")
        dst = out.new_page(width=PAPER[0], height=PAPER[1])
        dst.show_pdf_page(dst.rect, source, 0)
        out.set_metadata({"title": f"Figure 4 - Blind Reserve-{DBS} Generalization",
                          "creator": Path(__file__).name})
        out.save(dest, deflate=True, garbage=4)


def check_pdf(dest, bounds):
    pattern = r"(?:[A-Z]{6}\+)?TimesNewRomanPS(?:-Bold|-Italic|-BoldItalic)?MT"
    with fitz.open(dest) as pdf:
        page = pdf[0]
        check(len(pdf) == 1 and abs(page.rect.width-PAPER[0]) < .001
              and abs(page.rect.height-PAPER[1]) < .001, f"Wrong PDF size: {page.rect}")
        ops = [entry[0] for entry in page.get_bboxlog()]
        # get_image_info also renders vector shadings into temporary previews.
        # Inspect PDF objects and actual display operations, including inline images.
        images = [i for i in range(1, pdf.xref_length())
                  if pdf.xref_get_key(i, "Subtype")[1] == "/Image"]
        check(not images and not page.get_images(full=True) and "fill-image" not in ops,
              "Raster image found")
        check("fill-shade" in ops, "Missing vector gradients")
        fonts = page.get_fonts(full=True)
        check(fonts, "Missing selectable text")
        for xref, ext, kind, name, *_ in fonts:
            check(re.fullmatch(pattern, name) and kind in ("Type0", "TrueType")
                  and pdf.extract_font(xref)[3], f"Unexpected or missing font: {name} {kind}")
        expected = "".join(label for label, *_ in bounds)
        check("".join(page.get_text().split()) == "".join(expected.split()),
              "Printed text differs from the measured SVG labels")
        check(all(glyph[1] for span in page.get_texttrace() for glyph in span["chars"]),
              "Missing PDF glyph")
        print(f"PDF {PAPER[0]} x {PAPER[1]} pt, 0 raster images, {ops.count('fill-shade')} shadings")
    rows = subprocess.check_output(["pdffonts", str(dest)], text=True, timeout=25).splitlines()[2:]
    check(rows, "No pdffonts results")
    for row in rows:
        parts = row.split()
        check(re.fullmatch(pattern, parts[0]) and parts[-5] == "yes" and "Type 3" not in row,
              f"pdffonts check failed: {row}")
    print(f"pdffonts verified {len(rows)} embedded TimesNewRomanPS subsets, 0 Type 3, 0 fallback")


def render(data, folder):
    html, png, pdf = (folder / f"{STEM}.{ext}" for ext in ("html", "png", "pdf"))
    with sync_playwright() as pw:
        paths = [pw.chromium.executable_path, "/Applications/Chromium.app/Contents/MacOS/Chromium",
                 "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                 shutil.which("chromium"), shutil.which("google-chrome")]
        if os.getenv("FIG4_CHROMIUM"):
            paths = [os.path.expanduser(os.environ["FIG4_CHROMIUM"])]
        binary = next((p for p in paths if p and Path(p).is_file() and os.access(p, os.X_OK)), None)
        check(binary, "Set FIG4_CHROMIUM to a Chromium executable")
        # Use the same software rasterizer for the PNG on successive cold starts.
        # The PDF uses Chromium's separate vector print path.
        browser = pw.chromium.launch(executable_path=binary, headless=True, args=[
            "--no-first-run", "--no-default-browser-check", "--disable-background-networking",
            "--disable-component-update", "--force-color-profile=srgb",
            "--disable-gpu", "--num-raster-threads=1"])
        try:
            page = browser.new_page(viewport={"width": W, "height": H},
                                    device_scale_factor=SCALE, offline=True)
            page.set_content(artwork(data))
            page.evaluate("document.fonts.ready")
            bounds = check_svg(page)
            doc = artwork(data, bounds)
            html.write_text(doc, encoding="utf-8")
            page.set_content(doc)
            page.evaluate("document.fonts.ready")
            check(check_svg(page) == bounds, "Text moved after grid refinement")
            check_marks(page, bounds)
            print(f"SVG {len(bounds)} text runs, 4 px clearance from other labels and data marks")
            png.write_bytes(png_with_dpi(page.screenshot(type="png", scale="device")))
            vector_pdf(page.pdf(print_background=True, prefer_css_page_size=True), pdf)
        finally:
            browser.close()
    check_pdf(pdf, bounds)
    for path in (html, png, pdf):
        path.replace(ROOT / path.name)


def build():
    data = load_data()
    # Keep the browser profile and intermediate files in this figure directory.
    with tempfile.TemporaryDirectory(prefix=".fig4-", dir=ROOT) as tmp:
        previous = os.environ.get("TMPDIR")
        os.environ["TMPDIR"] = tmp
        try:
            render(data, Path(tmp))
        finally:
            if previous is None:
                os.environ.pop("TMPDIR", None)
            else:
                os.environ["TMPDIR"] = previous


if __name__ == "__main__":
    build()
