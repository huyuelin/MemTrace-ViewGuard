#!/usr/bin/env python3
"""Generate the PVLDB teaser in this directory. Run with python3 build_fig1.py.

Requires Playwright for Python, Chromium (or Chrome), PyMuPDF and Times New Roman.
No browser session, network assets, external stylesheets or system printer are used.
"""
from __future__ import annotations

import base64
import json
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
STEM = "fig1_teaser"
W, H, SCALE = 1400, 610, 3
WIDTH_PT, HEIGHT_PT = 504, 219.6
INK, SLATE, BLUE = "#111827", "#475569", "#1F4E79"
GREEN, TEAL, RED, GOLD, PLUM = "#155E50", "#1D7A68", "#AC3828", "#9A5B13", "#604476"
WHITE, IVORY = "#FFFFFF", "#FAF9F5"
OCHRE, SAND, EMERALD, BRICK, MULBERRY = "#B58A4A", "#C7A36B", "#1D6F5E", "#AE3E2E", "#624A7A"
GOLD_N, DRAFT, LEAK_CA = 364, 1847, 1151
LEAK = DRAFT - GOLD_N
OTHER = LEAK - LEAK_CA


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_case():
    """Fail on drift when the original receipt accompanies this standalone figure."""
    file = ROOT.parent / "v9_opus/src/fig1_case_receipts.json"
    if not file.is_file():
        print("No adjacent case receipt. Using the locked case data in this file.")
        return
    case = json.loads(file.read_text(encoding="utf-8"))
    flight, network = case["flight_4"], case["network_1"]
    counts = dict(turn1_view=13090, draft=DRAFT, repaired=GOLD_N, gold=GOLD_N)
    require(flight["counts"] == counts and flight["routes_rows"] == 67240,
            "Flight scalar or table size changed")
    by_country = dict(flight["leaked_by_src_country"])
    require(flight["leaked_count"] == LEAK and by_country["Canada"] == LEAK_CA
            and sum(by_country.values()) + flight["leaked_unresolved_src"] == LEAK
            and OTHER == 332, "Check the audit bar partition")
    require(flight["turn2_utterance"] == "how many of them end up in Canada?"
            and flight["turn1_utterance"] == "Find the number of routes from the United States.",
            "Check dialogue and abbreviated T1")
    for key, src, dst in (("turn1_SQL", True, False), ("draft_SQL", False, True),
                          ("repaired_SQL", True, True), ("gold_SQL", True, True)):
        sql = " ".join(flight[key].split())
        require(("src_apid IN" in sql) == src and ("dst_apid IN" in sql) == dst
                and ("'United States'" in sql) == src and ("'Canada'" in sql) == dst,
                "Unexpected predicates in " + key)
    engine = flight["engine_probe"]
    rows = flight["leaked_key_rows"]
    require(engine["leaked_keys"] == [r["rid"] for r in rows] == list(range(349, 354))
            and " EXCEPT " in engine["sql"] and engine["sql"].endswith("LIMIT 5")
            and all(r["src_country"] == r["dst_country"] == "Canada" for r in rows),
            "Probe or leaked key set changed")
    require([(r["src"].split()[0], r["dst"].split()[0], r["airline"]) for r in rows[:3]]
            == [("Akulivik", "Ivujivik", "3H"), ("Akulivik", "Puvirnituq", "3H"),
                ("Kangiqsualujjuaq", "Kuujjuaq", "3H")], "Check representative routes")
    require(network["draft_rows"] == [["Cassandra"]] and
            network["ref_rows"] == network["final_rows"] == [["John"]] and
            network["previous_edge"] == [["highschooler", "id"], ["likes", "student_id"]] and
            network["candidate_edge"] == [["highschooler", "id"], ["likes", "liked_id"]],
            "Network result or FK directions changed")


def gradients():
    # All stops are opaque. This keeps Skia's print output as native PDF shadings.
    ramps = {
        "sky": ("#EDF3F7", "#F5F7F8"), "rose": ("#FAEEE8", "#FBF6F1"),
        "paper": (IVORY, "#F7F6F1"), "mint": ("#E9F3EE", "#F5F8F4"),
        "lavender": ("#EFEAF4", "#F8F6F8"),
        "navy": ("#354B60", "#2B4055"), "ocean": ("#436D90", "#345A7B"),
        "cherry": ("#B84936", "#A73D2D"),
        "blueTint": ("#F0F5F8", "#E3EDF5"), "redTint": ("#FAEFEA", "#F5E1D9"),
        "jadeTint": ("#EBF6F0", "#D6ECE3"), "inside": ("#E9F5EE", "#D1EBE0"),
        "outside": ("#FBF1EB", "#F6DED6"), "barUS": ("#247E6C", "#176957"),
        "barCA": ("#BA503D", BRICK), "barRest": ("#F1BDA8", "#E9A48C"),
    }
    horizontal = {
        "dbBody": ("#659D8F", "#498476"),
        "plane": ("#BED4E1", "#96B8CF"),
    }
    out = []
    for name, colors in {**ramps, **horizontal}.items():
        direction = 'x2="1" y2="0"' if name in horizontal else 'x2="0" y2="1"'
        stops = "".join(f'<stop offset="{i/(len(colors)-1):.4f}" stop-color="{c}"/>'
                        for i, c in enumerate(colors))
        out.append(f'<linearGradient id="{name}" {direction}>{stops}</linearGradient>')
    return "\n".join(out)


def span(value, color=None, style=""):
    paint = f' fill="{color}"' if color else ""
    return f'<tspan{paint}{emphasis(style)}>{value}</tspan>'


def emphasis(style):
    return (' font-weight="700"' if "b" in style else "") + (
        ' font-style="italic"' if "i" in style else "")


def sub(value):
    return f'<tspan class="sub">{escape(str(value))}</tspan>'


K1, K2, V1, D2 = (v + sub(i) for v, i in (("K", 1), ("K", 2), ("V", 1), ("d", 2)))


def paint(color):
    return f"url(#{color[1:]})" if color.startswith("@") else color


class Art:
    """A small SVG writer. Units are CSS pixels, all labels stay as live type."""
    def __init__(self):
        self.lines = []

    def add(self, markup):
        self.lines.append(markup)

    def text(self, x, y, value, size=18, color=INK, style="", anchor="start", limit=0):
        width = f' data-width="{limit}"' if limit else ""
        self.add(f'<text x="{x}" y="{y}" text-anchor="{anchor}" fill="{color}" '
                 f'font-size="{size}"{emphasis(style)}{width}>{value}</text>')

    def mid(self, x, y, value, size=18, color=INK, style="", limit=0):
        self.text(x, y, value, size, color, style, "middle", limit)

    def end(self, x, y, value, size=18, color=INK, style="", limit=0):
        self.text(x, y, value, size, color, style, "end", limit)

    def box(self, x, y, w, h, r, fill, edge="none", sw=1, lift=False, attrs=""):
        if lift:
            self.add('<g class="print-depth" fill="#162A3B">')
            for grow, dy, alpha in [(2, 2.2, .01), (1, 1.8, .018), (0, 1.3, .032)]:
                self.box(x-grow, y+dy-grow, w+2*grow, h+2*grow, r+grow,
                         "inherit", attrs=f' opacity="{alpha}"')
            self.add('</g>')
            attrs += ' class="lift"'
        self.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" '
                 f'fill="{paint(fill)}" stroke="{edge}" stroke-width="{sw}"{attrs}/>')

    def path(self, d, fill="none", stroke="none", sw=1, attrs=""):
        self.add(f'<path d="{d}" fill="{paint(fill)}" stroke="{stroke}" '
                 f'stroke-width="{sw}"{attrs}/>')

    def line(self, x1, y1, x2, y2, color, width=1):
        self.path(f'M{x1} {y1} L{x2} {y2}', stroke=color, sw=width)

    def oval(self, x, y, rx, ry, fill, edge="none", sw=1, attrs=""):
        self.add(f'<ellipse cx="{x}" cy="{y}" rx="{rx}" ry="{ry}" fill="{paint(fill)}" '
                 f'stroke="{edge}" stroke-width="{sw}"{attrs}/>')

    def ground(self, x, y, w):
        self.oval(x, y, w, 5.6, INK, attrs=' opacity=".06"')

    def head(self, x, y, color, angle=0, scale=1):
        self.path('M0 0 L-11 -5.5 L-8.8 0 L-11 5.5 Z', color,
                  attrs=f' transform="translate({x} {y}) rotate({angle}) scale({scale})"')

    def flow(self, x1, x2, y, color, swing=6):
        # Paired ghost filaments and a central ink line, all terminating at one tip.
        x = x1 + (x2-x1)*.38
        for amp, weight, alpha in [(swing, 1, .46), (-swing*.8, 1, .46),
                                   (swing*.42, 2.25, 1)]:
            self.path(f'M{x1} {y} C{x} {y-amp*1.6} {x} {y+amp*1.55} {x2-7} {y}',
                      stroke=color, sw=weight, attrs=f' opacity="{alpha}"')
        self.head(x2, y, color)
        self.oval(x1, y, 3.1, 3.1, WHITE, color, 1.8)

    def disk(self, x, y, r, good):
        self.add(f'<g transform="translate({x} {y}) scale({r/16})">')
        self.oval(0, 0, 15.5, 15.5, EMERALD if good else BRICK, IVORY, 1.2)
        d = "M-7 .1 L-2.1 5.2 7.8 -5.6" if good else "M-5.6 -5.6 L5.6 5.6 M5.6 -5.6 L-5.6 5.6"
        self.path(d, stroke=WHITE, sw=3.7)
        self.add('</g>')

    def finish(self):
        return "\n".join(self.lines)


def frame(a):
    for x, letter, title, note in [
        (12, "a", "Silent Cross-Turn Dependency Loss", "0 SQL errors · §2"),
        (717, "b", "ViewGuard: Live-DB Pushdown &amp; Repair", "§§4.2–4.3")]:
        a.box(x, 8, 30, 30, 1.5, INK)
        a.mid(x+15, 32, letter, 26, WHITE, "b")
        a.text(x+41, 33, title, 28.5, INK, "b")
        a.end(x+670, 32, note, 20.5, SLATE, "i")
        a.line(x, 47, x+671, 47, INK, 1.45)
    a.line(700, 8, 700, 562, "#ACB6BA", .95)
    a.line(12, 411, 683, 411, "#AAB5BD", 1)
    a.line(717, 411, 1388, 411, "#AAB5BD", 1)
    a.line(12, 575, 1388, 575, "#7A8B95", 1.05)
    dot = span("   ·   ", "#6F7C87", "b")
    keys = span("V"+sub("t−1")+", K"+sub("i")+":", INK, "b")
    footer = dot.join((span("PK:", INK, "b")+" Primary Key",
                       span("FK:", INK, "b")+" Foreign Key",
                       keys+" Prior View &amp; Keys (§2.1)",
                       span("O(k) xfer:", INK, "b")+" fetchmany(k+1) (§4.2)"))
    a.mid(700, 600, footer, 19.5, SLATE, limit=1360)


def airplane(a):
    # A two-tone plane and a small departure point drawn in the dialogue margin.
    a.add('<g transform="translate(438 115) rotate(-27) scale(.94)">')
    a.path("M-17 0 L-22 -9 -18 -9 -11 -3 -2 -3 -10 -20 -5 -20 9 -3 "
           "19 -3 Q29 0 19 3 L9 3 -5 20 -10 20 -2 3 -11 3 -18 9 -22 9 Z",
           "@plane", BLUE, 1.45)
    a.path("M-15 .4 L20 .4 L17 2 L-12 2 Z M8 2 L-6 18 -1 2 Z", BLUE)
    a.path("M14 -2 L17 -1.4 17 -.2 14 -.2Z", BLUE)
    a.add("</g>")
    a.path("M457 140 C448 150 411 149 413 136 Q414 130 421 125",
           stroke=BLUE, sw=1.35, attrs=' stroke-dasharray="2.8 3.5"')
    a.oval(457, 140, 2.75, 2.75, WHITE, BLUE, 1.6)


def view_icon(a, x, y):
    a.add(f'<g transform="translate({x} {y})">')
    for j, color in [(11, "#789DB6"), (5.5, "#AFCBDB"), (0, "@blueTint")]:
        a.add(f'<g transform="translate(0 {j})">')
        a.path("M-20 -5 L0 -15 20 -5 20 -2 0 8 -20 -2 Z", "@ocean", BLUE, 1.15)
        a.path("M-20 -5 L0 -15 20 -5 0 5 Z", color, BLUE, 1.1)
        a.add("</g>")
    a.path("M-11 -5 Q0 -14 11 -5 Q0 4 -11 -5Z", WHITE, BLUE, 1.35)
    a.oval(0, -5, 3.5, 3.5, BLUE)
    a.add('</g>')


def dialogue(a):
    a.add('<g id="dialogue">')
    a.text(13, 77, span("(i)", BLUE, "i")+" Silent View Leakage"+
           span(" · flight_4", BLUE), 22.5, INK, "b")
    a.end(682, 76, "Reserve-61 · 67.2K routes", 19.5, SLATE, "i")

    a.box(12, 90, 461, 67, 10, "@sky", "#AFC8DA", 1.1, True)
    a.text(26, 116, "T1:", 21, BLUE, "b")
    a.text(70, 116, "“Find routes from the United States.”", 21, INK)
    a.text(28, 144, "q"+sub(1)+":", 20.5, BLUE, "i")
    a.text(70, 144, "... FROM routes WHERE "+span("src_apid IN US", BLUE, "b"),
           19.3, INK, limit=342)
    airplane(a)
    a.flow(473, 521, 123, BLUE, 7.4)
    a.box(525, 90, 158, 67, 12, "@blueTint", "#82AFC9", 1.2, True)
    view_icon(a, 554, 122)
    a.mid(626, 116, "View "+V1, 20, BLUE, "b")
    a.mid(626, 143, "13,090 US", 19.6, INK, "b")

    a.box(12, 168, 461, 94, 10, "@rose", "#DAA797", 1.1, True)
    a.text(26, 194, "T2:", 21, RED, "b")
    a.box(192, 175, 53, 24, 4, "#D7EAF9")
    # The earlier predicate is the antecedent of the underlined follow-up.
    a.path("M338 157 C338 169 218 154 218 170", stroke=BLUE, sw=1.55)
    a.oval(338, 157, 2.65, 2.65, WHITE, BLUE, 1.45)
    a.head(218, 176, BLUE, 90, .8)
    a.line(195.5, 196.8, 240.6, 196.8, BLUE, 1.35)
    a.text(70, 194, "“how many of "+span("them", BLUE, "b")+" end up in Canada?”",
           21, INK)
    a.text(28, 222, D2+":", 20.5, RED, "i")
    a.text(70, 222, "... FROM routes WHERE "+span("dst_apid IN CA", RED, "b"),
           19.3, INK)
    a.text(26, 249, "drops:", 18, RED, "b")
    a.box(82, 231.6, 177, 23.7, 6, "#FBE4DC")
    a.mid(170.5, 249, "AND src_apid IN US", 18, RED, "b", 171)
    a.line(88, 243.7, 253, 243.7, "#9D3729", 1.35)
    a.text(269, 249, "· clean exec, plausible", 18, SLATE, "i")
    a.flow(473, 521, 215, RED, 7.4)
    a.box(525, 173, 158, 84, 14, "@redTint", "#D18D7B", 1.25, True)
    a.disk(555, 200, 17.1, False)
    a.mid(623, 213, f"{DRAFT:,}", 34, RED, "b")
    a.line(543, 222, 665, 222, "#E3B5A5", .85)
    a.mid(604, 245, "gold: "+span(str(GOLD_N), GREEN, "b"), 20.5)
    a.add('</g>')


def evidence(a):
    a.add('<g id="containment-and-audit">')
    a.box(12, 273, 671, 126, 10, "@paper", "#D3CFC3", 1.05, True)
    a.line(268, 286, 268, 387, "#CECABE")
    a.mid(140, 297, "View Containment Violation", 18.9, INK, "b", 246)
    a.oval(140, 347.5, 117, 40, "@outside", RED, 1.6, ' stroke-dasharray="5.5 4"')
    a.oval(89, 347.5, 48.5, 27.8, "@inside", GREEN, 1.85)
    a.mid(89, 343, "In "+K1, 18.5, GREEN, "b")
    a.mid(89, 364, f"{GOLD_N} US", 18.25, GREEN, "b")
    a.mid(192.5, 343, K2+" − "+K1, 18.5, RED, "b")
    a.mid(192.5, 364, f"{LEAK:,} leak", 18.25, RED, "b")

    # An audit lens and the sample size bookend the same interval as the bar.
    a.oval(291, 289.5, 7.5, 7.5, "@blueTint", BLUE, 1.65)
    a.path("M296.5 295 L301.5 300", stroke=BLUE, sw=3.2)
    for xx, ht in [(287.8, 3.3), (291, 7.3), (294.2, 4.8)]:
        a.line(xx, 293-ht, xx, 293, BLUE, 1.55)
    a.text(309.5, 297, "Live-DB Audit of "+span(D2, INK, "i"), 19, INK, "b")
    a.end(668, 297, f"({DRAFT:,} rows)", 18.7, SLATE, "i")
    x, y, w, h = 283, 307, 386, 34
    p, q = x+w*GOLD_N/DRAFT, x+w*(GOLD_N+LEAK_CA)/DRAFT
    a.add(f'<clipPath id="bar"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="5"/></clipPath>')
    a.add('<g clip-path="url(#bar)">')
    for start, end, fill in [(x,p,"@barUS"), (p,q,"@barCA"), (q,x+w,"@barRest")]:
        a.box(start, y, end-start, h, 0, fill)
    a.add(f'<clipPath id="hatch"><rect x="{p}" y="{y}" width="{q-p}" height="{h}"/></clipPath>')
    a.add('<g clip-path="url(#hatch)">')
    for j in range(-16, int(q-p), 8):
        a.line(round(p+j+1.5, 3), y+h, round(p+j+17.5, 3), y, "#FFFFFF1E", 2)
    a.add('</g>')
    for i in (p,q):
        a.line(i, y, i, y+h, WHITE, 1.7)
    a.add('</g>')
    a.mid((p+x)/2, 331, str(GOLD_N), 21, WHITE, "b")
    a.mid((p+q)/2, 330.8, f"{LEAK_CA:,} CA (non-US)", 19.25, WHITE, "b")
    other = f'{OTHER}<tspan font-size="15.5" font-weight="400" font-style="italic"> other</tspan>'
    a.mid((q+x+w)/2, 330.2, other, 18.25, "#652515", "b", 65)
    a.path(f'M{p+1} 345 V349 H668 V345 M{(p+669)/2} 349 v2.4', stroke=RED, sw=1.4)
    a.mid((p+x)/2, 367.5, "US gold", 17.8, GREEN, "b")
    a.mid((p+669)/2, 367.5, f"{LEAK:,} outside "+K1+
          span(" (CA, UK, MX, ...)", RED), 17.9, RED, "b", 306)
    a.mid(476, 389, f"Exec-only retry sees valid scalar {DRAFT:,}.", 17.5, SLATE, "i")
    a.add('</g>')


def grid_icon(a, x, y):
    a.box(x, y, 18, 15, 2, "none", WHITE, 1.45)
    a.path(f'M{x} {y+5} h18 M{x} {y+10} h18 M{x+6} {y+5} v10', stroke=WHITE, sw=1.15)
    a.box(x+1, y+1, 16, 3.6, .8, "#DDECF5")


def relation(a, x, width, title, fields, upper):
    y, h = 453, 108
    a.box(x, y, width, h, 8, WHITE, "#9AADC0", 1.1, True)
    a.path(f'M{x} {y+33} v-25 q0 -8 8 -8 h{width-16} q8 0 8 8 v25 Z', "@navy")
    grid_icon(a, x+11, 462)
    a.text(x+37, 476, title, 18.9, WHITE, "b", limit=width-41)
    a.line(x+1, 523.5, x+width-1, 523.5, "#C6D1DC", .9)
    for row, (field, role, color, tint) in enumerate(fields):
        base = 511+37*row
        a.text(x+12, base, field, 18.45, color, "b" if role else "")
        if role:
            a.box(x+width-45, base-18.5, 35, 23.5, 5, tint)
            a.mid(x+width-27.5, base-.6, role, 17, color if upper else BLUE, "b")


def catalog(a):
    # Cloth-bound catalog with an ochre key.
    a.add('<g transform="translate(538 461)">')
    a.path("M6 4 L33 0 Q38 -1 38 4 V31 L8 37 Q1 39 1 32 V11 Q1 5 6 4Z",
           MULBERRY, "#4C395B", 1.35)
    a.path("M6 29 L37 24 V32 L6 37 C-1 37 -1 30 6 29Z", IVORY, "#4C395B", 1.35)
    a.path("M6 33 L36 28", stroke="#B39568", sw=1.05)
    a.path("M9 5 L9 28 M14 11 L32 8 M14 16 L26 14", stroke="#F8EEFF", sw=1.6)
    a.add('<g transform="translate(41 23) rotate(-37)">')
    a.path("M-8 -3 H-31 L-34 0 V7 H-29 V3 H-24 V7 H-19 V3 H-8 "
           "A9 9 0 1 0 -8 -3Z", SAND, "#785A30", 1.3)
    a.oval(1, 0, 3.5, 3.5, IVORY, "#785A30", 1.1)
    a.add("</g></g>")


def join_case(a):
    a.add('<g id="two-foreign-keys">')
    a.text(13, 439, span("(ii)", PLUM, "i")+" Multi-FK Join-Edge Drift"+
           span(" · network_1", PLUM), 22.5, INK, "b")
    a.end(682, 438, "SParC Dev", 19.5, SLATE, "i")
    relation(a, 12, 158, "Likes (T1)",
             [("student_id", "FK", GREEN, "#DBF0E8"), ("liked_id", "FK", RED, "#FBE6E0")], True)
    relation(a, 350, 157, "Highschooler",
             [("ID", "PK", INK, "#E0EDF9"), ("name, grade", "", SLATE, "")], False)
    a.mid(260, 488, "T3: given (John)", 18.5, GREEN, "b")
    a.path("M170 500 H338", stroke=TEAL, sw=2.65)
    a.head(349, 500, GREEN, scale=1.19)
    a.oval(170, 500, 3.3, 3.3, WHITE, TEAL, 2)
    a.path("M170 539 C229 541 285 534 338 517", stroke=RED, sw=2.55,
           attrs=' stroke-dasharray="6 5.2"')
    a.head(349, 513.5, RED, -18, 1.19)
    a.oval(170, 539, 3.3, 3.3, WHITE, RED, 2)
    a.mid(260, 557.5, "Flip: Cassandra", 18.5, RED, "b")
    a.box(528, 453, 155, 108, 9, "@lavender", "#B4A3CA", 1, True)
    catalog(a)
    a.mid(631, 474, "Catalog", 19, PLUM, "b")
    a.mid(631, 494, "Witness", 19, PLUM, "b")
    a.mid(605.5, 519, "0 scans", 18.7, SLATE)
    a.box(538, 527, 135, 27, 6, "#D9F0E7")
    a.mid(605.5, 547, "John = Gold", 18.6, GREEN, "b")
    a.add('</g>')


def probe(a):
    a.add('<g id="anti-join-probe">')
    a.text(718, 77, span("Stage 2:", GREEN)+" Bounded "+span("O(k)", INK, "i")+
           " Anti-Join Probe "+span("(§4.2)", SLATE, "i"), 22.5, INK, "b", limit=520)
    a.box(1251, 54, 137, 29, 14.5, "@jadeTint", "#7EB5A6", 1)
    a.mid(1319.5, 75, "0 LLM calls", 18.6, GREEN, "b")
    a.box(717, 90, 671, 106, 10, "@mint", "#A8C9BE", 1.1, True)
    # Separate input key sets by color and typography, preserving SQL reading order.
    base = span("SELECT DISTINCT ", BLUE)+span("rid ", GOLD, "i")
    first = (base + span("FROM ", BLUE)+"routes "+span("WHERE ", BLUE)
             + span("dst_apid IN CA ", RED)+span("("+K2+")", RED, "i"))
    second = (span("EXCEPT ", GREEN)+base+"... "+span("src_apid IN US ", BLUE)
              + span("("+K1+") ", BLUE, "i")+span("LIMIT 5", GREEN))
    a.text(733, 117, first, 20.35, INK, "b", limit=643)
    a.text(733, 148, second, 20.35, INK, "b", limit=643)
    a.line(733, 159, 1372, 159, "#B7D4C9", .95)
    a.path("M739 170 V182 H750 M739 176 H750", stroke=TEAL, sw=1.5)
    for x,y in ((739,169),(752,176),(752,182)):
        a.box(x-2.3,y-2,4.6,4,1,WHITE,GREEN,1.25)
    a.text(766, 184, span("EXPLAIN", SLATE, "b")+" / key-arity selector  ·  "
           +span("fetchmany(k+1)", GREEN, "bi")+"  ·  4-valued status", 18.8, SLATE, limit=612)
    a.add('</g>')


def database(a):
    a.add('<g id="read-only-database">')
    a.path("M770 196 V219", stroke=GREEN, sw=2)
    a.oval(770, 196, 3.25, 3.25, WHITE, GREEN, 1.8)
    a.head(770, 226, GREEN, 90, .98)
    a.ground(770, 341, 51)
    a.add('<g transform="translate(770 240)">')
    edge = "#285C54"
    # One continuous two-tone body, a solid label band and a paper-tinted cap.
    a.path("M-43 0 V86 c0 16 86 16 86 0 V0 Z", "@dbBody", edge, 1.2)
    a.path("M-43 24 c0 16 86 16 86 0 V55 c0 16 -86 16 -86 0 Z", EMERALD, edge, 1.15)
    a.oval(0, 0, 43, 12.2, "#ABCBC0", edge, 1.2)
    for top in (0, 57):
        for x, y in [(-35, 16), (-28.5, 18.6)]:
            a.oval(x, top+y, 1.9, 2.3, edge, "#AACBBF", .75)
    a.mid(0, 56, "SQLite", 20, WHITE, "b")
    a.add('<g transform="translate(31 82)">')
    a.path("M-8 0 V-6 A8 8 0 0 1 8 -6 V0", stroke="#704F28", sw=5.9)
    a.path("M-8 0 V-6 A8 8 0 0 1 8 -6 V0", stroke=SAND, sw=3.4)
    a.box(-13, -1, 26, 20, 3.5, OCHRE, "#704F28", 1.3)
    a.oval(0, 7, 2.8, 2.8, WHITE)
    a.path("M-1.1 8 L-1.9 14 H1.9 L1.1 8Z", WHITE)
    a.add('</g></g>')
    a.mid(770, 364, "Live DB", 20, GREEN, "b")
    a.mid(770, 386, "read-only", 18.5, SLATE, "i")
    a.mid(844, 277, "k ≤ 5", 19.6, GREEN, "bi")
    a.flow(814, 873, 292, TEAL, 10)
    a.add('</g>')


def counterexamples(a):
    a.add('<g id="leaked-counterexamples">')
    a.box(877, 213, 511, 185, 8, WHITE, "#B6C6D0", 1, True)
    a.path("M877 247 V221 Q877 213 885 213 H1380 Q1388 213 1388 221 V247Z", "@navy")
    a.box(1113, 213, 160, 34, 0, "@cherry")
    a.box(1113, 247, 160, 114, 0, "@rose")
    cols = (919.5, 1037.5, 1193, 1330.5)
    for x, field in zip(cols, ("rid", "origin airport", "src ctry", "dest")):
        a.mid(x, 236.5, field, 18.45, WHITE, "b")
    for x in (962,1113,1273):
        a.line(x, 221, x, 239, "#FFFFFF66", .9)
        a.line(x, 247, x, 361, "#CED8DC", .8)
    for y in (281,315):
        a.line(878, y, 1387, y, "#CED8DC", .85)
    # Group the last keys as in the brief, but identify the example route as 351's.
    rows = (("349", "Akulivik (3H)", "Ivujivik"),
            ("350", "Akulivik (3H)", "Puvirnituq"),
            ("351–353", "Kangiqsualujjuaq", "Kuujjuaq"))
    for i, (rid, origin, dest) in enumerate(rows):
        y = (270,304,344)[i]
        a.mid(cols[0], y-(9 if i==2 else 0), rid, 18, INK, "b", 79)
        a.mid(cols[1], y, origin, 18.1, INK, limit=147)
        a.mid(cols[2], y, "Canada (non-US)", 18, RED, "b", 153)
        a.mid(cols[3], y, dest, 18.1, INK, limit=108)
    a.mid(cols[0], 354, "351 shown", 16.75, SLATE, "i", 78)
    a.path("M877 361 H1388 V390 Q1388 398 1380 398 H885 Q877 398 877 390Z", "@lavender")
    a.line(877, 361, 1388, 361, "#BBADCD", 1.05)
    a.mid(1132.5, 385.5, span("Witness W:", PLUM, "b")+
          " 5 leaked keys + dropped pred. "+span("(4%–17% flagged)", PLUM, "i"),
          18.2, INK, limit=499)
    a.box(1122, 405, 21, 12, 0, WHITE)
    a.oval(1132.5, 398, 3.3, 3.3, WHITE, GREEN, 1.8)
    a.line(1132.5, 401, 1132.5, 414, GREEN, 2.3)
    a.head(1132.5, 422, GREEN, 90, 1)
    a.add('</g>')


def shield(a, cx, cy):
    # An ochre border frames a white undo arrow and check on a solid field.
    a.ground(cx, cy+47, 44)
    a.add(f'<g transform="translate({cx} {cy})">')
    a.path("M0 -47 Q18 -34 41 -31 V-4 Q41 28 0 47 Q-41 28 -41 -4 V-31 Q-18 -34 0 -47Z",
           SAND, "#755C37", 1.3)
    a.path("M0 -40 Q16 -29 35 -26 V-5 Q35 23 0 40 Q-35 23 -35 -5 V-26 Q-16 -29 0 -40Z",
           EMERALD, "#16564A", 1.2)
    a.path("M-18 -8 A19.6 19.6 0 1 1 -18 8", stroke=WHITE, sw=3.4)
    a.path("M-24 -15 L-20 -1 L-9 -10Z", WHITE)
    a.path("M-8 .3 L-1.8 6.3 L10 -6.2", stroke=WHITE, sw=4.8)
    a.add('</g>')


def repair(a):
    a.add('<g id="witness-gated-repair">')
    a.text(718, 439, span("Stage 3:", GREEN)+" Witness-Gated Repair "+
           span("(§4.3)", SLATE, "i"), 22.5, INK, "b")
    a.end(1387, 438, "same LLM · rollback", 19.5, SLATE, "i")
    a.box(717, 453, 364, 108, 10, "@mint", "#A3C8B9", 1.1, True)
    a.text(734, 480, span("SELECT ", BLUE)+"count(*) "+span("FROM ", BLUE)+"routes",
           20.5, INK, "b", limit=332)
    a.text(734, 510, span("WHERE ", BLUE)+"dst_apid IN CA", 20.5, INK, "b")
    a.box(728, 519, 342, 33, 6, "@jadeTint", "#62A68E", 1.15)
    a.text(735, 542, "AND src_apid IN US "+span("(restored)", GREEN, "i"),
           20.25, GREEN, "b", limit=329)
    a.flow(1081, 1119, 506, TEAL, 5.5)
    shield(a, 1162, 505)
    a.flow(1203, 1235, 506, TEAL, 5.5)
    a.box(1239, 459, 149, 96, 14, "@jadeTint", "#65A78E", 1.3, True)
    a.disk(1269, 492, 18, True)
    a.mid(1331, 505, str(GOLD_N), 39, GREEN, "b")
    a.line(1253, 516, 1374, 516, "#94C5B2", .95)
    a.mid(1313.5, 542, "= Gold Match", 20, GREEN, "b", limit=140)
    a.add('</g>')


def html_document():
    a = Art()
    for component in (frame, dialogue, evidence, join_case, probe,
                      database, counterexamples, repair):
        component(a)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Silent cross-turn dependency loss and ViewGuard repair</title>
<style>
@page {{ size: {W}px {H}px; margin: 0 }}
html, body {{ margin: 0; background: white; print-color-adjust: exact;
             -webkit-print-color-adjust: exact }}
svg {{ width: {W}px; height: {H}px; display: block; text-rendering: geometricPrecision;
      font-family: 'Times New Roman', Times, serif; stroke-linejoin: round; stroke-linecap: round }}
text {{ white-space: pre }}
.sub {{ font-size: 73%; baseline-shift: -4px }}
.lift {{ filter: url(#soft) }}
.print-depth {{ display: none }}
@media print {{
  .lift {{ filter: none }}
  .print-depth {{ display: inline }}
}}
</style></head><body>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" role="img" aria-labelledby="title description">
<title id="title">Silent Cross-Turn Dependency Loss and ViewGuard</title>
<desc id="description">The flight query returns 1,847 routes. A bounded probe finds five
leaked keys. Restoring the prior source constraint recovers the gold count of 364.
The network example shows two different foreign keys to the same primary key.</desc>
<defs>
{gradients()}
<filter id="soft" x="-15%" y="-25%" width="130%" height="155%" color-interpolation-filters="sRGB">
<feDropShadow dx="0" dy="1.9" stdDeviation="1.85" flood-color="#162A3B" flood-opacity=".06"/>
</filter>
</defs>
<rect width="{W}" height="{H}" fill="white"/>
{a.finish()}
</svg></body></html>
"""


def inspect_layout(page):
    issues = page.evaluate("""async () => {
      await document.fonts.ready
      const svg = document.querySelector('svg')
      const boundary = svg.getBoundingClientRect()
      const issues = []
      for (const el of svg.querySelectorAll('text')) {
        const b = el.getBoundingClientRect(), w = Number(el.dataset.width)
        if (b.left < 0 || b.top < 0 || b.right > boundary.right || b.bottom > boundary.bottom
            || b.width <= 0 || (w && b.width > w + .5)) {
          issues.push([el.textContent, b.left, b.top, b.width, w])
        }
      }
      return issues
    }""")
    require(not issues, f"SVG type exceeds its assigned space: {issues}")


def load_system_type(page):
    """Share one face per style across all sizes in Chromium's macOS PDF writer.

    CoreText otherwise supplies a new font instance per size. The four local fonts
    are loaded only in the offline page. The HTML contains no copied font files.
    Other operating systems use normal font discovery and the same PDF checks.
    """
    directory = Path("/System/Library/Fonts/Supplemental")
    faces = [("", "normal", "400"), (" Bold", "normal", "700"),
             (" Italic", "italic", "400"), (" Bold Italic", "italic", "700")]
    files = [directory / f"Times New Roman{suffix}.ttf" for suffix, _, _ in faces]
    if all(f.is_file() for f in files):
        for file, (_, style, weight) in zip(files, faces):
            data = base64.b64encode(file.read_bytes()).decode("ascii")
            page.evaluate("""async ([data, style, weight]) => {
                const face = new FontFace("Times New Roman",
                    "url(data:font/ttf;base64," + data + ")", {style, weight})
                await face.load()
                document.fonts.add(face)
            }""", [data, style, weight])


def render(html, work):
    # Playwright launches a new headless process with an ephemeral profile and pipe.
    with sync_playwright() as pw:
        options = {}
        if not Path(pw.chromium.executable_path).exists():
            options["channel"] = "chrome"
        else:
            options["executable_path"] = pw.chromium.executable_path
        browser = pw.chromium.launch(headless=True, **options, args=[
            "--disable-background-networking", "--disable-sync", "--no-first-run"])
        try:
            page = browser.new_page(viewport={"width": W, "height": H},
                                    device_scale_factor=SCALE, offline=True)
            page.set_content(html, wait_until="load")
            load_system_type(page)
            inspect_layout(page)
            png = page.screenshot(type="png", scale="device", animations="disabled")
            page.emulate_media(media="print")
            inspect_layout(page)
            pdf = page.pdf(print_background=True, prefer_css_page_size=True,
                           display_header_footer=False)
            print(f"Headless Chromium {browser.version}, SVG layout checked.")
        finally:
            browser.close()
    # pHYs specifies pixels per metre. Keep every compressed screenshot byte intact.
    require(png[:8] == b"\x89PNG\r\n\x1a\n" and
            struct.unpack(">II", png[16:24]) == (W*SCALE, H*SCALE), "Bad PNG dimensions")
    ppm = round(600 / .0254)
    data = b"pHYs"+struct.pack(">IIB", ppm, ppm, 1)
    chunk = struct.pack(">I", 9)+data+struct.pack(">I", zlib.crc32(data))
    pos, chunks = 8, [png[:8]]
    while pos < len(png):
        n = 12+struct.unpack_from(">I", png, pos)[0]
        require(pos+n <= len(png), "Invalid PNG chunk")
        kind = png[pos+4:pos+8]
        if kind != b"pHYs":
            chunks.append(png[pos:pos+n])
        if kind == b"IHDR":
            chunks.append(chunk)
        pos += n
    (work / (STEM+".png")).write_bytes(b"".join(chunks))
    # Chromium rounds paper dimensions to printer units. Crop the blank overhang
    # and place the page as a PDF form, retaining real text and gradient shadings.
    clip = fitz.Rect(0, 0, W*.75, H*.75)
    with fitz.open(stream=pdf, filetype="pdf") as src, fitz.open() as dst:
        require(len(src) == 1 and abs(src[0].rect.width-clip.width) < 1 and
                abs(src[0].rect.height-clip.height) < 1, "Unexpected Chromium print area")
        out = dst.new_page(width=WIDTH_PT, height=HEIGHT_PT)
        out.show_pdf_page(out.rect, src, 0, clip=clip, keep_proportion=False)
        dst.set_metadata({"title": "Silent Cross-Turn Dependency Loss and ViewGuard Repair"})
        dst.save(str(work / (STEM+".pdf")), deflate=True, garbage=4, no_new_id=True)


def verify(pdf):
    with fitz.open(pdf) as doc:
        require(len(doc) == 1, "Expected exactly one PDF page")
        page = doc[0]
        for area in (page.rect, page.mediabox, page.cropbox):
            require(abs(area.width-WIDTH_PT) < .001 and abs(area.height-HEIGHT_PT) < .001,
                    f"Wrong page size {area}")
        # MuPDF may return zero-byte virtual images for PDF axial shadings in
        # get_image_info(). Inspect actual image resources and paint operations,
        # including inline images. Poppler independently checks the full page.
        require(not page.get_images(full=True)
                and not any(op == "fill-image" for op, _ in page.get_bboxlog())
                and not any(doc.xref_get_key(i, "Subtype")[1] == "/Image"
                            for i in range(1, doc.xref_length())),
                "Raster content in the PDF. Check print styles and filters.")
        fonts = page.get_fonts(full=True)
        names = set()
        for xref, _, subtype, full_name, *_ in fonts:
            name = full_name.split("+")[-1]
            require(name.startswith("TimesNewRomanPS") and "Type3" not in subtype.replace(" ", "")
                    and doc.extract_font(xref)[3], f"Unsupported or missing font {full_name}")
            names.add(name)
        require(names, "No embedded fonts")
        body = " ".join(page.get_text().split())
        require(not re.search(r"!|\bV(?:9|10)\b", body, re.I), "Forbidden visible text")
        for term in ("Silent Cross-Turn", "ViewGuard", "them", "13,090", "1,847",
                     "364", "1,483", "1,151", "332", "Cassandra", "John", "EXCEPT",
                     "LIMIT 5", "SQLite", "Akulivik", "Ivujivik", "Puvirnituq",
                     "Kangiqsualujjuaq", "Kuujjuaq", "4%–17%", "Gold Match", "fetchmany"):
            require(term in body, f"Missing from PDF text layer: {term}")
        print(f"PyMuPDF {page.rect.width:g} x {page.rect.height:g} pt, no images, "
              f"{len(fonts)} embedded fonts: {', '.join(sorted(names))}.")
    for cmd in (["pdffonts"], ["pdfimages", "-list"]):
        if shutil.which(cmd[0]):
            output = subprocess.run([*cmd, str(pdf)], capture_output=True,
                                    text=True, check=True).stdout.splitlines()[2:]
            if cmd[0] == "pdffonts":
                require(output and all("TimesNewRomanPS" in row and "Type 3" not in row
                    and row.split()[-5] == "yes" for row in output), "pdffonts: "+str(output))
            else:
                require(not output, "pdfimages: "+str(output))
            print(f"{cmd[0]}: {len(output)} entries")


def main():
    check_case()
    html = html_document()
    with tempfile.TemporaryDirectory(prefix=".fig1-", dir=ROOT) as path:
        work = Path(path)
        old_tmp = os.environ.get("TMPDIR")
        os.environ["TMPDIR"] = str(work)
        try:
            (work / (STEM+".html")).write_text(html, encoding="utf-8")
            render(html, work)
            verify(work / (STEM+".pdf"))
            for ext in ("html", "png", "pdf"):
                name = f"{STEM}.{ext}"
                (work / name).replace(ROOT / name)
            print(f"Published {STEM}: {W*SCALE} x {H*SCALE} PNG, 600 dpi, HTML and PDF.")
        finally:
            if old_tmp is None:
                os.environ.pop("TMPDIR", None)
            else:
                os.environ["TMPDIR"] = old_tmp


if __name__ == "__main__":
    main()
