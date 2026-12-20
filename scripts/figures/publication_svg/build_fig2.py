"""Rebuild MemTrace Figure 2 next to this script, with no network requests.

Requires Python 3.9+, playwright, pymupdf, Chromium and Times New Roman.
Run: python3 -B build_fig2.py
FIG2_CHROMIUM may point to a local Chromium or Chrome executable.
"""

import math
import os
import re
import shutil
import struct
import tempfile
import zlib
from html import escape
from pathlib import Path
from xml.etree import ElementTree

import pymupdf as fitz
from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parent
STEM = "fig2_arch"
W, H, SCALE = 1440, 560, 3
PAPER = (518.4, 201.6)
INK, BODY, SILT = "#111827", "#26384B", "#45596D"
BLUE, GOLD, GREEN, PLUM, RED = "#1F4E79", "#9A5B13", "#155E50", "#604476", "#AC3828"
JADE, VIOLET = "#0D7966", "#69458A"
WHITE, IVORY = "#FFFFFF", "#FAF9F5"
OCHRE, SAND, EMERALD, MULBERRY = "#B58A4A", "#C7A36B", "#1D6F5E", "#624A7A"
NO = "none"


def gradient(name, colors, horizontal=False):
    """Use two opaque ink tones so Chromium emits native axial PDF shadings."""
    coords = 'x2="100%" y2="0%"' if horizontal else 'x2="0%" y2="100%"'
    start, end = colors
    return (f'<linearGradient id="{name}" {coords}><stop offset="0%" stop-color="{start}"/>'
            f'<stop offset="100%" stop-color="{end}"/></linearGradient>')


def definitions():
    vertical = {
        "paper": [IVORY, "#F3F5F6"],
        "session": ["#F2F6F8", "#E6EFF5"],
        "inert": ["#F4F7F8", "#E9EFF4"],
        "algebra": [IVORY, "#F8F1E3"],
        "witness": ["#F2F7F3", "#E6F2EC"],
        "lilac": ["#F6F3F8", "#EDE8F3"],
        "rollback": ["#F4F0F6", IVORY],
        "verified": ["#E6F3ED", "#D6ECE3"],
        "pass": ["#EEF6F1", "#E0F0E8"],
        "fast": ["#ECF6F0", "#DCEFE6"],
        "navy": ["#436D90", "#345A7B"],
        "slate": ["#354B60", "#2B4055"],
        "ice": ["#C2D8E5", "#A3C2D6"],
        "aqua": ["#B2D2C6", "#93BDAF"],
        "indigo": ["#D9CFE3", "#C6B6D5"],
    }
    horizontal = {
        "sqlBody": ["#7295AE", "#527993"],
        "duckBody": ["#659D8F", "#498476"],
    }
    return ("<defs>" + "".join(gradient(k, v) for k, v in vertical.items())
            + "".join(gradient(k, v, True) for k, v in horizontal.items()) + "</defs>")


def paint(color):
    return color if color.startswith("#") or color == NO else f"url(#{color})"


def style(fill, stroke, width):
    return (f'fill="{paint(fill)}" stroke="{paint(stroke)}" stroke-width="{width}"'
            if stroke != NO else f'fill="{paint(fill)}"')


def box(x, y, w, h, r, fill, stroke=NO, sw=1):
    return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" '
            f'{style(fill, stroke, sw)}/>')


def oval(x, y, rx, ry, fill, stroke=NO, sw=1):
    return f'<ellipse cx="{x}" cy="{y}" rx="{rx}" ry="{ry}" {style(fill, stroke, sw)}/>'


def dot(x, y, r, fill, stroke=NO, sw=1):
    return oval(x, y, r, r, fill, stroke, sw)


def path(d, fill, stroke=NO, sw=1):
    return f'<path d="{d}" {style(fill, stroke, sw)}/>'


def line(d, stroke, sw=1):
    return path(d, NO, stroke, sw)


def place(x, y, content, scale=1, angle=0):
    return f'<g transform="translate({x} {y}) rotate({angle}) scale({scale})">{content}</g>'


def card(x, y, w, h, r, fill, edge, sw=1, lifted=False):
    # Flat vector silhouettes give the contact edge of paper without SVG filters.
    shadow = ""
    if lifted:
        shadow = (f'<g fill-opacity=".02">{box(x-1, y+2.6, w+2, h+1, r+1, INK)}</g>'
                  f'<g fill-opacity=".04">{box(x, y+1.55, w, h, r, INK)}</g>')
    return shadow + box(x, y, w, h, r, fill, edge, sw)


def span(s, color=None, italic=False, weight=None, size=None, attrs=""):
    props = [attrs]
    if color:
        props.append(f'fill="{color}"')
    if italic:
        props.append('font-style="italic"')
    if weight:
        props.append(f'font-weight="{weight}"')
    if size:
        props.append(f'font-size="{size}"')
    return '<tspan ' + ' '.join(props) + '>' + escape(s) + '</tspan>'


def it(s):
    return span(s, italic=True)


def mathvar(symbol, sub="t", sup=""):
    # Share the horizontal position of numerator and subscript. In TNR Italic
    # a "t" occupies .278em, i.e. .19em at the 69% script size.
    result = it(symbol)
    if sub:
        result += span(sub, italic=(sub != "1"), size="69%", attrs='baseline-shift="-24%"')
    if sup:
        result += span(sup, size="69%", attrs='dx="-.25em" baseline-shift="61%"')
    return result


def txt(x, y, s, size=17, color=BODY, bold=False, anchor="middle", italic=False, spacing=0):
    # All literal input is escaped; rich runs are composed by the helpers above.
    if "<tspan" not in s:
        s = escape(s)
    weight = 700 if bold else 400
    extra = ' font-style="italic"' if italic else ''
    if spacing:
        extra += f' letter-spacing="{spacing}"'
    return (f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
            f'fill="{color}" text-anchor="{anchor}"{extra}>{s}</text>')


def pill(x, y, w, h, s, size, color, fill=WHITE, stroke=NO, sw=1):
    return (box(x-w/2, y-h/2, w, h, h/2, fill, stroke, sw)
            + txt(x, y+size*.333, s, size, color, True))


def head(x, y, angle, color, scale=1):
    return place(x, y, path("M0 0L-11 -5.35L-8.6 0L-11 5.35Z", color), scale, angle)


def port(x, y, color, r=3.65):
    return dot(x, y, r, WHITE, color, 1.9)


def conduit(d, color, pale, end, angle=0, start=None, weight=2.65):
    return (line(d, pale, weight+4.0) + line(d, color, weight)
            + (port(*start, color) if start else "") + head(*end, angle, color, weight/2.4))


def headers():
    rows = [
        (8, 269, "Inputs & Inertness Gate", "§2.1"),
        (286, 591, "Stage 1: Algebraic Fast Path", "§4.1"),
        (608, 1115, "Stage 2: Plan-Aware DBMS Witness Engine", "§4.2"),
        (1132, 1432, "Stage 3: Witness-Gated Repair", "§4.3"),
    ]
    result = ""
    for i, (x0, x1, title, ref) in enumerate(rows, start=1):
        result += box(x0, 6, 23, 23, 1.05, INK)
        result += txt(x0+11.5, 24.2, str(i), 19.5, WHITE, True)
        result += txt(x0+29.5, 24, title, 18.7, INK, True, "start",
                      spacing=-.44 if i == 4 else -.25)
        result += txt(x1-.6, 24, ref, 16.7, SILT, anchor="end", italic=True)
        result += line(f"M{x0} 37H{x1}", INK, 1.25)
    return result


# The three context glyphs use a common 32 by 30 drawing grid.
def dialogue():
    return (
        path("M13 8H27Q31 8 31 12V21Q31 25 27 25H26L27 30L20 25H13Q9 25 9 21V12Q9 8 13 8Z",
             "ice", BLUE, 1.35)
        + line("M17 20H26", "#5285AD", 1.35)
        + path("M5 1H20Q24 1 24 5V14Q24 18 20 18H12L4 24L5 18Q1 18 1 14V5Q1 1 5 1Z",
               "navy", "#123857", 1.35)
        + "".join(dot(x, 10, 1.52, WHITE) for x in (7, 12.5, 18)))


def views():
    return (
        path("M1 16L16 23L31 16V21L16 28L1 21Z", "navy", BLUE, 1.25)
        + path("M1 16L16 9L31 16L16 23Z", "ice", BLUE, 1.3)
        + path("M1 8L16 1L31 8V12L16 19L1 12Z", "navy", BLUE, 1.35)
        + path("M1 8L16 1L31 8L16 15Z", "ice", BLUE, 1.3)
        + line("M6 5.7L21 12.6M11 3.4L26 10.3M9 11.5L24 4.5", WHITE, 1.15))


def schema():
    return (line("M8 14H16V6H24M16 14V24H24", BLUE, 2)
            + "".join(box(x, y, 10, 9, 2, fill, border, 1.4)
                      for x, y, fill, border in [(1, 9.5, SAND, GOLD), (21, 1, "ice", BLUE),
                                                 (21, 19, "ice", BLUE)]))


def turn_back(color, width=2.6):
    return (line("M5 8H15C26 8 26 22 15 22H10", color, width)
            + path("M0 8L10 0V16Z", color))


def input_zone():
    result = card(8, 48, 244, 187, 13, "session", "#C2D5E4")
    result += txt(130, 76, "Session Context", 21, INK, True)
    result += line("M25 69H49M211 69H235", "#92ADC7", 1.15)
    entries = [
        (dialogue(), "Utterances " + mathvar("u", "1") + ".." + mathvar("u")),
        (views(), "Prior views " + mathvar("V", "1") + ".." + mathvar("V", "t−1")),
        (schema(), "Schema " + it("S") + " = (" + it("R, K, F") + ")"),
    ]
    for pos, (icon, label) in enumerate(entries):
        y = 107+32*pos
        result += place(26, y-18, icon, .84)
        result += txt(66, y, label, 18.4, BODY, anchor="start")
    # Two staggered paper edges identify the draft, independently of the gate.
    result += place(130, 232, box(-109, -42, 218, 84, 6, "#CBDDEB", "#8DAEC9"), angle=-2.6)
    sheet = "M23 189H221L244 212V268Q244 275 237 275H23Q16 275 16 268V196Q16 189 23 189Z"
    result += f'<g fill-opacity=".07">{place(0, 2.5, path(sheet, INK))}</g>'
    result += path(sheet, "paper", "#87A8C4", 1.1)
    result += path("M221 189V207Q221 212 226 212H244Z", "ice", "#7C9FBE")
    result += txt(130, 213, "Agent Draft " + mathvar("d"), 20.2, BLUE, True)
    result += txt(130, 237, "Model-agnostic wrapper", 17.5, BODY, italic=True)
    result += txt(130, 261, "1-Shot · MTSQL · CQR · CoE", 15.9, BLUE, True)
    result += conduit("M130 276V290", BLUE, "#E0EBF4", (130, 299), 90, weight=2.35)
    result += f'<g fill-opacity=".06">{path("M130 300L199 341L130 382L61 341Z", INK)}</g>'
    result += path("M130 298L199 339L130 380L61 339Z", "#E5EEF5", BLUE, 1.55)
    result += txt(130, 346.5, it("t")+" &gt; 1?", 23, INK, True)
    result += conduit("M130 381V420", SILT, "#E9EEF2", (130, 429), 90, (130, 381), 2.3)
    result += pill(130, 402, 93, 25, "No ("+it("t")+" = 1)", 16.6, BODY, IVORY, "#A5B7C7")
    result += card(8, 430, 244, 121, 11, "inert", "#A8BFD3", 1.15)
    result += place(34, 448, turn_back(BLUE), .86)
    result += txt(64, 465, "Inertness " + span("(Prop. 1)", BLUE, weight=400, size=17.8),
                  20, INK, True, "start")
    result += line("M25 478H235", "#B1C6D6")
    result += txt(130, 504, "Return " + mathvar("d") + " verbatim", 18.5, BODY)
    result += txt(130, 532, "0 DB probes · 0 calls", 17.7, BLUE, True)
    return result


def ast():
    nodes = [(26, 7, SAND, GOLD), (10, 25, "ice", BLUE), (41, 25, "aqua", GREEN),
             (28, 44, SAND, GOLD), (53, 44, "ice", BLUE)]
    result = (line("M26 11V13Q26 16 23 16H13Q10 16 10 19V23"
                   "M26 11V13Q26 16 29 16H38Q41 16 41 19V23"
                   "M41 30V32Q41 35 38 35H31Q28 35 28 38V42"
                   "M41 30V32Q41 35 44 35H50Q53 35 53 38V42", "#6B5335", 2.35))
    for x, y, fill, border in nodes:
        result += box(x-7, y-5.4, 14, 11.2, 3, fill, border, 1.7)
    return result


def contract_icons():
    # Highlight the carried column, the intersection, and the nested scope.
    table = (box(0, 4, 30, 25, 2.5, WHITE, GOLD, 1.55)
             + path("M1 11V7Q1 5 3 5H27Q29 5 29 7V11Z", SAND)
             + line("M1 12H29M1 20H29M10 12V29M20 12V29", OCHRE, 1.15)
             + box(21, 12, 8, 16, .6, "#EBDAB9")
             + dot(28, 6, 7.1, EMERALD, WHITE, 1.2)
             + line("M24.5 6H31.5M28 2.5V9.5", WHITE, 1.95))
    venn = (dot(11.8, 16, 11.2, "#F3E7D1", GOLD, 1.5)
            + dot(22.2, 16, 11.2, "#F6F8F9", BLUE, 1.5)
            + path("M17 6.08C25 10.15 25 21.85 17 25.92C9 21.85 9 10.15 17 6.08Z",
                   OCHRE, GOLD, 1.25))
    reset = (box(0, 2, 28, 23, 3, SAND, GOLD, 1.55)
             + box(5, 7, 23, 18, 2, "#F3E7D1", GOLD, 1.2)
             + box(10, 12, 23, 18, 2.7, WHITE, GOLD, 1.55)
             + place(14, 14, turn_back(GOLD, 3.2), .62))
    return table, venn, reset


def algebra():
    result = card(299, 48, 262, 441, 13, "algebra", "#E4D1AE")
    result += place(307, 59, ast(), .81)
    result += txt(365, 76, "SQLGlot AST Fast Path", 18.1, INK, True, "start")
    result += txt(365, 99, "0 LLM calls · conservative", 16.5, GOLD, anchor="start")
    contracts = [
        ("AddProj " + span("(Prop. 3)", GOLD, size=16.5, weight=400), "FK-to-PK lossless carry"),
        ("SetComp", "unsat AND to INTERSECT"),
        ("SubScope & TurnScope", "MAX/MIN inner & resets"),
    ]
    for i, ((label, detail), icon) in enumerate(zip(contracts, contract_icons())):
        y = 114+i*61
        result += card(307, y, 246, 53, 6, IVORY, "#D9BB87", 1, True)
        result += path(f"M313 {y}h.5v53h-.5q-6 0-6-6v-41q0-6 6-6Z", OCHRE)
        result += place(321, y+11, icon, .94)
        result += txt(361, y+21, label, 18, INK, True, "start", spacing=-.1)
        result += txt(361, y+42, detail, 16, BODY, anchor="start", spacing=-.08)
    for j, pos in enumerate([11, 20, 8]):
        result += line(f"M316 {308+j*7}h25", GOLD, 1.75)
        result += dot(316+pos, 308+j*7, 3.25, SAND, GOLD, 1.25)
    result += txt(351, 322, "Override & Drift Guards", 18.1, GOLD, True, "start")
    result += txt(430, 348, "Suppress on " + span('"instead",', RED, italic=True), 17.2)
    result += txt(430, 370, span('"switch",', RED, italic=True) + " coord., Top-K.", 17.2)
    result += conduit("M430 378V388", GOLD, "#F7E5C6", (430, 396), 90, weight=2.1)
    result += pill(430, 419, 246, 43, "Re-parse & Read-Only Check", 17.7, WHITE, "slate")
    result += line("M430 441V453M430 479V489", JADE, 2.4)
    result += txt(430, 471, "valid edit "+mathvar("q", sup="(1)")+" != "+mathvar("d"),
                  18, GREEN, True)
    return result


def selector_icon():
    return (line("M4 16H10C18 16 11 4 21 4H28M10 16H28M10 16C18 16 11 28 21 28H28", GREEN, 2)
            + dot(4, 16, 3.7, WHITE, GREEN, 1.8)
            + "".join(dot(28, j, 3.7, c, b, 1.3) for j, c, b in
                      [(4, "aqua", GREEN), (16, "ice", BLUE), (28, "indigo", PLUM)]))


def lens():
    return (line("M19 19L31 31", MULBERRY, 6.4)
            + dot(13, 13, 12, SAND, "#4B365F", 1.35)
            + dot(13, 13, 9.5, "indigo", PLUM, 1.2)
            + line("M8.2 14.1L11.9 17.7L18.6 10.6", "#483565", 2.3))


def key():
    return (path("M10 1A9 9 0 1 0 10 19Q16 19 18.3 13H23L25.5 10.2L28.4 13L31 10.2"
                 "L33.6 13L38.6 8.5L34.8 6H18.1Q15 1 10 1Z", SAND, "#785A30", 1.5)
            + dot(8, 10, 3.15, IVORY, "#785A30", 1.2))


def plan_selector():
    result = card(628, 48, 263, 278, 12, "witness", "#AACFC2", 1.1)
    result += place(652, 55, selector_icon(), .84)
    result += txt(691, 76, "Plan-Aware Selector", 20.4, INK, True, "start")
    result += txt(759.5, 99, "EXPLAIN / key arity · O(k) xfer", 16.6, GREEN)
    plans = [
        (place(641, 143, key(), .86, -38), GREEN, "Indexed PK (SEARCH)", "NOT EXISTS ... LIMIT k"),
        (place(640, 187, views()), BLUE, "Unindexed / Derived", "EXCEPT ... LIMIT k (B-tree)"),
        (place(641, 251, key(), .72, -15) + place(643, 264, key(), .72, -15),
         PLUM, "DuckDB Composite PK", "Vectorized Hash Anti-Join"),
    ]
    for i, (icon, color, name, detail) in enumerate(plans):
        y = 114+i*61
        result += line(f"M640 {y-4}H879", "#B2D3C7", 1)
        result += icon
        result += txt(681, y+21, name, 17.9, color, True, "start")
        result += txt(681, y+42, detail, 16.4, BODY, anchor="start", spacing=-.07)
    result += path("M628.6 294H890.4V314Q890.4 325.4 879 325.4H640Q628.6 325.4 628.6 314Z",
                   "#D5EBE3")
    result += txt(759.5, 315, "Comp-PK · HAVING · Top-K · CTE", 15.6, "#144E44", True,
                  spacing=-.13)
    return result


def cylinder(x, y, name, body, cap, band, edge):
    # Keep the original drum seams, with a single ink stroke per contour.
    s = f'<g fill-opacity=".06">{oval(0, 75, 48, 5.3, INK)}</g>'
    s += path("M-43 9.7V65c0 14 86 14 86 0V9.7Z", body, edge, 1.2)
    s += path("M-43 22c0 14 86 14 86 0V49c0 14 -86 14 -86 0Z", band, edge, 1.15)
    s += oval(0, 9.7, 43, 10, cap, edge, 1.2)
    for dx, dy in [(-21, 65), (-13.8, 65.9)]:
        s += dot(dx, dy, 1.9, edge, cap, .75)
    s += txt(0, 49, name, 17.6, WHITE, True)
    return place(x, y, s)


def dbms():
    result = cylinder(706, 377, "SQLite", "sqlBody", "#B2C9D8", "#365C7A", "#2B4D66")
    result += cylinder(813, 377, "DuckDB", "duckBody", "#ABCBC0", EMERALD, "#285C54")
    result += conduit("M715 327C715 342 695 350 695 366", BLUE, "#DFEAF4",
                       (695, 376), 90, (715, 327), 2.6)
    result += conduit("M786 379C777 357 747 367 747 338", GREEN, "#DDEFE8",
                       (747, 328), -90, (786, 379), 2.6)
    result += txt(659, 357, "probe", 16.9, BLUE, True)
    result += txt(834, 346, "fetchmany(k+1)", 16.1, GREEN, True)
    result += txt(834, 366, "4-valued status", 16.4, GREEN)
    result += box(631, 461, 257, 28, 14, IVORY, "#A8BFCA")
    status = " | ".join(span(n, c, weight=700) for n, c in [
        ("ok", GREEN), ("error", RED), ("timeout", GOLD), ("unknown", SILT)])
    result += txt(759.5, 480.5, status, 17.1, "#698395")
    return result


def witnesses():
    result = card(905, 48, 228, 278, 12, "rollback", "#CABED9", 1.1)
    result += place(922, 55, lens(), .81)
    result += txt(959, 76, "7 Hard Witnesses", 20.4, INK, True, "start")
    result += txt(1019, 99, "Cue-free + intent-gated", 16.8, PLUM)
    names = ("EXEC_ERROR / EMPTY", "PUSHDOWN_LEAKAGE", "MULTI_FK_JOIN_DRIFT",
             "DISJOINT_TABLES", "SCALAR / SETOP")
    for j, name in enumerate(names):
        y = 114+36*j
        focus = name == "PUSHDOWN_LEAKAGE"
        result += box(913, y, 212, 31, 5.5, MULBERRY if focus else "#EEE9F3",
                      "#563675" if focus else "#DED3EA", .85)
        result += txt(1019, y+21, name, 16, WHITE if focus else "#51386D", True,
                      spacing=-.07)
    result += line("M917 294H1121", "#D3C8DF")
    result += txt(1019, 315, "Lexical or 1-tok semantic gate", 16, PLUM, italic=True)
    result += conduit("M1019 326V383", GREEN, "#E2F1EA", (1019, 393), 90, (1019, 326))
    result += pill(1019, 356, 182, 28, "|"+it("W")+"| = 0 or unknown", 17, GREEN,
                   IVORY, "#81B2A4")
    result += card(905, 394, 228, 95, 11, "pass", "#7BB4A4", 1.2)
    result += txt(1019, 423, "Pass-Through", 20.6, GREEN, True)
    result += txt(1019, 449, "return verbatim", 17.9, BODY)
    result += txt(1019, 474, "0 extra LLM calls", 17.3, GREEN, True)
    return result


def shield():
    outline = "M29 1Q44 9 56 9V30C55 48 43 60 29 67C15 60 3 48 2 30V9Q14 9 29 1Z"
    return (f'<g fill-opacity=".06">{oval(29, 66, 21, 3.3, INK)}</g>'
            + path(outline, SAND, "#755C37", 1.35)
            + path("M29 6Q42 12.5 51.4 13V30C50 45 41 54.5 29 61.8"
                   "C17 54.5 8 45 6.6 30V13Q16 12.5 29 6Z", MULBERRY, "#4C395B", 1.2)
            + place(16.1, 19.5, turn_back(WHITE, 3.8), 1.23))


def medallion():
    def ribbon(points):
        return path(points, EMERALD, "#16564A", 1.15)

    s = (ribbon("M18 36L8 61L18 57L23 65L32 40Z")
         + ribbon("M36 36L46 61L36 57L31 65L22 40Z"))
    points = []
    for i in range(36):
        a, r = math.pi*i/18, (26.4 if i % 2 else 23.7)
        points.append(f"{27+r*math.cos(a):.2f} {27+r*math.sin(a):.2f}")
    s += path("M"+"L".join(points)+"Z", SAND, "#755C37", 1.15)
    s += dot(27, 27, 21.5, EMERALD, "#16564A", 1.2)
    s += line("M16.5 26.5L24.3 34.3L38.8 18.8", WHITE, 5.2)
    return s


def repair():
    result = card(1177, 48, 255, 165, 13, "lilac", "#C3B2D8", 1.15)
    result += txt(1304.5, 82, "1 Targeted Call", 21, INK, True)
    result += txt(1304.5, 106, "same LLM backbone", 17.5, "#685875", italic=True)
    result += line("M1194 124H1415", "#C9B5D8")
    result += txt(1304.5, 149, "Structured witness "+it("W"), 18.6, PLUM, True)
    result += txt(1304.5, 175, "May abstain verbatim", 17.9)
    result += txt(1304.5, 197, "on genuine intent drift", 17.9)
    result += conduit("M1304.5 213V231", PLUM, "#EDE6F3", (1304.5, 241), 90,
                       (1304.5, 213), 2.55)
    result += card(1177, 242, 255, 146, 13, "rollback", "#B6A2CA", 1.15)
    result += place(1191, 251, shield(), .93)
    result += txt(1335, 276, "Atomic Rollback", 20.6, INK, True)
    result += txt(1335, 299, "Prop. 2 · opt. VBA", 17.2, PLUM)
    result += txt(1304.5, 333, "ExecOK("+it("D")+", "+mathvar("q", sup="rep")+")?",
                  19.5, INK, True)
    result += pill(1245.5, 363, 111, 31, "Yes: commit", 17.1, GREEN, "#D9F0E6", "#85B8A8")
    result += pill(1363.5, 363, 111, 31, "No: rollback", 17.1, BODY, "#E9EEF5", "#A6B7CB")
    # Two explicitly drawn outcomes merge *before* the verified output.
    for x, color in ((1245.5, JADE), (1363.5, SILT)):
        result += line(f"M{x} 388C{x} 411 1304.5 393 1304.5 414", color, 2.4)
        result += port(x, 388, color, 3.1)
    result += line("M1304.5 412V418", GREEN, 2.8)
    result += head(1304.5, 429, 90, GREEN, 1.25)
    return result


def verified():
    return (card(1177, 430, 255, 121, 13, "verified", "#0B705F", 2.1, True)
            + place(1194, 439, medallion(), .81)
            + txt(1329, 472, "Verified SQL "+mathvar("q"), 23.4, "#0E5045", True)
            + line("M1249 485H1411", "#80B3A4", 1)
            + txt(1304.5, 511, "Read-only verified output", 18.3, "#113F3A")
            + txt(1304.5, 534, "atomic & single-turn inert", 17.9, "#1D5149", italic=True))


def routes():
    # The side channels turn only in the white gutters, outside all cards.
    # The two hairline edges of each ribbon converge at its single arrowhead.
    result = path("M249 339C305 339 255 84 289 84C237 84 281 339 249 339Z",
                  "#EFF5F9", "#A5BFD1", .82)
    result += conduit("M199 339H249C293 339 246 84 289 84",
                       BLUE, "#DBE9F3", (299, 84), start=(199, 339))
    result += pill(229, 339, 41, 25, "Yes", 16.5, BLUE, IVORY, "#7098B9")
    result += path("M553 419C632 419 587 84 618 84C569 84 608 419 553 419Z",
                   "#F1F5F9", "#ADBDCB", .82)
    result += conduit("M553 419C620 419 578 84 618 84", BODY,
                       "#DFE7EF", (628, 84), start=(553, 419))
    result += pill(594.5, 252, 56, 26, "no edit", 15.6, BODY, IVORY, "#8A9BAB")
    result += line("M891 76H900", GREEN, 1.95) + head(905, 76, 0, GREEN, .81)
    result += conduit("M1133 146H1167", VIOLET, "#E7DEF0", (1177, 146), start=(1133, 146))
    result += pill(1155, 124, 32, 25, it("W"), 18.4, WHITE, MULBERRY)
    result += conduit("M1133 455H1166", GREEN, "#DCEFE8", (1176, 455),
                       start=(1133, 455), weight=2.8)
    highway = "M430 489C430 520 448 525 473 525H1164"
    result += line(highway, "#E2F4EC", 8.7)
    result += f'<g stroke-dasharray="10 7">{line(highway, JADE, 3.25)}</g>'
    result += port(430, 489, JADE, 3.8) + head(1176, 525, 0, JADE, 1.43)
    result += pill(800, 525, 400, 39, "Stage-1 fast-commit "+mathvar("q", sup="(1)")+
                   ": skips Stage 2–3", 19.6, GREEN, "fast", "#429582", 1.4)
    return result


def document():
    elements = [headers, input_zone, algebra, plan_selector, dbms, witnesses, repair, verified, routes]
    content = "\n".join(f'<g id="{func.__name__}">{func()}</g>' for func in elements)
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}"
  viewBox="0 0 {W} {H}" role="img" aria-label="MemTrace verification architecture"
  stroke-linejoin="round" stroke-linecap="round">
{definitions()}
{box(0, 0, W, H, 0, WHITE)}
{content}
</svg>"""
    ElementTree.fromstring(svg)  # Fail before Chromium can silently repair markup.
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Figure 2 · MemTrace verification architecture</title>
<style>
@page {{ size: {W}px {H}px; margin: 0 }}
html,body {{ width:{W}px; height:{H}px; margin:0; padding:0; background:#fff }}
svg {{ display:block; font-family:'Times New Roman', Times, serif;
       text-rendering:geometricPrecision; font-synthesis:none;
       -webkit-print-color-adjust:exact; print-color-adjust:exact }}
</style></head>
<body>{svg}</body></html>
"""


def require(condition, message):
    if not condition:
        raise ValueError(message)


def audit_svg(page):
    # Bounds include italic overhangs and math runs. Check labels on the same
    # baseline as well as the page edges, at native CSS size.
    data = page.eval_on_selector_all("svg text", """nodes => nodes.map(node => {
        const box = node.getBoundingClientRect();
        return [node.textContent, box.x, box.y, box.right, box.bottom];
    })""")
    for idx, (label, left, top, right, bottom) in enumerate(data):
        require(0 <= left < right <= W and 0 <= top < bottom <= H,
                f"Out-of-bounds text: {label} @ {left}, {top}, {right}, {bottom}")
        for name, x1, y1, x2, y2 in data[:idx]:
            dx = min(right, x2)-max(left, x1)
            dy = min(bottom, y2)-max(top, y1)
            if dx > 0.75 and dy > min(bottom-top, y2-y1) * .32:
                raise ValueError(f"Labels overlap: {label!r}, {name!r} ({dx:.1f} x {dy:.1f})")
    text = "\n".join(item[0] for item in data)
    heading = "Stage 2: Plan-Aware DBMS Witness Engine"
    for expected in [heading, "O(k) xfer", "4-valued status", "0 DB probes · 0 calls",
                     "fetchmany(k+1)", "ok | error | timeout | unknown", "PUSHDOWN_LEAKAGE",
                     "1 Targeted Call", "same LLM backbone", "Yes: commit", "No: rollback",
                     "skips Stage 2–3", "Verified SQL"]:
        require(text.count(expected) == 1, f"Expected exactly one {expected!r}")
    require(not re.search(r"\b(?:V9|V10|Engine)\b|!(?!=)|O\(k\) RAM|%|[\U00010000-\U0010ffff]",
                          text.replace(heading, "")), "Unexpected figure label")
    print(f"SVG: {len(data)} labels, bounds and content OK")


def png_600dpi(png):
    """Write a pHYs chunk without decoding or resampling the screenshot."""
    require(png[:8] == b"\x89PNG\r\n\x1a\n" and png[12:16] == b"IHDR", "Invalid PNG")
    width, height = struct.unpack_from(">II", png, 16)
    require((width, height) == (W*SCALE, H*SCALE), f"Unexpected PNG size {width} x {height}")
    ppm = round(600 / .0254)
    chunk = b"pHYs" + struct.pack(">IIB", ppm, ppm, 1)
    result = bytearray(png[:8])
    i = 8
    while i + 12 <= len(png):
        end = i + 12 + struct.unpack_from(">I", png, i)[0]
        kind = png[i+4:i+8]
        require(end <= len(png), "Truncated PNG")
        if kind != b"pHYs":
            result.extend(png[i:end])
        if kind == b"IHDR":
            result.extend(struct.pack(">I", 9) + chunk + struct.pack(">I", zlib.crc32(chunk)))
        i = end
    require(i == len(png) and kind == b"IEND", "Incomplete screenshot")
    print(f"PNG: {width} x {height}, {ppm} pixels/m")
    return result


def print_pdf(source, target):
    # Printing at 1440 x 560 CSS px avoids Chromium's fractional paper rounding.
    # One form XObject scales all paths and glyphs together, without a raster step.
    with fitz.open(stream=source, filetype="pdf") as src, fitz.open() as out:
        require(len(src) == 1, "Chromium paginated the figure")
        r = src[0].rect
        require(abs(r.width-W*.75) < .01 and abs(r.height-H*.75) < .01,
                f"Unexpected Chromium page box: {r}")
        dst = out.new_page(width=PAPER[0], height=PAPER[1])
        dst.show_pdf_page(dst.rect, src, 0)
        out.set_metadata({"title": "Figure 2 - MemTrace verification architecture",
                          "creator": Path(__file__).name})
        out.save(target, garbage=4, deflate=True)


def audit_pdf(filename):
    with fitz.open(filename) as pdf:
        require(len(pdf) == 1, "Expected one PDF page")
        page = pdf[0]
        extent = page.rect
        require(max(abs(extent.width-PAPER[0]), abs(extent.height-PAPER[1])) < .001,
                f"Incorrect page size: {extent}")
        # MuPDF's text extraction via get_image_info() also synthesizes bitmaps
        # for axial shadings. The display list distinguishes fill-shade from
        # fill-image (including inline BI images) without that conversion.
        ops = [kind for kind, *_ in page.get_bboxlog()]
        require(not page.get_images(full=True) and "fill-image" not in ops,
                "Raster content detected in the PDF")
        require("fill-shade" in ops, "Missing native vector gradients")
        fonts = page.get_fonts(full=True)
        require(fonts, "PDF has no live fonts")
        names = set()
        for xref, _, kind, base, *_ in fonts:
            name = base.split("+")[-1]
            require(re.fullmatch(r"TimesNewRomanPS(?:-Bold|-Italic|-BoldItalic)?MT", name)
                    and kind in ("Type0", "TrueType"), f"Unexpected font: {base}, {kind}")
            embedded = pdf.extract_font(xref)[3]
            require(embedded, f"Font not embedded: {base}")
            names.add(name)
        searchable = re.sub(r"\s+", " ", page.get_text())
        for label in ("Session Context", "SQLGlot AST Fast Path", "Plan-Aware Selector",
                      "7 Hard Witnesses", "1 Targeted Call", "same LLM backbone",
                      "Atomic Rollback", "Verified SQL"):
            require(label in searchable, f"Missing PDF text {label!r}")
        print(f"PDF: {extent.width:.3f} x {extent.height:.3f} pt, 0 images, "
              f"0 Type 3, 0 fallback, all embedded: {', '.join(sorted(names))}")


def browser_path(pw):
    explicit = os.environ.get("FIG2_CHROMIUM")
    if explicit:
        binary = Path(explicit).expanduser()
        require(binary.is_file() and os.access(binary, os.X_OK),
                f"Not an executable file: {binary}")
        return str(binary)
    candidates = (pw.chromium.executable_path, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                  "/Applications/Chromium.app/Contents/MacOS/Chromium",
                  shutil.which("chromium"), shutil.which("google-chrome"))
    return next((p for p in candidates if p and Path(p).is_file()), None)


def build():
    # Keep the Playwright pipe, ephemeral profile and staged files local.
    with tempfile.TemporaryDirectory(prefix=".fig2-", dir=ROOT) as staging:
        folder = Path(staging)
        html_path, png_path, pdf_path = (folder/(STEM+"."+ext) for ext in ("html", "png", "pdf"))
        html_path.write_text(document(), encoding="utf-8")
        saved_tmp = os.environ.get("TMPDIR")
        os.environ["TMPDIR"] = str(folder)
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    executable_path=browser_path(pw), headless=True,
                    args=["--disable-background-networking", "--no-first-run",
                          "--no-default-browser-check", "--disable-component-update"])
                try:
                    page = browser.new_page(viewport={"width": W, "height": H},
                                            device_scale_factor=SCALE, offline=True)
                    page.set_content(html_path.read_text(encoding="utf-8"))
                    page.evaluate("document.fonts.ready")
                    audit_svg(page)
                    png_path.write_bytes(png_600dpi(page.screenshot(type="png", scale="device")))
                    print_pdf(page.pdf(print_background=True, prefer_css_page_size=True), pdf_path)
                finally:
                    browser.close()
        finally:
            if saved_tmp is None:
                os.environ.pop("TMPDIR", None)
            else:
                os.environ["TMPDIR"] = saved_tmp
        audit_pdf(pdf_path)
        for src in (html_path, png_path, pdf_path):
            src.replace(ROOT/src.name)


if __name__ == "__main__":
    build()

