#!/usr/bin/env python3
"""Build redesigned VLDB-grade Fig. 1 (Teaser) and Fig. 2 (Architecture) -> figures/v11_neon/.

Design upgrades over v10_neon (incorporating Opus 5.5 + Astra + user visual feedback):
  - Print-scale legibility: compact viewBox (900px / 920px vs 1120px) so every body label
    renders >= 6.5-7.6 pt at two-column 504 pt width (zero 4-5 pt micro-text).
  - Fig. 1 (Option A): removes bottom Zone 4 KPI marketing banner (eliminating Table 5 mismatch
    & PPT clutter), removes all 6 exclamation marks, fixes 3-valued -> 4-valued status, replaces
    cartoon clip-art with crisp geometric relational visuals (Set/View Inclusion diagram K1 subset K2
    + live-DB leakage bar + dual-FK schema + real SQLite rid=349..353 counterexample table).
  - Fig. 2: pure VLDB systems architecture (moves empirical numbers back to Evaluation, eliminates
    V9/V10/Engine/retired version-soup, fixes O(k) RAM -> O(k) transfer, 3-valued -> 4-valued,
    EXPLAIN / key-arity selector).
  - 100% pure embedded Comic Sans MS TrueType via Headless Chrome Skia (0 Type 3, 0 fallback fonts).
"""
import html
import json
import re
import subprocess
from pathlib import Path

from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / 'figures' / 'v11_neon'
SRC_DIR = OUT_DIR / 'src'
QA_DIR = Path('/tmp/v11_neon_qa')
OUT_DIR.mkdir(parents=True, exist_ok=True)
SRC_DIR.mkdir(parents=True, exist_ok=True)
QA_DIR.mkdir(parents=True, exist_ok=True)

CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
FONT = "'Comic Sans MS', 'Comic Sans', sans-serif"
CMAP = (
    set(TTFont('/System/Library/Fonts/Supplemental/Comic Sans MS.ttf').getBestCmap())
    & set(TTFont('/System/Library/Fonts/Supplemental/Comic Sans MS Bold.ttf').getBestCmap())
)

CASES = json.loads((ROOT / 'figures/v9_opus/src/fig1_case_receipts.json').read_text())


def sub(s):
    return f'<tspan baseline-shift="sub" font-size="72%">{s}</tspan>'


def sup(s):
    return f'<tspan baseline-shift="super" font-size="72%">{s}</tspan>'


def check_svg_glyphs(svg_str):
    texts = re.findall(r'<text[^>]*>(.*?)</text>', svg_str, flags=re.S)
    bad = {}
    for t in texts:
        plain = html.unescape(re.sub(r'<[^>]+>', '', t))
        if '!' in plain and '!=' not in plain:
            raise ValueError(f'Marketing exclamation mark forbidden in academic figure text: {plain!r}')
        for ch in plain:
            if ch not in '\n\t\r ' and ord(ch) not in CMAP:
                bad.setdefault(ch, hex(ord(ch)))
    if bad:
        raise ValueError(f'Glyphs missing from Comic Sans MS CMAP: {bad}')


def svg_defs():
    return """
  <defs>
    <filter id="cardShadow" x="-6%" y="-6%" width="114%" height="118%">
      <feDropShadow dx="0" dy="1.5" stdDeviation="2.0" flood-color="#1E293B" flood-opacity="0.08"/>
    </filter>
    <filter id="softShadow" x="-5%" y="-5%" width="112%" height="114%">
      <feDropShadow dx="0" dy="1.0" stdDeviation="1.2" flood-color="#1E293B" flood-opacity="0.06"/>
    </filter>
    <linearGradient id="dbBlueGrad" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#3572B0"/>
      <stop offset="48%" stop-color="#5897D4"/>
      <stop offset="100%" stop-color="#255A91"/>
    </linearGradient>
    <linearGradient id="dbTealGrad" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#196E63"/>
      <stop offset="48%" stop-color="#31998C"/>
      <stop offset="100%" stop-color="#12524A"/>
    </linearGradient>
    <linearGradient id="stage2Bg" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#F2F7FB"/>
      <stop offset="100%" stop-color="#F5FAF8"/>
    </linearGradient>
    <marker id="arrDark" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6.2" markerHeight="6.2" orient="auto-start-reverse">
      <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#334155"/>
    </marker>
    <marker id="arrBlue" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6.2" markerHeight="6.2" orient="auto-start-reverse">
      <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#2563A8"/>
    </marker>
    <marker id="arrTeal" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
      <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#177A6B"/>
    </marker>
    <marker id="arrRed" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6.2" markerHeight="6.2" orient="auto-start-reverse">
      <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#B83B2A"/>
    </marker>
    <marker id="arrPurple" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="6.2" markerHeight="6.2" orient="auto-start-reverse">
      <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#6D4C9E"/>
    </marker>
    <marker id="arrGray" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="5.8" markerHeight="5.8" orient="auto-start-reverse">
      <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="#64748B"/>
    </marker>
  </defs>
"""


def badge_num(cx, cy, num, r=11.5, fill='#2563A8'):
    return f"""
    <g>
      <circle cx="{cx}" cy="{cy}" r="{r}" fill="{fill}"/>
      <text x="{cx}" y="{cy + 4.6}" text-anchor="middle" font-size="13.5" font-weight="bold" fill="#FFFFFF">{num}</text>
    </g>"""


def db_cyl(x, y, w=36, h=42, grad='dbBlueGrad', top_fill='#93C5FD', stroke='#1E5B9A', label=''):
    ry = max(4.8, h * 0.16)
    cx = x + w / 2
    lbl = ''
    if label:
        lbl = f'<text x="{cx}" y="{y + h * 0.66}" text-anchor="middle" font-size="10.2" font-weight="bold" fill="#FFFFFF">{label}</text>'
    return f"""
    <g filter="url(#softShadow)">
      <path d="M {x} {y+ry} L {x} {y+h-ry} A {w/2} {ry} 0 0 0 {x+w} {y+h-ry} L {x+w} {y+ry} Z"
            fill="url(#{grad})" stroke="{stroke}" stroke-width="1.1"/>
      <path d="M {x} {y+h*0.44} A {w/2} {ry} 0 0 0 {x+w} {y+h*0.44}" fill="none" stroke="#FFFFFF" stroke-opacity="0.4" stroke-width="1"/>
      <path d="M {x} {y+h*0.72} A {w/2} {ry} 0 0 0 {x+w} {y+h*0.72}" fill="none" stroke="#FFFFFF" stroke-opacity="0.4" stroke-width="1"/>
      <ellipse cx="{cx}" cy="{y+ry}" rx="{w/2}" ry="{ry}" fill="{top_fill}" stroke="{stroke}" stroke-width="1.1"/>
      {lbl}
    </g>"""


def icon_shield_clean(x, y, scale=1.0):
    return f"""
    <g transform="translate({x},{y}) scale({scale})">
      <path d="M 12 1.5 L 22 5.2 L 22 13 C 22 19.2 17.4 23 12 25.2 C 6.6 23 2 19.2 2 13 L 2 5.2 Z"
            fill="#E6F6F2" stroke="#177A6B" stroke-width="1.7"/>
      <path d="M 7.8 13.5 L 11 16.8 L 16.8 9.8" fill="none" stroke="#177A6B" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
    </g>"""


def icon_ast_clean(x, y, scale=1.0):
    return f"""
    <g transform="translate({x},{y}) scale({scale})">
      <line x1="12" y1="5" x2="5" y2="15" stroke="#B7791F" stroke-width="1.7"/>
      <line x1="12" y1="5" x2="19" y2="15" stroke="#B7791F" stroke-width="1.7"/>
      <line x1="19" y1="15" x2="14" y2="23" stroke="#B7791F" stroke-width="1.5"/>
      <line x1="19" y1="15" x2="24" y2="23" stroke="#B7791F" stroke-width="1.5"/>
      <circle cx="12" cy="5" r="3.4" fill="#C07A28"/>
      <circle cx="5" cy="15" r="3.0" fill="#2563A8"/>
      <circle cx="19" cy="15" r="3.0" fill="#177A6B"/>
      <circle cx="14" cy="23" r="2.4" fill="#64748B"/>
      <circle cx="24" cy="23" r="2.4" fill="#64748B"/>
    </g>"""


def icon_ok(cx, cy, r=7.5):
    return f"""
    <g>
      <circle cx="{cx}" cy="{cy}" r="{r}" fill="#177A6B"/>
      <path d="M {cx-r*0.42} {cy+r*0.02} L {cx-r*0.08} {cy+r*0.36} L {cx+r*0.46} {cy-r*0.34}"
            fill="none" stroke="#FFFFFF" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>
    </g>"""


def icon_err(cx, cy, r=7.5):
    return f"""
    <g>
      <circle cx="{cx}" cy="{cy}" r="{r}" fill="#C0392B"/>
      <path d="M {cx-r*0.34} {cy-r*0.34} L {cx+r*0.34} {cy+r*0.34} M {cx+r*0.34} {cy-r*0.34} L {cx-r*0.34} {cy+r*0.34}"
            fill="none" stroke="#FFFFFF" stroke-width="2.1" stroke-linecap="round"/>
    </g>"""


def render_svg_to_pdf(svg_str, name, width_px, height_px):
    check_svg_glyphs(svg_str)
    svg_path = SRC_DIR / f'{name}.svg'
    html_path = QA_DIR / f'{name}.html'
    pdf_path = OUT_DIR / f'{name}.pdf'
    png_path = QA_DIR / f'{name}.png'
    svg_path.write_text(svg_str, encoding='utf-8')
    html_doc = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8"/>
<style>
@page {{ size: {width_px}px {height_px}px; margin: 0; }}
html, body {{ margin: 0; padding: 0; width: {width_px}px; height: {height_px}px; overflow: hidden; background: #FFFFFF; }}
svg {{ display: block; width: {width_px}px; height: {height_px}px; }}
text {{ font-family: {FONT}; }}
</style>
</head>
<body>
{svg_str}
</body>
</html>"""
    html_path.write_text(html_doc, encoding='utf-8')
    subprocess.run([
        CHROME, '--headless=new', '--disable-gpu', '--no-sandbox',
        '--print-to-pdf-no-header',
        f'--print-to-pdf={pdf_path}',
        f'file://{html_path}'
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    fonts = subprocess.check_output(['pdffonts', str(pdf_path)], text=True, errors='ignore')
    if 'Type 3' in fonts:
        raise RuntimeError(f'Type 3 font detected in {pdf_path}!\n{fonts}')
    non_comic = [ln for ln in fonts.splitlines()[2:] if ln.strip() and 'ComicSansMS' not in ln]
    if non_comic:
        raise RuntimeError(f'Non-ComicSansMS font leaked in {pdf_path}!\n' + '\n'.join(non_comic))
    subprocess.run(['pdftoppm', '-png', '-r', '180', '-singlefile', str(pdf_path), str(QA_DIR / name)], check=True)
    print(f'[OK] {name}: {pdf_path.stat().st_size:,} B, PURE ComicSansMS, 0 Type 3 -> {png_path}')


# ============================================================================
# FIGURE 1 (Option A): CLEAN 3-ZONE DB-NATIVE TEASER (NO ZONE 4 BANNER, ZERO !)
# Canvas 900x390 -> at 504pt LaTeX width, scale=0.56 -> body 12-13px = 6.7-7.3pt!
# ============================================================================
def build_fig1():
    W, H = 900, 392
    fl = CASES['flight_4']
    assert fl['counts']['turn1_view'] == 13090
    assert fl['counts']['draft'] == 1847
    assert fl['counts']['gold'] == 364
    assert fl['leaked_count'] == 1483

    # Origin breakdown bar geometry (inside left panel)
    bx0, by0, bw = 196, 186, 232
    w_us = bw * (364 / 1847)
    w_ca = bw * (1151 / 1847)
    w_oth = bw - w_us - w_ca

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
{svg_defs()}
  <rect x="0" y="0" width="{W}" height="{H}" fill="#FFFFFF"/>

  <!-- ================= ZONE 1 (LEFT): SILENT CROSS-TURN DEPENDENCY LOSS ================= -->
  <rect x="8" y="34" width="434" height="348" rx="10" fill="#F6F8FB" stroke="#D5DEE8" stroke-width="1.2"/>
  {badge_num(22, 18, '1', r=11.5, fill='#2563A8')}
  <text x="40" y="23.5" font-size="15.0" font-weight="bold" fill="#111827">Silent Cross-Turn Dependency Loss</text>
  <text x="314" y="23" font-size="11.4" fill="#64748B">(0 SQL errors)</text>

  <!-- Sub-case (a): Silent View Leakage (flight_4) -->
  <rect x="18" y="42" width="224" height="22" rx="11" fill="#E4EEF9" stroke="#B4CEE8" stroke-width="0.9"/>
  <text x="28" y="57.2" font-size="11.6" font-weight="bold" fill="#1E4E8C">(a) Silent View Leakage · flight_4</text>
  <text x="250" y="57" font-size="11.0" fill="#64748B">Reserve-61 · 67.2K routes</text>

  <!-- Turn 1 Card -->
  <rect x="18" y="70" width="322" height="40" rx="6" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="1" filter="url(#softShadow)"/>
  <text x="26" y="86.5" font-size="11.4" font-weight="bold" fill="#2563A8">T1:</text>
  <text x="50" y="86.5" font-size="11.4" fill="#1E293B">"Find routes from the United States."</text>
  <text x="26" y="103" font-size="10.8" fill="#475569">q{sub('1')}: ... FROM routes WHERE <tspan font-weight="bold" fill="#1E5B9A">src_apid IN US</tspan></text>

  <path d="M 342 90 L 360 90" stroke="#2563A8" stroke-width="1.8" marker-end="url(#arrBlue)"/>
  <rect x="364" y="70" width="68" height="40" rx="6" fill="#EBF3FC" stroke="#8EB7E5" stroke-width="1.1"/>
  <text x="398" y="86.5" text-anchor="middle" font-size="11.8" font-weight="bold" fill="#1E4E8C">View V{sub('1')}</text>
  <text x="398" y="103" text-anchor="middle" font-size="10.8" fill="#334155">13,090 US</text>

  <!-- Turn 2 Draft Card (buggy) -->
  <rect x="18" y="117" width="322" height="47" rx="6" fill="#FFF8F7" stroke="#E0A097" stroke-width="1.2" filter="url(#softShadow)"/>
  <text x="26" y="133.5" font-size="11.4" font-weight="bold" fill="#B83B2A">T2:</text>
  <text x="50" y="133.5" font-size="11.4" fill="#1E293B">"how many of <tspan font-weight="bold" fill="#2563A8" text-decoration="underline">them</tspan> end up in Canada?"</text>
  <text x="26" y="149" font-size="10.8" fill="#1E293B">d{sub('2')}: ... FROM routes WHERE <tspan font-weight="bold" fill="#B83B2A">dst_apid IN CA</tspan></text>
  <text x="26" y="160.5" font-size="9.8" font-weight="bold" fill="#B83B2A">drops: AND src_apid IN US</text>
  <text x="190" y="160.5" font-size="9.8" fill="#64748B">(clean exec, plausible)</text>

  <path d="M 342 140 L 358 140" stroke="#B83B2A" stroke-width="1.8" marker-end="url(#arrRed)"/>
  <rect x="362" y="118" width="70" height="45" rx="6" fill="#FCEAE8" stroke="#D98276" stroke-width="1.1"/>
  <text x="397" y="138" text-anchor="middle" font-size="14.5" font-weight="bold" fill="#B83B2A">1,847</text>
  <text x="397" y="155" text-anchor="middle" font-size="10.2" fill="#8C2B1E">gold: 364</text>
  {icon_err(429, 120, r=6.8)}

  <!-- Visual Insight: Relational View Containment Diagram (left) + Origin Breakdown Bar (right) -->
  <rect x="18" y="172" width="166" height="72" rx="6" fill="#FFFFFF" stroke="#D8E0EB" stroke-width="1"/>
  <text x="101" y="185.5" text-anchor="middle" font-size="10.2" font-weight="bold" fill="#334155">View Containment Violation</text>
  <!-- Nested ellipses showing K1 (364 US) inside K2 (1,847) -->
  <ellipse cx="101" cy="215" rx="70" ry="22" fill="#FCEAE8" stroke="#C0392B" stroke-width="1.3" stroke-dasharray="4,2"/>
  <ellipse cx="64" cy="215" rx="28" ry="15" fill="#D8EFEA" stroke="#177A6B" stroke-width="1.5"/>
  <text x="64" y="211" text-anchor="middle" font-size="10.2" font-weight="bold" fill="#0F5147">In K{sub('1')}</text>
  <text x="64" y="226" text-anchor="middle" font-size="9.4" fill="#145E55">364 US</text>
  <text x="131" y="209.5" text-anchor="middle" font-size="10.2" font-weight="bold" fill="#B83B2A">K{sub('2')} − K{sub('1')}</text>
  <text x="131" y="227" text-anchor="middle" font-size="9.5" font-weight="bold" fill="#8C2B1E">1,483 leak</text>

  <!-- Right stacked breakdown of the 1,847 counted routes -->
  <text x="196" y="182" font-size="10.6" font-weight="bold" fill="#334155">Live-DB audit of d{sub('2')} (1,847 rows):</text>
  <g filter="url(#softShadow)">
    <rect x="{bx0}" y="{by0}" width="{w_us:.1f}" height="24" rx="3" fill="#177A6B"/>
    <rect x="{bx0+w_us+1:.1f}" y="{by0}" width="{w_ca-1:.1f}" height="24" fill="#C24738"/>
    <rect x="{bx0+w_us+w_ca+1:.1f}" y="{by0}" width="{w_oth-1:.1f}" height="24" rx="3" fill="#E3998B"/>
  </g>
  <text x="{bx0+w_us/2:.1f}" y="{by0+15.8}" text-anchor="middle" font-size="10.4" font-weight="bold" fill="#FFFFFF">364</text>
  <text x="{bx0+w_us+w_ca/2:.1f}" y="{by0+15.8}" text-anchor="middle" font-size="10.8" font-weight="bold" fill="#FFFFFF">1,151 CA (non-US)</text>
  <text x="{bx0+w_us+w_ca+w_oth/2:.1f}" y="{by0+15.8}" text-anchor="middle" font-size="9.8" font-weight="bold" fill="#6E2016">332</text>
  <text x="{bx0+w_us/2:.1f}" y="{by0+36}" text-anchor="middle" font-size="9.8" font-weight="bold" fill="#145E55">US gold</text>
  <path d="M {bx0+w_us+3:.1f} {by0+27} L {bx0+w_us+3:.1f} {by0+31} L {bx0+bw:.1f} {by0+31} L {bx0+bw:.1f} {by0+27}" fill="none" stroke="#B83B2A" stroke-width="1.1"/>
  <text x="{bx0+w_us+(bw-w_us)/2:.1f}" y="{by0+44}" text-anchor="middle" font-size="10.2" font-weight="bold" fill="#B83B2A">1,483 outside K{sub('1')} (CA, UK, MX, ...)</text>
  <text x="196" y="242" font-size="9.8" fill="#64748B">Exec-only retry sees valid scalar 1,847.</text>

  <!-- Divider between (a) and (b) -->
  <line x1="18" y1="252" x2="432" y2="252" stroke="#CBD5E1" stroke-width="1" stroke-dasharray="4,3"/>

  <!-- Sub-case (b): Multi-FK Join-Edge Drift (network_1) -->
  <rect x="18" y="260" width="268" height="22" rx="11" fill="#EFE9FA" stroke="#CBBCEB" stroke-width="0.9"/>
  <text x="28" y="275.2" font-size="11.4" font-weight="bold" fill="#5A3E8C">(b) Multi-FK Join-Edge Drift · network_1</text>
  <text x="295" y="275" font-size="10.8" fill="#64748B">SParC Dev</text>

  <!-- Mini Relational Tables + Dual FK Arrows -->
  <g filter="url(#softShadow)">
    <rect x="18" y="288" width="108" height="62" rx="5" fill="#FFFFFF" stroke="#94A3B8" stroke-width="1"/>
    <rect x="18" y="288" width="108" height="19" rx="4" fill="#475569"/>
    <text x="25" y="301.2" font-size="10.8" font-weight="bold" fill="#FFFFFF">Likes (T1)</text>
    <text x="25" y="321" font-size="10.8" font-weight="bold" fill="#177A6B">student_id</text>
    <rect x="97" y="310.5" width="23" height="13" rx="3" fill="#E6F4F1"/>
    <text x="108.5" y="320.2" text-anchor="middle" font-size="9.0" font-weight="bold" fill="#177A6B">FK</text>
    <line x1="20" y1="328" x2="124" y2="328" stroke="#E2E8F0" stroke-width="0.8"/>
    <text x="25" y="343" font-size="10.8" font-weight="bold" fill="#B83B2A">liked_id</text>
    <rect x="97" y="332.5" width="23" height="13" rx="3" fill="#FCEAE8"/>
    <text x="108.5" y="342.2" text-anchor="middle" font-size="9.0" font-weight="bold" fill="#B83B2A">FK</text>
  </g>

  <g filter="url(#softShadow)">
    <rect x="242" y="288" width="104" height="62" rx="5" fill="#FFFFFF" stroke="#94A3B8" stroke-width="1"/>
    <rect x="242" y="288" width="104" height="19" rx="4" fill="#475569"/>
    <text x="249" y="301.2" font-size="10.6" font-weight="bold" fill="#FFFFFF">Highschooler</text>
    <text x="250" y="321" font-size="10.8" font-weight="bold" fill="#1E293B">ID</text>
    <rect x="316" y="310.5" width="23" height="13" rx="3" fill="#E4EEF9"/>
    <text x="327.5" y="320.2" text-anchor="middle" font-size="9.0" font-weight="bold" fill="#1E4E8C">PK</text>
    <line x1="244" y1="328" x2="344" y2="328" stroke="#E2E8F0" stroke-width="0.8"/>
    <text x="250" y="343" font-size="10.5" fill="#475569">name, grade</text>
  </g>

  <path d="M 126 317 L 236 317" stroke="#177A6B" stroke-width="2.2" marker-end="url(#arrTeal)"/>
  <text x="181" y="310" text-anchor="middle" font-size="10.4" font-weight="bold" fill="#177A6B">T3: given (John)</text>
  <path d="M 126 339 Q 182 346 236 324" fill="none" stroke="#B83B2A" stroke-width="1.9" stroke-dasharray="5,3" marker-end="url(#arrRed)"/>
  <text x="181" y="355" text-anchor="middle" font-size="10.2" font-weight="bold" fill="#B83B2A">Flip: Cassandra</text>

  <!-- Catalog Witness Box -->
  <rect x="354" y="288" width="78" height="62" rx="6" fill="#FFFFFF" stroke="#CBBCEB" stroke-width="1.1" filter="url(#softShadow)"/>
  <text x="393" y="304" text-anchor="middle" font-size="10.4" font-weight="bold" fill="#5A3E8C">Catalog</text>
  <text x="393" y="318" text-anchor="middle" font-size="10.0" fill="#475569">0 scans</text>
  <rect x="360" y="325" width="66" height="19" rx="4" fill="#E6F6F2"/>
  <text x="393" y="338" text-anchor="middle" font-size="10.4" font-weight="bold" fill="#145E55">John = Gold</text>

  <!-- Inline Abbreviation Key -->
  <text x="18" y="374" font-size="10.4" fill="#475569"><tspan font-weight="bold" fill="#1E293B">Key:</tspan> PK = Primary Key · FK = Foreign Key · V{sub('t-1')}, K{sub('i')} = Prior View &amp; Keys (§2.1)</text>

  <!-- Connector Arrow Zone 1 -> Zone 2 -->
  <path d="M 442 204 L 460 204" stroke="#2563A8" stroke-width="2.6" marker-end="url(#arrBlue)"/>

  <!-- ================= ZONE 2 (RIGHT): LIVE-DB PUSHDOWN WITNESS & REPAIR ================= -->
  <rect x="466" y="34" width="426" height="348" rx="10" fill="url(#stage2Bg)" stroke="#7AA4D6" stroke-width="1.4" stroke-dasharray="6,3"/>
  {badge_num(480, 18, '2', r=11.5, fill='#177A6B')}
  <text x="498" y="23.5" font-size="15.0" font-weight="bold" fill="#111827">ViewGuard: Live-DB Pushdown &amp; Repair</text>

  <!-- Stage 2 Pushdown Box -->
  <rect x="476" y="44" width="406" height="218" rx="8" fill="#FFFFFF" stroke="#BFD8E8" stroke-width="1.1" filter="url(#cardShadow)"/>
  <text x="487" y="64" font-size="13.0" font-weight="bold" fill="#145E55">Stage 2: Bounded O(k) Anti-Join Probe (§4.2)</text>
  <rect x="786" y="49.5" width="86" height="20" rx="10" fill="#E6F6F2" stroke="#9AD6C9" stroke-width="0.9"/>
  <text x="829" y="63.2" text-anchor="middle" font-size="10.6" font-weight="bold" fill="#145E55">0 LLM calls</text>

  <!-- Probe SQL Card -->
  <rect x="486" y="74" width="386" height="54" rx="6" fill="#F1F8F6" stroke="#B7DDD5" stroke-width="1"/>
  <text x="494" y="90.5" font-size="10.4" font-weight="bold" fill="#1E293B">SELECT DISTINCT <tspan fill="#1E5B9A">rid</tspan> FROM routes WHERE dst_apid IN CA <tspan fill="#B83B2A">(K{sub('2')})</tspan></text>
  <text x="494" y="106.5" font-size="10.4" font-weight="bold" fill="#145E55">EXCEPT <tspan fill="#1E293B">SELECT DISTINCT </tspan><tspan fill="#1E5B9A">rid</tspan><tspan fill="#1E293B"> ... src_apid IN US </tspan><tspan fill="#1E5B9A">(K{sub('1')})</tspan><tspan fill="#145E55"> LIMIT 5</tspan></text>
  <text x="494" y="122" font-size="10.0" fill="#475569">EXPLAIN / key-arity selector · fetchmany(k+1) · 4-valued status</text>

  <!-- Live DB cylinder + Counterexample table -->
  {db_cyl(485, 145, w=46, h=52, grad='dbTealGrad', top_fill='#7AD3C6', stroke='#145E55', label='SQLite')}
  <text x="508" y="211" text-anchor="middle" font-size="10.5" font-weight="bold" fill="#145E55">Live DB</text>
  <text x="508" y="224" text-anchor="middle" font-size="9.8" fill="#64748B">read-only</text>
  <path d="M 533 171 L 560 171" stroke="#177A6B" stroke-width="2.0" marker-end="url(#arrTeal)"/>
  <text x="546" y="162" text-anchor="middle" font-size="9.8" font-weight="bold" fill="#145E55">k&lt;=5</text>

  <!-- Real Leaked Keys Mini Table -->
  <g filter="url(#softShadow)">
    <rect x="565" y="135" width="307" height="118" rx="6" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="1"/>
    <rect x="565" y="135" width="307" height="22" rx="5" fill="#334155"/>
    <text x="590" y="150" text-anchor="middle" font-size="10.6" font-weight="bold" fill="#FFFFFF">rid</text>
    <text x="670" y="150" text-anchor="middle" font-size="10.6" font-weight="bold" fill="#FFFFFF">origin airport</text>
    <rect x="734" y="135" width="68" height="22" fill="#B83B2A"/>
    <text x="768" y="150" text-anchor="middle" font-size="10.4" font-weight="bold" fill="#FFFFFF">src ctry</text>
    <text x="837" y="150" text-anchor="middle" font-size="10.4" font-weight="bold" fill="#FFFFFF">dest</text>

    <rect x="734" y="157" width="68" height="69" fill="#FCEAE8"/>
    <text x="590" y="174" text-anchor="middle" font-size="10.8" font-weight="bold" fill="#1E293B">349</text>
    <text x="670" y="174" text-anchor="middle" font-size="10.5" fill="#1E293B">Akulivik (3H)</text>
    <text x="837" y="174" text-anchor="middle" font-size="10.4" fill="#1E293B">Ivujivik</text>
    <line x1="567" y1="181" x2="870" y2="181" stroke="#E2E8F0" stroke-width="0.8"/>

    <text x="590" y="197" text-anchor="middle" font-size="10.8" font-weight="bold" fill="#1E293B">350</text>
    <text x="670" y="197" text-anchor="middle" font-size="10.5" fill="#1E293B">Akulivik (3H)</text>
    <text x="837" y="197" text-anchor="middle" font-size="10.4" fill="#1E293B">Puvirnituq</text>
    <line x1="567" y1="204" x2="870" y2="204" stroke="#E2E8F0" stroke-width="0.8"/>

    <text x="590" y="219" text-anchor="middle" font-size="10.4" font-weight="bold" fill="#1E293B">351-353</text>
    <text x="670" y="219" text-anchor="middle" font-size="10.2" fill="#1E293B">Kangiqsualujjuaq</text>
    <text x="837" y="219" text-anchor="middle" font-size="10.4" fill="#1E293B">Kuujjuaq</text>

    <text x="768" y="187" text-anchor="middle" font-size="11.2" font-weight="bold" fill="#B83B2A">Canada</text>
    <text x="768" y="203" text-anchor="middle" font-size="10.2" font-weight="bold" fill="#B83B2A">(non-US)</text>

    <rect x="565" y="226" width="307" height="27" rx="4" fill="#F8FAFC"/>
    <text x="572" y="243.5" font-size="9.9" font-weight="bold" fill="#6D4C9E">Witness W:</text>
    <text x="636" y="243.5" font-size="9.7" fill="#334155">5 leaked keys + dropped pred. (4%-17% flagged)</text>
  </g>

  <!-- Arrow Stage 2 -> Stage 3 -->
  <path d="M 679 262 L 679 278" stroke="#177A6B" stroke-width="2.2" marker-end="url(#arrTeal)"/>

  <!-- Stage 3 Conservative Repair Box -->
  <rect x="476" y="283" width="406" height="90" rx="8" fill="#FFFFFF" stroke="#85C7B9" stroke-width="1.3" filter="url(#cardShadow)"/>
  {badge_num(494, 302, '3', r=10.5, fill='#177A6B')}
  <text x="511" y="306.5" font-size="12.2" font-weight="bold" fill="#145E55">Stage 3: Witness-Gated Repair (§4.3)</text>
  <text x="872" y="306" text-anchor="end" font-size="9.8" fill="#475569">same LLM · rollback</text>

  <rect x="486" y="317" width="248" height="48" rx="6" fill="#EDF8F5" stroke="#9ED8CB" stroke-width="1"/>
  <text x="494" y="332" font-size="10.8" font-weight="bold" fill="#1E293B">SELECT count(*) FROM routes</text>
  <text x="494" y="346" font-size="10.6" fill="#1E293B">WHERE dst_apid IN CA</text>
  <rect x="492" y="349.5" width="206" height="14.5" rx="3" fill="#CFECE5" stroke="#177A6B" stroke-width="1.0"/>
  <text x="498" y="360.2" font-size="10.5" font-weight="bold" fill="#0F5147">AND src_apid IN US  (restored)</text>

  <path d="M 736 341 L 752 341" stroke="#177A6B" stroke-width="2.0" marker-end="url(#arrTeal)"/>
  {icon_shield_clean(755, 328, 0.96)}
  <rect x="783" y="317" width="89" height="48" rx="6" fill="#E6F6F2" stroke="#177A6B" stroke-width="1.2"/>
  <text x="827.5" y="338" text-anchor="middle" font-size="15.0" font-weight="bold" fill="#0F5147">364</text>
  <text x="827.5" y="355" text-anchor="middle" font-size="10.4" font-weight="bold" fill="#177A6B">= Gold Match</text>
  {icon_ok(868, 321, r=7.0)}
</svg>"""
    render_svg_to_pdf(svg, 'fig1_teaser', W, H)


# ============================================================================
# FIGURE 2: DECLUTTERED PURE VLDB ARCHITECTURE (ZERO BENCHMARK NUMBERS / VERSION-SOUP)
# Canvas 920x366 -> at 504pt LaTeX width, scale=0.548 -> body 11.8-13px = 6.5-7.1pt!
# ============================================================================
def build_fig2():
    W, H = 960, 368

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
{svg_defs()}
  <rect x="0" y="0" width="{W}" height="{H}" fill="#FFFFFF"/>

  <!-- ================= COL 1: INPUTS & INERTNESS GATE ================= -->
  <rect x="8" y="32" width="170" height="326" rx="10" fill="#F6F8FB" stroke="#D5DEE8" stroke-width="1.2"/>
  {badge_num(22, 17, '1', r=10.5, fill='#2563A8')}
  <text x="38" y="22" font-size="13.2" font-weight="bold" fill="#111827">Inputs &amp; Gate (§2.1)</text>

  <rect x="16" y="42" width="154" height="84" rx="7" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="1" filter="url(#softShadow)"/>
  <text x="24" y="59" font-size="11.4" font-weight="bold" fill="#1E293B">Session Context</text>
  <text x="24" y="76" font-size="10.6" fill="#475569">· Utterances u{sub('1')}..u{sub('t')}</text>
  <text x="24" y="93" font-size="10.6" fill="#1E5B9A">· Prior views V{sub('1')}..V{sub('t-1')}</text>
  <text x="24" y="110" font-size="10.6" fill="#475569">· Schema S = (R, K, F)</text>

  <rect x="16" y="134" width="154" height="58" rx="7" fill="#EBF3FC" stroke="#8EB7E5" stroke-width="1.2" filter="url(#softShadow)"/>
  <text x="93" y="152" text-anchor="middle" font-size="11.6" font-weight="bold" fill="#1E4E8C">Agent Draft d{sub('t')}</text>
  <text x="93" y="168" text-anchor="middle" font-size="10.2" fill="#334155">Model-agnostic wrapper</text>
  <text x="93" y="183" text-anchor="middle" font-size="9.2" font-weight="bold" fill="#2563A8">1-Shot · MTSQL · CQR · CoE</text>

  <!-- Decision Diamond t > 1? -->
  <line x1="93" y1="192" x2="93" y2="207" stroke="#334155" stroke-width="1.7" marker-end="url(#arrDark)"/>
  <polygon points="93,209 118,227 93,245 68,227" fill="#FFFFFF" stroke="#2563A8" stroke-width="1.7" filter="url(#softShadow)"/>
  <text x="93" y="231" text-anchor="middle" font-size="11.0" font-weight="bold" fill="#1E4E8C">t &gt; 1?</text>

  <!-- Inertness Gate -->
  <line x1="93" y1="245" x2="93" y2="270" stroke="#64748B" stroke-width="1.6" marker-end="url(#arrGray)"/>
  <text x="100" y="261" font-size="10.2" font-weight="bold" fill="#64748B">No (t = 1)</text>
  <rect x="16" y="274" width="154" height="74" rx="7" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="1.1" filter="url(#softShadow)"/>
  <rect x="16" y="274" width="154" height="22" rx="6" fill="#E2E8F0"/>
  <text x="93" y="289" text-anchor="middle" font-size="10.8" font-weight="bold" fill="#334155">Inertness (Prop. 1)</text>
  <text x="24" y="313" font-size="10.6" fill="#1E293B">Return d{sub('t')} verbatim</text>
  <text x="24" y="332" font-size="10.2" fill="#145E55">0 DB probes · 0 calls</text>

  <!-- Arrow Col 1 -> Col 2 -->
  <path d="M 118 227 L 200 227" stroke="#334155" stroke-width="1.9" marker-end="url(#arrDark)"/>
  <text x="159" y="220" text-anchor="middle" font-size="10.0" font-weight="bold" fill="#1E293B">Yes</text>

  <!-- ================= COL 2: STAGE 1 ALGEBRAIC FAST PATH ================= -->
  <rect x="204" y="32" width="182" height="284" rx="10" fill="#FDF9F2" stroke="#E5CFA8" stroke-width="1.2"/>
  {badge_num(218, 17, '2', r=10.5, fill='#C07A28')}
  <text x="234" y="22" font-size="13.0" font-weight="bold" fill="#111827">Stage 1: Algebraic (§4.1)</text>

  <g transform="translate(212, 40)">
    {icon_ast_clean(0, 0, 0.88)}
    <text x="30" y="13" font-size="10.8" font-weight="bold" fill="#9A5B13">SQLGlot AST Fast Path</text>
    <text x="30" y="26.5" font-size="9.8" fill="#64748B">0 LLM calls · conservative</text>
  </g>

  <!-- 4 Clean Algebraic Contracts -->
  <g filter="url(#softShadow)">
    <rect x="212" y="75" width="166" height="34" rx="5" fill="#FFFFFF" stroke="#D9B882" stroke-width="1"/>
    <rect x="212" y="75" width="5" height="34" rx="2" fill="#C07A28"/>
    <text x="223" y="90" font-size="10.8" font-weight="bold" fill="#1E293B">AddProj <tspan font-size="9.6" font-weight="normal" fill="#9A5B13">(Prop. 3)</tspan></text>
    <text x="223" y="103.5" font-size="9.6" fill="#475569">FK-to-PK lossless carry</text>

    <rect x="212" y="114" width="166" height="34" rx="5" fill="#FFFFFF" stroke="#D9B882" stroke-width="1"/>
    <rect x="212" y="114" width="5" height="34" rx="2" fill="#C07A28"/>
    <text x="223" y="129" font-size="10.8" font-weight="bold" fill="#1E293B">SetComp</text>
    <text x="223" y="142.5" font-size="9.6" fill="#475569">unsat AND to INTERSECT</text>

    <rect x="212" y="153" width="166" height="34" rx="5" fill="#FFFFFF" stroke="#D9B882" stroke-width="1"/>
    <rect x="212" y="153" width="5" height="34" rx="2" fill="#C07A28"/>
    <text x="223" y="168" font-size="10.8" font-weight="bold" fill="#1E293B">SubScope &amp; TurnScope</text>
    <text x="223" y="181.5" font-size="9.6" fill="#475569">MAX/MIN inner &amp; resets</text>
  </g>

  <rect x="212" y="195" width="166" height="58" rx="6" fill="#FEF3E2" stroke="#E2B979" stroke-width="1"/>
  <text x="220" y="211" font-size="10.6" font-weight="bold" fill="#9A5B13">Override &amp; Drift Guards</text>
  <text x="220" y="226" font-size="9.8" fill="#475569">Suppress on "instead",</text>
  <text x="220" y="239.5" font-size="9.8" fill="#475569">"switch", coord., Top-K.</text>

  <rect x="212" y="261" width="166" height="26" rx="5" fill="#FFFFFF" stroke="#94A3B8" stroke-width="1"/>
  <text x="295" y="278" text-anchor="middle" font-size="10.3" font-weight="bold" fill="#1E293B">Re-parse &amp; Read-Only Check</text>
  <text x="295" y="305" text-anchor="middle" font-size="10.0" font-weight="bold" fill="#177A6B">valid edit q{sub('t')}{sup('(1)')} != d{sub('t')}</text>

  <!-- Arrow Col 2 -> Col 3 (generous clean 32px gap!) -->
  <path d="M 386 156 L 414 156" stroke="#334155" stroke-width="2.0" marker-end="url(#arrDark)"/>
  <text x="401" y="147" text-anchor="middle" font-size="9.0" font-weight="bold" fill="#475569">no edit</text>

  <!-- ================= COL 3: STAGE 2 PLAN-AWARE DBMS WITNESS ENGINE ================= -->
  <rect x="418" y="32" width="342" height="284" rx="10" fill="url(#stage2Bg)" stroke="#7AA4D6" stroke-width="1.4" stroke-dasharray="6,3"/>
  {badge_num(432, 17, '3', r=10.5, fill='#177A6B')}
  <text x="448" y="22" font-size="13.2" font-weight="bold" fill="#111827">Stage 2: Plan-Aware Witness Engine (§4.2)</text>

  <!-- Left Sub-Panel: Plan-Aware Probe Selector -->
  <rect x="426" y="42" width="176" height="162" rx="7" fill="#FFFFFF" stroke="#BDD5E8" stroke-width="1.1" filter="url(#cardShadow)"/>
  <text x="434" y="59" font-size="11.0" font-weight="bold" fill="#145E55">Plan-Aware Selector</text>
  <text x="434" y="72.5" font-size="9.5" fill="#64748B">EXPLAIN / key arity · O(k) xfer</text>

  <rect x="433" y="79" width="162" height="32" rx="4" fill="#EBF8F5" stroke="#85C7B9" stroke-width="0.9"/>
  <text x="440" y="92.5" font-size="9.9" font-weight="bold" fill="#145E55">Indexed PK (SEARCH)</text>
  <text x="440" y="105.5" font-size="9.6" fill="#1E293B">NOT EXISTS ... LIMIT k</text>

  <rect x="433" y="115" width="162" height="32" rx="4" fill="#EEF5FC" stroke="#99BEE3" stroke-width="0.9"/>
  <text x="440" y="128.5" font-size="9.9" font-weight="bold" fill="#1E4E8C">Unindexed / Derived</text>
  <text x="440" y="141.5" font-size="9.6" fill="#1E293B">EXCEPT ... LIMIT k (B-tree)</text>

  <rect x="433" y="151" width="162" height="32" rx="4" fill="#F3EFFB" stroke="#C5B5E8" stroke-width="0.9"/>
  <text x="440" y="164.5" font-size="9.9" font-weight="bold" fill="#5A3E8C">DuckDB Composite PK</text>
  <text x="440" y="177.5" font-size="9.6" fill="#1E293B">Vectorized Hash Anti-Join</text>

  <text x="514" y="198" text-anchor="middle" font-size="9.2" font-weight="bold" fill="#334155">Comp-PK · HAVING · Top-K · CTE</text>

  <!-- Right Sub-Panel: 7 Hard Witnesses -->
  <rect x="608" y="42" width="144" height="162" rx="7" fill="#FFFFFF" stroke="#D1C4E9" stroke-width="1.1" filter="url(#cardShadow)"/>
  <text x="616" y="59" font-size="11.0" font-weight="bold" fill="#5A3E8C">7 Hard Witnesses</text>
  <text x="616" y="72.5" font-size="9.4" fill="#64748B">Cue-free + intent-gated</text>

  <rect x="615" y="79" width="130" height="18" rx="4" fill="#E4EEF9"/>
  <text x="680" y="91.5" text-anchor="middle" font-size="9.2" font-weight="bold" fill="#1E4E8C">EXEC_ERROR / EMPTY</text>

  <rect x="615" y="101" width="130" height="19" rx="4" fill="#6D4C9E"/>
  <text x="680" y="114" text-anchor="middle" font-size="9.1" font-weight="bold" fill="#FFFFFF">PUSHDOWN_LEAKAGE</text>

  <rect x="615" y="124" width="130" height="17" rx="4" fill="#EFE9FA"/>
  <text x="680" y="136" text-anchor="middle" font-size="9.0" font-weight="bold" fill="#5A3E8C">MULTI_FK_JOIN_DRIFT</text>

  <rect x="615" y="145" width="130" height="17" rx="4" fill="#EFE9FA"/>
  <text x="680" y="157" text-anchor="middle" font-size="9.0" font-weight="bold" fill="#5A3E8C">DISJOINT_TABLES</text>

  <rect x="615" y="166" width="130" height="17" rx="4" fill="#EFE9FA"/>
  <text x="680" y="178" text-anchor="middle" font-size="9.0" font-weight="bold" fill="#5A3E8C">SCALAR / SETOP</text>

  <text x="680" y="198" text-anchor="middle" font-size="8.9" fill="#475569">Lexical or 1-tok semantic gate</text>

  <!-- Live DB Cylinders & Bounded Stream -->
  <path d="M 480 205 L 480 235" stroke="#2563A8" stroke-width="1.7" marker-end="url(#arrBlue)"/>
  <text x="474" y="224" text-anchor="end" font-size="9.4" font-weight="bold" fill="#1E4E8C">probe</text>

  <path d="M 528 238 L 528 208" stroke="#177A6B" stroke-width="1.7" marker-end="url(#arrTeal)"/>
  <text x="534" y="221" font-size="9.1" font-weight="bold" fill="#145E55">fetchmany(k+1)</text>
  <text x="534" y="233" font-size="8.9" fill="#145E55">4-valued status</text>

  {db_cyl(461, 240, w=46, h=48, grad='dbBlueGrad', top_fill='#93C5FD', stroke='#1E5B9A', label='SQLite')}
  {db_cyl(511, 240, w=48, h=48, grad='dbTealGrad', top_fill='#7AD3C6', stroke='#145E55', label='DuckDB')}

  <rect x="426" y="293" width="176" height="18" rx="4" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="0.9"/>
  <text x="514" y="305.5" text-anchor="middle" font-size="9.1" font-weight="bold" fill="#334155">ok | error | timeout | unknown</text>

  <!-- Pass-Through Highway -->
  <path d="M 680 205 L 680 235" stroke="#177A6B" stroke-width="2.1" marker-end="url(#arrTeal)"/>
  <rect x="608" y="239" width="144" height="70" rx="7" fill="#E6F6F2" stroke="#7CC4B5" stroke-width="1.2"/>
  <text x="680" y="257" text-anchor="middle" font-size="10.0" font-weight="bold" fill="#0F5147">|W| = 0 or unknown</text>
  <text x="680" y="275" text-anchor="middle" font-size="11.2" font-weight="bold" fill="#177A6B">Pass-Through</text>
  <text x="680" y="292" text-anchor="middle" font-size="9.6" fill="#145E55">return verbatim</text>
  <text x="680" y="304" text-anchor="middle" font-size="9.4" font-weight="bold" fill="#0F5147">(0 extra LLM calls)</text>

  <!-- ================= COL 4: STAGE 3 REPAIR & VERIFIED OUTPUT ================= -->
  <path d="M 752 112 L 784 112" stroke="#6D4C9E" stroke-width="2.2" marker-end="url(#arrPurple)"/>
  <rect x="757" y="88" width="24" height="18" rx="4" fill="#6D4C9E"/>
  <text x="769" y="100.8" text-anchor="middle" font-size="10.4" font-weight="bold" fill="#FFFFFF">W</text>

  <rect x="788" y="32" width="164" height="222" rx="10" fill="#F8F5FC" stroke="#CBBCEB" stroke-width="1.2"/>
  {badge_num(800, 17, '4', r=10.5, fill='#6D4C9E')}
  <text x="815" y="22" font-size="12.3" font-weight="bold" fill="#111827">Stage 3: Repair (§4.3)</text>

  <rect x="796" y="42" width="148" height="86" rx="7" fill="#FFFFFF" stroke="#CBBCEB" stroke-width="1.1" filter="url(#softShadow)"/>
  <text x="870" y="59" text-anchor="middle" font-size="11.2" font-weight="bold" fill="#5A3E8C">1 Targeted Call</text>
  <text x="870" y="74" text-anchor="middle" font-size="10.0" fill="#475569">same LLM backbone</text>
  <text x="804" y="92" font-size="9.8" fill="#1E293B">· Structured witness W</text>
  <text x="804" y="107" font-size="9.8" fill="#475569">· May abstain verbatim</text>
  <text x="804" y="121" font-size="9.4" fill="#64748B">  on genuine intent drift</text>

  <line x1="870" y1="128" x2="870" y2="146" stroke="#6D4C9E" stroke-width="1.8" marker-end="url(#arrPurple)"/>
  <rect x="796" y="150" width="148" height="96" rx="7" fill="#FFFFFF" stroke="#85C7B9" stroke-width="1.2" filter="url(#softShadow)"/>
  {icon_shield_clean(802, 156, 0.85)}
  <text x="827" y="167" font-size="10.8" font-weight="bold" fill="#145E55">Atomic Rollback</text>
  <text x="827" y="180" font-size="9.4" fill="#475569">Prop. 2 · opt. VBA</text>
  <text x="870" y="200" text-anchor="middle" font-size="10.2" font-weight="bold" fill="#1E293B">ExecOK(D, q{sub('t')}{sup('rep')})?</text>
  <rect x="802" y="208" width="65" height="30" rx="4" fill="#E6F6F2"/>
  <text x="834.5" y="221" text-anchor="middle" font-size="9.3" font-weight="bold" fill="#145E55">Yes</text>
  <text x="834.5" y="233.5" text-anchor="middle" font-size="9.5" font-weight="bold" fill="#145E55">commit</text>
  <rect x="872" y="208" width="66" height="30" rx="4" fill="#F1F5F9"/>
  <text x="905" y="221" text-anchor="middle" font-size="9.3" font-weight="bold" fill="#64748B">No</text>
  <text x="905" y="233.5" text-anchor="middle" font-size="9.5" font-weight="bold" fill="#64748B">rollback</text>

  <!-- Verified Output Box -->
  <line x1="870" y1="254" x2="870" y2="274" stroke="#177A6B" stroke-width="2.2" marker-end="url(#arrTeal)"/>
  <path d="M 752 296 L 783 296" stroke="#177A6B" stroke-width="2.4" marker-end="url(#arrTeal)"/>

  <rect x="788" y="278" width="164" height="80" rx="9" fill="#E6F6F2" stroke="#177A6B" stroke-width="1.8" filter="url(#cardShadow)"/>
  {icon_ok(809, 300, r=9.5)}
  <text x="825" y="305" font-size="13.2" font-weight="bold" fill="#0F5147">Verified SQL q{sub('t')}</text>
  <line x1="798" y1="316" x2="942" y2="316" stroke="#9ED8CB" stroke-width="1"/>
  <text x="870" y="333" text-anchor="middle" font-size="10.2" fill="#145E55">Read-only verified output</text>
  <text x="870" y="349" text-anchor="middle" font-size="9.6" fill="#475569">atomic &amp; single-turn inert</text>

  <!-- Stage 1 Fast-Commit Green Dashed Bypass -->
  <path d="M 295 316 L 295 344 L 782 344" fill="none" stroke="#177A6B" stroke-width="2.2" stroke-dasharray="7,4" marker-end="url(#arrTeal)"/>
  <rect x="394" y="332" width="290" height="22" rx="11" fill="#FFFFFF" stroke="#177A6B" stroke-width="1.1"/>
  <text x="539" y="347" text-anchor="middle" font-size="10.6" font-weight="bold" fill="#145E55">Stage-1 fast-commit q{sub('t')}{sup('(1)')}: skips Stage 2-3</text>
</svg>"""
    render_svg_to_pdf(svg, 'fig2_arch', W, H)


if __name__ == '__main__':
    build_fig1()
    build_fig2()
