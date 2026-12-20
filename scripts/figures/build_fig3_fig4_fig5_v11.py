#!/usr/bin/env python3
"""Upgraded VLDB-Oral Quantitative Figures (Figs. 3, 4, 5) -> figures/v11_neon/.

Incorporates all visual & statistical precision fixes from Opus 5.5 Max + Codex 6.3-Astra Max:
  - Fig. 3a: crisp semi-opaque white label halos so crossing ribbons never obscure witness counts.
  - Fig. 3b: removes pooled cross-pipeline significance stars (* only on independent single-pipe
    McNemar p < 0.05) and removes stray asterisk on Qwen3.5; explicitly notes per-pipe Table 5 p.
  - Fig. 3c: explicitly defines bar-interior call counts ("bars show Stage-3 repair calls").
  - Fig. 4a/b: removes version-soup ("V10" -> "ViewGuard", removes stray asterisk on Qwen3.5),
    clarifies right marginal as "Wit-Only Fixes".
  - Fig. 5a/b/c: removes "row_limit fail!" -> "row_limit exceeded", uses exact unrounded 0.075 ms
    (8,742x), labels 0.008 ms as "(early leak, O(k) xfer)", distinguishes 5,000 ms synth cap vs
    3 s operational timeout, shows both 10.5x vs Mat and 2.0x vs EXCEPT on DuckDB Q3 RSS, replaces
    V9/V10/Engine version-soup with clean DB terms (Client Mat. / Fixed EXCEPT / Adaptive Plan),
    and displays common-population paraphrase retention (11/23 vs 6/23) alongside 27/32.
  - 100% pure embedded Comic Sans MS TrueType (0 Type 3, 0 fallback fonts).
"""
import json
import math
import subprocess
from pathlib import Path

import matplotlib as mpl
import matplotlib.font_manager as fm
import matplotlib.patches as mpatches
from matplotlib.path import Path as MplPath
import matplotlib.pyplot as plt
import numpy as np
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parents[2]
D10 = ROOT / 'results/diagnostics/guard_v10_20261128'
D11 = ROOT / 'results/diagnostics/guard_v11_audit_20261128'
OUT_DIR = ROOT / 'figures/v11_neon'
QA_DIR = Path('/tmp/v11_neon_qa')
OUT_DIR.mkdir(parents=True, exist_ok=True)
QA_DIR.mkdir(parents=True, exist_ok=True)

COMIC_REG = '/System/Library/Fonts/Supplemental/Comic Sans MS.ttf'
COMIC_BOLD = '/System/Library/Fonts/Supplemental/Comic Sans MS Bold.ttf'
fm.fontManager.addfont(COMIC_REG)
fm.fontManager.addfont(COMIC_BOLD)
COMIC_CMAP = set(TTFont(COMIC_REG).getBestCmap().keys())

mpl.rcParams.update({
    'font.family': 'Comic Sans MS',
    'font.sans-serif': ['Comic Sans MS'],
    'pdf.fonttype': 42,
    'ps.fonttype': 42,
    'axes.unicode_minus': True,
    'axes.edgecolor': '#CBD5E1',
    'axes.linewidth': 0.8,
    'xtick.color': '#475569',
    'ytick.color': '#475569',
    'text.color': '#1E293B',
    'savefig.facecolor': '#FFFFFF',
    'figure.facecolor': '#FFFFFF',
})

INK = '#1E293B'
DARK = '#111827'
MUTE = '#64748B'
RULE = '#CBD5E1'
LIGHT_BG = '#F8FAFC'
WARM_BG = '#FAF7F2'
TEAL = '#177A6B'
TEAL_D = '#0F554B'
TEAL_L = '#D8EFEA'
BLUE = '#2F6BB2'
BLUE_D = '#1E4E8C'
BLUE_L = '#E6EEF8'
TERRA = '#B84A39'
TERRA_D = '#8E2F21'
TERRA_L = '#F9E4DF'
AMBER = '#C07A28'
AMBER_D = '#8F5614'
AMBER_L = '#FCEFD8'
PURPLE = '#6D4C9E'
PURPLE_L = '#EFE9FA'
SLATE = '#475569'
SAND = '#D6B892'


def load(p: Path):
    return json.loads(p.read_text(encoding='utf-8'))


def assert_comic_text(fig):
    bad = set()
    for t in fig.findobj(mpl.text.Text):
        s = t.get_text()
        if not s:
            continue
        if '!' in s and '!=' not in s:
            raise ValueError(f'Forbidden exclamation mark in figure text: {s!r}')
        for ch in s:
            if ord(ch) < 32 or ch in ('\n', '\t'):
                continue
            if ord(ch) not in COMIC_CMAP:
                bad.add((ch, hex(ord(ch)), s[:40]))
    if bad:
        raise ValueError(f'Characters missing from Comic Sans MS CMAP: {bad}')


def save_and_verify(fig, name: str):
    assert_comic_text(fig)
    pdf_path = OUT_DIR / f'{name}.pdf'
    png_path = QA_DIR / f'{name}.png'
    fig.savefig(pdf_path, format='pdf', bbox_inches='tight', pad_inches=0.06)
    plt.close(fig)
    fonts = subprocess.check_output(['pdffonts', str(pdf_path)], text=True, errors='ignore')
    if 'Type 3' in fonts:
        raise RuntimeError(f'Type 3 font in {pdf_path}:\n{fonts}')
    non_comic = [ln for ln in fonts.splitlines()[2:] if ln.strip() and 'ComicSansMS' not in ln]
    if non_comic:
        raise RuntimeError(f'Non-ComicSansMS font leaked in {pdf_path}:\n' + '\n'.join(non_comic))
    subprocess.run(['pdftoppm', '-png', '-r', '180', '-singlefile', str(pdf_path), str(QA_DIR / name)], check=True)
    print(f'[OK] {name}: {pdf_path.stat().st_size:,} B, PURE ComicSansMS, 0 Type 3 -> {png_path}')


def panel_header(fig, x0, y0, width, tag: str, title: str, subtitle: str = ''):
    line = mpl.lines.Line2D([x0, x0 + width], [y0 - 0.017, y0 - 0.017],
                            transform=fig.transFigure, color='#94A3B8', lw=0.85)
    fig.add_artist(line)
    fig.text(x0, y0, f' {tag} ', fontsize=9.2, fontweight='bold', color='#FFFFFF',
             ha='left', va='center',
             bbox=dict(boxstyle='square,pad=0.14', facecolor=DARK, edgecolor='none'))
    fig.text(x0 + 0.024, y0, title, fontsize=10.3, fontweight='bold', color=DARK,
             ha='left', va='center')
    if subtitle:
        fig.text(x0 + width, y0, subtitle, fontsize=7.9, color=MUTE,
                 ha='right', va='center')


def draw_bezier_ribbon(ax, x0, y0_bot, y0_top, x1, y1_bot, y1_top, color, alpha=0.36, lw=0.35, edgecolor=None):
    xm = 0.5 * (x0 + x1)
    verts = [
        (x0, y0_top),
        (xm, y0_top), (xm, y1_top), (x1, y1_top),
        (x1, y1_bot),
        (xm, y1_bot), (xm, y0_bot), (x0, y0_bot),
        (x0, y0_top),
    ]
    codes = [
        MplPath.MOVETO,
        MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4,
        MplPath.LINETO,
        MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4,
        MplPath.CLOSEPOLY,
    ]
    patch = mpatches.PathPatch(
        MplPath(verts, codes),
        facecolor=color,
        edgecolor=edgecolor if edgecolor else color,
        alpha=alpha,
        lw=lw,
    )
    ax.add_patch(patch)


# ============================================================================
# FIGURE 3: SANKEY ALLUVIAL FLOW + 5-ARM CAUSAL + PV-SQL HEAD-TO-HEAD
# ============================================================================
def build_fig3():
    C = load(D11 / 'SCORE_V11_CAUSAL_AND_PVSQL.json')
    M = load(D11 / 'SCORE_V11_C6_NEW_MODELS.json')
    Q38_C6 = load(D10 / 'SCORE_C6_Q38_V10.json')['pipelines']

    fig = plt.figure(figsize=(11.5, 6.0))

    # PANEL a: Real Blind Reserve-61 Alluvial Flow
    panel_header(fig, 0.015, 0.975, 0.970, 'a',
                 'Live-DB Verification & Witness Routing Flow (Blind Reserve-61 · Qwen3.8 · N = 2,892)',
                 '92.2% zero-call pass-through · 7.8% active lens expanded')
    ax_s = fig.add_axes([0.015, 0.568, 0.970, 0.382])
    ax_s.set_xlim(0, 100)
    ax_s.set_ylim(-2, 100)
    ax_s.axis('off')

    pipes = [('one_shot', '1-Shot'), ('mtsql_selfcheck', 'MTSQL'),
             ('cqr_rewrite', 'CQR'), ('coe_edit', 'CoE')]
    p_stats = []
    for key, lbl in pipes:
        d = Q38_C6[key]
        trig = round(d['witness_trigger_rate_pct'] / 100.0 * d['N'])
        s1_ed = d['stage1_edits']
        pt = d['N'] - s1_ed - trig
        p_stats.append(dict(
            key=key, lbl=lbl, N=d['N'], pt=pt, s1_ed=s1_ed, trig=trig,
            s1_fix=d['paired_stage1_vs_base']['fixes'],
            s3_ed=d['stage3_edits'], rb=d['runtime_rejected'],
            s3_fix=d['paired_stage3_vs_stage1']['fixes'],
            s3_reg=d['paired_stage3_vs_stage1']['regressions'],
        ))
    tot_pt = sum(x['pt'] for x in p_stats)
    tot_s1 = sum(x['s1_ed'] for x in p_stats)
    tot_trig = sum(x['trig'] for x in p_stats)
    tot_s1_fix = sum(x['s1_fix'] for x in p_stats)
    tot_s3_fix = sum(x['s3_fix'] for x in p_stats)
    tot_s3_reg = sum(x['s3_reg'] for x in p_stats)
    tot_s3_ed = sum(x['s3_ed'] for x in p_stats)
    tot_rb = sum(x['rb'] for x in p_stats)
    tot_abstain = tot_trig - tot_s3_ed - tot_rb
    assert tot_pt == 2666 and tot_s1 == 30 and tot_trig == 196
    assert tot_s1_fix == 19 and tot_s3_fix == 36 and tot_s3_reg == 4 and tot_rb == 21 and tot_abstain == 75

    pw_c6 = C['causal_5arm_c6_q38']['per_witness_causal']
    w_counts = [
        ('EMPTY_COLLAPSE', 'Empty Collapse', pw_c6['EMPTY_COLLAPSE']['N'], TERRA),
        ('DISJOINT_BASE_TABLES', 'Disjoint Tables', pw_c6['DISJOINT_BASE_TABLES']['N'], BLUE),
        ('PUSHDOWN_VIEW_LEAKAGE', 'Pushdown Leakage', pw_c6['PUSHDOWN_VIEW_LEAKAGE']['N'], PURPLE),
        ('SETOP_COMPOSITION_WITNESS', 'Set-Op Comp.', pw_c6['SETOP_COMPOSITION_WITNESS']['N'], AMBER),
        ('OTHER', 'Exec Err / Multi-FK', pw_c6['EXEC_ERROR']['N'] + pw_c6['MULTI_FK_JOIN_EDGE_DRIFT']['N'], SLATE),
    ]
    w_sum = sum(x[2] for x in w_counts)

    x_cols = [10.5, 34.0, 61.0, 84.5]
    col_w = 1.65
    col_titles = [
        '1. Agent Pipelines (2,892)',
        '2. Stage 1–2 Routing',
        '3. Active Witness / Path (226)',
        '4. Verified Outcome',
    ]
    for xc, ct in zip(x_cols, col_titles):
        ax_s.text(xc + col_w / 2, 97.5, ct, ha='center', va='top', fontsize=8.4, fontweight='bold', color=DARK)

    lens_bg = mpatches.FancyBboxPatch((29.2, 1.0), 69.5, 66.8,
                                      boxstyle='round,pad=0.3,rounding_size=1.2',
                                      facecolor='#FDF8F5', edgecolor='#E8C9BE', lw=0.85, ls='--', zorder=0)
    ax_s.add_patch(lens_bg)
    ax_s.text(98.0, 66.2, 'Expanded 7.8% Active Lens (226 / 2,892 turns)',
              ha='right', va='top', fontsize=7.1, fontweight='bold', color=TERRA_D)

    pipe_colors = ['#4F7CAC', '#5E8C83', '#8B79A8', '#B8895C']
    p_boxes = {}
    y_cur = 89.0
    p_h = 18.2
    p_gap = 3.2
    for st, pc in zip(p_stats, pipe_colors):
        yb, yt = y_cur - p_h, y_cur
        p_boxes[st['key']] = (yb, yt, pc)
        ax_s.add_patch(mpatches.FancyBboxPatch((x_cols[0], yb), col_w, p_h,
                                               boxstyle='round,pad=0.05,rounding_size=0.35',
                                               facecolor=pc, edgecolor='#FFFFFF', lw=0.7, zorder=4))
        ax_s.text(x_cols[0] - 0.9, (yb + yt) / 2 + 2.3, st['lbl'], ha='right', va='center',
                  fontsize=8.3, fontweight='bold', color=INK)
        ax_s.text(x_cols[0] - 0.9, (yb + yt) / 2 - 3.0, f"N={st['N']} · {st['trig']} flag", ha='right', va='center',
                  fontsize=7.2, color=MUTE)
        y_cur = yb - p_gap

    r_boxes = {
        'pt': (72.5, 89.0, '#6E9C94'),
        's1': (53.8, 61.8, AMBER),
        's2': (4.5, 49.0, TERRA),
    }
    r_labels = {
        'pt': ('Pass-Through (|W|=0)', f'{tot_pt:,} (92.2% · 0 calls)'),
        's1': ('Stage-1 Fast-Commit', f'{tot_s1} (1.0% · 0 calls)'),
        's2': ('Witness Flagged', f'{tot_trig} (6.8% · 1 call)'),
    }
    halo = dict(boxstyle='round,pad=0.14', facecolor='#FFFFFF', edgecolor='none', alpha=0.84)
    for k, (yb, yt, col) in r_boxes.items():
        ax_s.add_patch(mpatches.FancyBboxPatch((x_cols[1], yb), col_w, yt - yb,
                                               boxstyle='round,pad=0.05,rounding_size=0.35',
                                               facecolor=col, edgecolor='#FFFFFF', lw=0.7, zorder=4))
        if k == 'pt':
            ax_s.text(x_cols[1] + col_w + 1.0, (yb + yt) / 2 + 2.4, r_labels[k][0],
                      ha='left', va='center', fontsize=7.6, fontweight='bold', color=TEAL_D, zorder=6)
            ax_s.text(x_cols[1] + col_w + 1.0, (yb + yt) / 2 - 2.6, r_labels[k][1],
                      ha='left', va='center', fontsize=7.1, color='#3B6E66', zorder=6)
        else:
            ax_s.text(x_cols[1] + col_w + 0.9, (yb + yt) / 2 + 2.2, r_labels[k][0],
                      ha='left', va='center', fontsize=7.6, fontweight='bold', color=INK, bbox=halo, zorder=6)
            ax_s.text(x_cols[1] + col_w + 0.9, (yb + yt) / 2 - 2.8, r_labels[k][1],
                      ha='left', va='center', fontsize=7.1, color=MUTE, bbox=halo, zorder=6)

    pt_cur, s1_cur, s2_cur = r_boxes['pt'][1], r_boxes['s1'][1], r_boxes['s2'][1]
    for st in p_stats:
        pb, pt_y, pc = p_boxes[st['key']]
        ph = pt_y - pb
        h_pt_src, h_s1_src = ph * 0.52, ph * 0.11
        h_s2_src = ph - h_pt_src - h_s1_src
        h_pt_dst = (r_boxes['pt'][1] - r_boxes['pt'][0]) * (st['pt'] / tot_pt)
        h_s1_dst = (r_boxes['s1'][1] - r_boxes['s1'][0]) * (st['s1_ed'] / tot_s1)
        h_s2_dst = (r_boxes['s2'][1] - r_boxes['s2'][0]) * (st['trig'] / tot_trig)
        draw_bezier_ribbon(ax_s, x_cols[0] + col_w, pt_y - h_pt_src, pt_y,
                           x_cols[1], pt_cur - h_pt_dst, pt_cur, '#94B0AC', alpha=0.20, lw=0.2)
        draw_bezier_ribbon(ax_s, x_cols[0] + col_w, pt_y - h_pt_src - h_s1_src, pt_y - h_pt_src,
                           x_cols[1], s1_cur - h_s1_dst, s1_cur, AMBER, alpha=0.40, lw=0.3)
        draw_bezier_ribbon(ax_s, x_cols[0] + col_w, pb, pb + h_s2_src,
                           x_cols[1], s2_cur - h_s2_dst, s2_cur, TERRA, alpha=0.32, lw=0.3)
        pt_cur -= h_pt_dst
        s1_cur -= h_s1_dst
        s2_cur -= h_s2_dst

    c3_s1 = (53.5, 62.0, AMBER)
    ax_s.add_patch(mpatches.FancyBboxPatch((x_cols[2], c3_s1[0]), col_w, c3_s1[1] - c3_s1[0],
                                           boxstyle='round,pad=0.05,rounding_size=0.35',
                                           facecolor=AMBER, edgecolor='#FFFFFF', lw=0.7, zorder=4))
    ax_s.text(x_cols[2] + col_w + 0.8, 57.8, 'Local AST Fast-Commit (30)',
              ha='left', va='center', fontsize=7.5, fontweight='bold', color=AMBER_D, bbox=halo, zorder=6)
    draw_bezier_ribbon(ax_s, x_cols[1] + col_w, r_boxes['s1'][0], r_boxes['s1'][1],
                       x_cols[2], c3_s1[0], c3_s1[1], AMBER, alpha=0.42, lw=0.35)

    w_boxes = {}
    w_heights_raw = [max(4.8, 35.5 * (wn / w_sum)) for _, _, wn, _ in w_counts]
    scale_h = 37.5 / sum(w_heights_raw)
    w_heights = [h * scale_h for h in w_heights_raw]
    wy_cur = 49.0
    s2_src_cur = r_boxes['s2'][1]
    for (wk, wlbl, wn, wcol), wh in zip(w_counts, w_heights):
        yb, yt = wy_cur - wh, wy_cur
        w_boxes[wk] = (yb, yt, wcol, wn)
        ax_s.add_patch(mpatches.FancyBboxPatch((x_cols[2], yb), col_w, wh,
                                               boxstyle='round,pad=0.05,rounding_size=0.3',
                                               facecolor=wcol, edgecolor='#FFFFFF', lw=0.7, zorder=4))
        ax_s.text(x_cols[2] + col_w + 0.8, (yb + yt) / 2, f'{wlbl} ({wn})',
                  ha='left', va='center', fontsize=7.3, fontweight='bold',
                  color=wcol if wcol != SLATE else INK, bbox=halo, zorder=6)
        sh = (r_boxes['s2'][1] - r_boxes['s2'][0]) * (wn / w_sum)
        draw_bezier_ribbon(ax_s, x_cols[1] + col_w, s2_src_cur - sh, s2_src_cur,
                           x_cols[2], yb, yt, wcol, alpha=0.34, lw=0.3)
        s2_src_cur -= sh
        wy_cur = yb - 1.9

    ax_s.add_patch(mpatches.FancyBboxPatch((x_cols[3], 72.5), col_w, 16.5,
                                           boxstyle='round,pad=0.05,rounding_size=0.35',
                                           facecolor='#6E9C94', edgecolor='#FFFFFF', lw=0.7, zorder=4))
    draw_bezier_ribbon(ax_s, x_cols[1] + col_w, 72.5, 89.0, x_cols[3], 72.5, 89.0,
                       '#94B0AC', alpha=0.20, lw=0.25)
    ax_s.text(x_cols[3] + col_w + 0.9, 82.8, 'Unchanged Verbatim', ha='left', va='center',
              fontsize=8.0, fontweight='bold', color=TEAL_D)
    ax_s.text(x_cols[3] + col_w + 0.9, 77.2, '2,666 (92.2% · 0 calls)', ha='left', va='center',
              fontsize=7.3, color=MUTE)
    ax_s.text(68.0, 80.8, 'Zero-Call Highway (draft returned byte-identically)',
              ha='center', va='center', fontsize=7.4, fontweight='bold', color='#3B6E66')

    assert 55 + 71 + 75 + 21 + 4 == 226
    outcomes = [
        ('fix', 'Exact Fixes', '+55 (19 S1 + 36 S3)', 55, TEAL),
        ('neu', 'Valid Neutral Edits', '71 (11 S1 + 60 S3)', 71, '#5D8AA8'),
        ('abs', 'Abstain Verbatim', '75 (safe keep)', 75, '#94A3B8'),
        ('rb', 'Atomic Rollback', '21 (Prop. 2 saved)', 21, AMBER),
        ('reg', 'Regressions', '4 (0 S1 + 4 S3)', 4, TERRA),
    ]
    oy_cur = 61.5
    o_avail = 57.0 - 4 * 2.2
    o_boxes = {}
    for ok, olbl, osub, on, ocol in outcomes:
        oh = max(3.6, o_avail * (on / 226.0))
        yb, yt = oy_cur - oh, oy_cur
        o_boxes[ok] = (yb, yt, ocol, on)
        ax_s.add_patch(mpatches.FancyBboxPatch((x_cols[3], yb), col_w, oh,
                                               boxstyle='round,pad=0.05,rounding_size=0.3',
                                               facecolor=ocol, edgecolor='#FFFFFF', lw=0.7, zorder=4))
        ym = (yb + yt) / 2
        if oh >= 6.0:
            ax_s.text(x_cols[3] + col_w + 0.9, ym + 2.0, olbl, ha='left', va='center',
                      fontsize=7.6, fontweight='bold', color=ocol if ocol != '#94A3B8' else SLATE)
            ax_s.text(x_cols[3] + col_w + 0.9, ym - 2.3, osub, ha='left', va='center',
                      fontsize=7.0, color=MUTE)
        else:
            ax_s.text(x_cols[3] + col_w + 0.9, ym, f'{olbl}: {osub}', ha='left', va='center',
                      fontsize=7.1, fontweight='bold', color=ocol)
        oy_cur = yb - 2.2

    fix_b, fix_t, _, _ = o_boxes['fix']
    neu_b, neu_t, _, _ = o_boxes['neu']
    s1_fix_h = (fix_t - fix_b) * (19 / 55.0)
    s1_neu_h = (neu_t - neu_b) * (11 / 71.0)
    s1_split = c3_s1[0] + (c3_s1[1] - c3_s1[0]) * (11 / 30.0)
    draw_bezier_ribbon(ax_s, x_cols[2] + col_w, s1_split, c3_s1[1],
                       x_cols[3], fix_t - s1_fix_h, fix_t, TEAL, alpha=0.44, lw=0.3)
    draw_bezier_ribbon(ax_s, x_cols[2] + col_w, c3_s1[0], s1_split,
                       x_cols[3], neu_t - s1_neu_h, neu_t, '#5D8AA8', alpha=0.26, lw=0.25)

    w_fix_raw = {
        'EMPTY_COLLAPSE': pw_c6['EMPTY_COLLAPSE']['orig_vg_fix'],
        'DISJOINT_BASE_TABLES': pw_c6['DISJOINT_BASE_TABLES']['orig_vg_fix'],
        'PUSHDOWN_VIEW_LEAKAGE': pw_c6['PUSHDOWN_VIEW_LEAKAGE'].get('orig_vg_fix', 2),
        'SETOP_COMPOSITION_WITNESS': pw_c6['SETOP_COMPOSITION_WITNESS'].get('orig_vg_fix', 2),
        'OTHER': pw_c6['EXEC_ERROR']['orig_vg_fix'] + pw_c6['MULTI_FK_JOIN_EDGE_DRIFT'].get('orig_vg_fix', 1),
    }
    w_fix_sum = sum(w_fix_raw.values())
    fix_cur, neu_cur = fix_t - s1_fix_h, neu_t - s1_neu_h
    abs_b, abs_t, _, _ = o_boxes['abs']
    rb_b, rb_t, _, _ = o_boxes['rb']
    reg_b, reg_t, _, _ = o_boxes['reg']
    abs_cur, rb_cur, reg_cur = abs_t, rb_t, reg_t

    for wk, _, wn, wcol in w_counts:
        wb, wt, _, _ = w_boxes[wk]
        wh = wt - wb
        wf = w_fix_raw[wk]
        h_src_fix = wh * min(0.55, (wf / wn) if wn else 0)
        h_dst_fix = (fix_t - fix_b - s1_fix_h) * (wf / w_fix_sum)
        if wf > 0:
            draw_bezier_ribbon(ax_s, x_cols[2] + col_w, wt - h_src_fix, wt,
                               x_cols[3], fix_cur - h_dst_fix, fix_cur, TEAL, alpha=0.42, lw=0.3)
            fix_cur -= h_dst_fix
        rem_top = wt - h_src_fix
        rem_h = rem_top - wb
        w_share = wn / w_sum
        for frac_src, dst_span, cur_name, rcol, ralpha in [
            (60 / 160, (neu_t - neu_b - s1_neu_h) * w_share, 'neu', '#94B0C4', 0.16),
            (75 / 160, (abs_t - abs_b) * w_share, 'abs', '#CBD5E1', 0.18),
            (21 / 160, (rb_t - rb_b) * w_share, 'rb', AMBER, 0.24),
            (4 / 160, (reg_t - reg_b) * w_share, 'reg', TERRA, 0.34),
        ]:
            sh = rem_h * frac_src
            if cur_name == 'neu':
                draw_bezier_ribbon(ax_s, x_cols[2] + col_w, rem_top - sh, rem_top,
                                   x_cols[3], neu_cur - dst_span, neu_cur, rcol, alpha=ralpha, lw=0.2)
                neu_cur -= dst_span
            elif cur_name == 'abs':
                draw_bezier_ribbon(ax_s, x_cols[2] + col_w, rem_top - sh, rem_top,
                                   x_cols[3], abs_cur - dst_span, abs_cur, rcol, alpha=ralpha, lw=0.2)
                abs_cur -= dst_span
            elif cur_name == 'rb':
                draw_bezier_ribbon(ax_s, x_cols[2] + col_w, rem_top - sh, rem_top,
                                   x_cols[3], rb_cur - dst_span, rb_cur, rcol, alpha=ralpha, lw=0.2)
                rb_cur -= dst_span
            else:
                draw_bezier_ribbon(ax_s, x_cols[2] + col_w, rem_top - sh, rem_top,
                                   x_cols[3], reg_cur - dst_span, reg_cur, rcol, alpha=ralpha, lw=0.2)
                reg_cur -= dst_span
            rem_top -= sh

    fig.text(0.50, 0.546,
             'Pooled Blind Reserve-61 Impact:  +55 Exact Fixes : −4 Regressions  (+51 Net · 4/4 Pipelines Positive · 21 Atomic Rollbacks)',
             ha='center', va='center', fontsize=7.7, fontweight='bold', color=TEAL_D,
             bbox=dict(boxstyle='round,pad=0.22', facecolor=TEAL_L, edgecolor='#9FD6C9', lw=0.8))

    # PANEL b: Unconfounded 5-Arm Causal Decomposition (NO pooled significance stars!)
    panel_header(fig, 0.015, 0.510, 0.575, 'b',
                 'Unconfounded Five-Arm Causal Decomposition',
                 'identical prompt & flagged subset')
    ax_b = fig.add_axes([0.135, 0.085, 0.340, 0.355])
    ax_b_tbl = fig.add_axes([0.480, 0.085, 0.112, 0.355])
    ax_b_tbl.axis('off')

    ARMS = ['s1_naive', 'blind', 'exec_rows', 'unified_full', 'witness_only']
    # (label, data_block, is_single_independent_pipeline)
    TRACKS = [
        ('C1–C3 · Qwen3.8\n1-shot (N=1,851)', C['causal_5arm_c1c3_q38']['by_pipeline']['one_shot'], True),
        ('C1–C3 · Qwen3.8\n4-pipe (N=7,404)', C['causal_5arm_c1c3_q38']['pooled_all_pipelines'], False),
        ('Blind C6 · Qwen3.8\n4-pipe (N=2,892)', C['causal_5arm_c6_q38']['pooled_all_pipelines'], False),
        ('Blind C6 · Qwen3.5\n1-shot (N=723)', M['c6_qwen35_27b_prereg']['by_pipeline']['one_shot'], True),
        ('Blind C6 · Coder-32B\n1-shot (N=723)', C['causal_5arm_c6_coder']['by_pipeline']['one_shot'], True),
    ]
    ys = np.arange(len(TRACKS))[::-1]

    for idx, yv in enumerate(ys):
        if idx % 2 == 1:
            ax_b.axhspan(yv - 0.45, yv + 0.45, color=WARM_BG, zorder=0)
            ax_b_tbl.axhspan(yv - 0.45, yv + 0.45, color=WARM_BG, zorder=0)

    ax_b.axvline(0, color=SLATE, lw=0.9, zorder=1)
    for gx in [0.5, 1.0, 1.5]:
        ax_b.axvline(gx, color='#E2E8F0', lw=0.75, ls='--', zorder=1)

    styles = {
        's1_naive': dict(marker='s', ms=5.8, mfc='#FFFFFF', mec=SLATE, mew=1.3, label='S1+Naive', zorder=3),
        'blind': dict(marker='D', ms=5.6, mfc='#FFFFFF', mec='#64748B', mew=1.3, label='Unified Blind', zorder=3),
        'exec_rows': dict(marker='o', ms=6.0, mfc=BLUE, mec='#FFFFFF', mew=0.8, label='Exec+Rows', zorder=4),
        'unified_full': dict(marker='^', ms=6.8, mfc=AMBER_L, mec=AMBER, mew=1.3, label='Unified Full', zorder=4),
        'witness_only': dict(marker='o', ms=8.5, mfc=TEAL, mec='#FFFFFF', mew=1.0, label='Witness-Only', zorder=5),
    }

    for idx, ((lbl, blk, is_single_pipe), yv) in enumerate(zip(TRACKS, ys)):
        n = blk['N']
        cnt = blk['counts']
        gains = {a: (cnt[a] - cnt['s1']) / n * 100.0 for a in ARMS}
        xmin_v, xmax_v = min(gains.values()), max(gains.values())
        ax_b.hlines(yv, xmin_v, xmax_v, color='#CBD5E1', lw=3.0, zorder=2)

        dy = {a: 0.0 for a in ARMS}
        for i1, a1 in enumerate(ARMS):
            for a2 in ARMS[i1 + 1:]:
                if abs(gains[a1] - gains[a2]) < 0.09:
                    if a2 == 'witness_only':
                        dy[a1] = -0.17
                    else:
                        dy[a1], dy[a2] = 0.14, -0.14

        for a in ARMS:
            st = styles[a]
            ax_b.plot(gains[a], yv + dy[a], linestyle='none',
                      marker=st['marker'], markersize=st['ms'],
                      markerfacecolor=st['mfc'], markeredgecolor=st['mec'],
                      markeredgewidth=st['mew'], zorder=st['zorder'])

        ax_b.text(gains['witness_only'], yv + 0.25, f"+{gains['witness_only']:.2f}",
                  ha='center', va='bottom', fontsize=8.0, fontweight='bold', color=TEAL_D)

        if idx == 1:
            xw, xf = gains['witness_only'], gains['unified_full']
            ax_b.annotate('−20 tasks\ndilution', xy=(xf, yv - 0.14), xytext=(xw + 0.14, yv - 0.04),
                          fontsize=7.3, fontweight='bold', color=AMBER_D, va='center',
                          arrowprops=dict(arrowstyle='->', color=AMBER, lw=1.2, connectionstyle='arc3,rad=-0.22'))

        vn = blk['wit_only_vs_s1_naive']
        ve = blk['wit_only_vs_exec_rows']
        for cx, t in [(0.24, vn), (0.77, ve)]:
            # ONLY star independent single-pipeline McNemar p < 0.05 (never correlated 4-pipe pooled!)
            sig = is_single_pipe and (t['exact_McNemar_p'] < 0.05)
            txt = f"+{t['net']}" if t['net'] >= 0 else f"{t['net']}"
            if sig:
                txt += '*'
            ax_b_tbl.text(cx, yv, txt, ha='center', va='center',
                          fontsize=8.4, fontweight='bold' if (sig or not is_single_pipe) else 'normal',
                          color=TEAL_D if sig else (INK if not is_single_pipe else MUTE))

    ax_b.set_xlim(-0.08, 1.88)
    ax_b.set_ylim(-0.55, 4.65)
    ax_b.set_yticks(ys)
    ax_b.set_yticklabels([t[0] for t in TRACKS], fontsize=7.6, color=INK)
    ax_b.set_xticks([0.0, 0.5, 1.0, 1.5])
    ax_b.set_xticklabels(['0', '0.5', '1.0', '1.5'], fontsize=8.0)
    ax_b.set_xlabel('Strict EX gain over Stage 1 (pp)', fontsize=8.4, fontweight='bold', color=INK, labelpad=4)
    ax_b.spines['top'].set_visible(False)
    ax_b.spines['right'].set_visible(False)
    ax_b.tick_params(axis='y', length=0, pad=5)

    handles = [mpl.lines.Line2D([0], [0], linestyle='none', marker=styles[a]['marker'],
                                markersize=styles[a]['ms'] * 0.92,
                                markerfacecolor=styles[a]['mfc'], markeredgecolor=styles[a]['mec'],
                                markeredgewidth=styles[a]['mew'], label=styles[a]['label'])
               for a in ARMS]
    ax_b.legend(handles=handles, loc='lower left', bbox_to_anchor=(-0.36, 1.02),
                ncol=5, frameon=False, fontsize=7.4, handletextpad=0.25, columnspacing=0.75)

    ax_b_tbl.set_xlim(0, 1)
    ax_b_tbl.set_ylim(-0.55, 4.65)
    ax_b_tbl.text(0.50, 4.86, 'Wit-Only net vs.', ha='center', va='bottom', fontsize=7.5, fontweight='bold', color=MUTE)
    ax_b_tbl.text(0.24, 4.53, 'Naive', ha='center', va='bottom', fontsize=7.3, color=MUTE)
    ax_b_tbl.text(0.77, 4.53, 'Rows', ha='center', va='bottom', fontsize=7.3, color=MUTE)
    ax_b_tbl.text(0.98, -0.92, '* single-pipe p<0.05 (Table 5)', ha='right', va='top', fontsize=6.8, color=MUTE)

    # PANEL c: Head-to-Head vs. Pinned PV-SQL
    panel_header(fig, 0.612, 0.510, 0.373, 'c',
                 'vs. Pinned PV-SQL (ACL\'26)',
                 'same Qwen3.8 drafts · bar = calls')
    ax_c = fig.add_axes([0.655, 0.085, 0.325, 0.355])

    pv_c1 = C['pvsql_c1c3_q38']
    pv_c6 = C['pvsql_c6_q38']
    groups = [
        ('C1–C3 Dev\n(N=1,851)', pv_c1),
        ('Blind C6\n(N=723)', pv_c6),
    ]
    x_pos = np.array([0.0, 1.25])
    bw = 0.28

    ax_c.axhline(0, color=INK, lw=1.0, zorder=2)
    for gy in [-1.5, -1.0, -0.5, 0.5, 1.0, 1.5, 2.0]:
        ax_c.axhline(gy, color='#E2E8F0', lw=0.7, ls='--', zorder=0)

    for gi, (glbl, blk) in enumerate(groups):
        n = blk['N']
        cnt = blk['counts']
        tc = blk['tokens_and_calls']
        vals = [
            ((cnt['pv1_rb'] - cnt['base']) / n * 100.0, tc['pv1_calls'], TERRA_L, TERRA, 'PV-SQL B=1'),
            ((cnt['pv3_rb'] - cnt['base']) / n * 100.0, tc['pv3_calls'], TERRA, TERRA_D, 'PV-SQL B≤3'),
            ((cnt['vg'] - cnt['base']) / n * 100.0, tc['vg_calls'], TEAL, TEAL_D, 'ViewGuard'),
        ]
        for bi, (val, calls, fc, ec, lbl) in enumerate(vals):
            bx = x_pos[gi] + (bi - 1) * (bw + 0.04)
            ax_c.bar(bx, val, width=bw, facecolor=fc, edgecolor=ec, lw=1.1, zorder=3,
                     label=lbl if gi == 0 else None)
            if val < 0:
                ax_c.text(bx, val - 0.11, f'{val:.2f}', ha='center', va='top',
                          fontsize=7.6, fontweight='bold', color=TERRA_D)
                ax_c.text(bx, val / 2.0, f'{calls}\ncalls', ha='center', va='center',
                          fontsize=6.5, fontweight='bold', color='#FFFFFF' if bi == 1 else TERRA_D)
            else:
                ax_c.text(bx, val + 0.09, f'+{val:.2f}', ha='center', va='bottom',
                          fontsize=7.9, fontweight='bold', color=TEAL_D)
                ax_c.text(bx, val / 2.0, f'{calls}\ncalls', ha='center', va='center',
                          fontsize=6.6, fontweight='bold', color='#FFFFFF')

        h2h = blk['vg_vs_pv3_rb']
        tok_pct = tc['vg_tok'] / tc['pv3_tok'] * 100.0
        pstr = '5.2e-9' if gi == 0 else '1.1e-4'
        ax_c.text(x_pos[gi], 2.66, f"+{h2h['net']} tasks (p={pstr})\n{tok_pct:.0f}% repair tokens",
                  ha='center', va='center', fontsize=7.2, fontweight='bold', color=TEAL_D,
                  bbox=dict(boxstyle='round,pad=0.24', facecolor=TEAL_L, edgecolor=TEAL, lw=0.85))

    ax_c.set_xlim(-0.55, 1.80)
    ax_c.set_ylim(-2.10, 3.18)
    ax_c.set_xticks(x_pos)
    ax_c.set_xticklabels([g[0] for g in groups], fontsize=8.0, fontweight='bold', color=INK)
    ax_c.set_ylabel('Strict EX vs. Base (pp)', fontsize=8.3, fontweight='bold', color=INK)
    ax_c.tick_params(axis='y', labelsize=7.8)
    ax_c.spines['top'].set_visible(False)
    ax_c.spines['right'].set_visible(False)
    ax_c.legend(loc='lower left', bbox_to_anchor=(-0.03, 1.02), ncol=3, frameon=False,
                fontsize=7.3, handlelength=1.1, handletextpad=0.35, columnspacing=0.8)

    save_and_verify(fig, 'fig3_causal_pareto')


# ============================================================================
# FIGURE 4: BLIND FOREST PLOT + PER-WITNESS HEATMAP + PARETO FRONTIER
# ============================================================================
def build_fig4():
    C = load(D11 / 'SCORE_V11_CAUSAL_AND_PVSQL.json')
    M = load(D11 / 'SCORE_V11_C6_NEW_MODELS.json')
    Q38 = load(D10 / 'SCORE_C6_Q38_V10.json')['pipelines']
    Q38_N = load(D10 / 'SCORE_C6_Q38_NAIVE.json')['pipelines']
    COD = load(D10 / 'SCORE_C6_CODER_V10.json')['pipelines']
    COD_N = load(D10 / 'SCORE_C6_CODER_NAIVE.json')['pipelines']

    fig = plt.figure(figsize=(11.5, 6.2))

    # PANEL a: Blind Reserve-61 Cross-Model Forest Plot
    panel_header(fig, 0.015, 0.972, 0.455, 'a',
                 'Blind Reserve-61 Generalization (61 DBs)',
                 '95% DB-cluster CI · N = 723')

    ax_f = fig.add_axes([0.145, 0.505, 0.215, 0.400])
    ax_ft = fig.add_axes([0.365, 0.505, 0.105, 0.400])
    ax_ft.axis('off')

    PIPES = [('1-shot', 'one_shot'), ('MTSQL', 'mtsql_selfcheck')]

    def get_v10_rows(v_dict, n_dict):
        out = []
        for pl, pk in PIPES:
            b, nb = v_dict[pk], n_dict[pk]
            t = b['paired_viewguard_vs_base']
            out.append((pl, dict(d=t['net'] / b['N'] * 100.0, ci=t['db_cluster_ci95_pct'],
                                 fix=t['fixes'], reg=t['regressions'],
                                 naive=(nb['naive_exact'] - nb['base_exact']) / b['N'] * 100.0)))
        return out

    def get_v11_rows(mkey, narm):
        out = []
        for pl, pk in PIPES:
            b = M[mkey]['by_pipeline'][pk]
            c, t = b['counts'], b['v10_vs_base']
            out.append((pl, dict(d=t['net'] / b['N'] * 100.0, ci=t['db_cluster_ci95_pct'],
                                 fix=t['fixes'], reg=t['regressions'],
                                 naive=(c[narm] - c['base']) / b['N'] * 100.0)))
        return out

    GROUPS = [
        ('Qwen3.8-27B', 'primary', get_v10_rows(Q38, Q38_N)),
        ('Qwen3.5-27B', 'prereg.', get_v11_rows('c6_qwen35_27b_prereg', 'naive')),
        ('Coder-32B', 'post-reg.', get_v10_rows(COD, COD_N)),
        ('DeepSeek-V4', 'non-Qwen', get_v11_rows('c6_deepseek_v4_pro', 's1_naive')),
    ]

    ax_f.axvline(0, color=SLATE, lw=0.95, ls='--', zorder=1)
    for gx in [1, 2, 3, 4]:
        ax_f.axvline(gx, color='#E2E8F0', lw=0.7, ls=':', zorder=0)

    y_coords, y_labels = [], []
    row_idx = 0
    for gi, (mname, role, rlist) in enumerate(GROUPS):
        if gi > 0:
            ysep = 7.5 - 2 * gi
            ax_f.axhline(ysep, color='#E2E8F0', lw=0.85, zorder=1)
            ax_ft.axhline(ysep, color='#E2E8F0', lw=0.85, zorder=1)
        if gi % 2 == 1:
            ax_f.axhspan(7.5 - 2 * (gi + 1), 7.5 - 2 * gi, color=WARM_BG, zorder=0)
            ax_ft.axhspan(7.5 - 2 * (gi + 1), 7.5 - 2 * gi, color=WARM_BG, zorder=0)
        gy_mid = 7.5 - 2 * gi - 1.0
        fig.text(0.017, 0.505 + 0.400 * ((gy_mid + 0.6) / 8.4), mname,
                 fontsize=7.8, fontweight='bold', color=INK, va='center')
        fig.text(0.017, 0.505 + 0.400 * ((gy_mid + 0.6) / 8.4) - 0.018, role,
                 fontsize=6.8, color=MUTE, va='center')

        for ki, (pl, r) in enumerate(rlist):
            yv = 7.0 - row_idx
            y_coords.append(yv)
            y_labels.append(pl)
            spans0 = (r['ci'][0] <= 0.0 <= r['ci'][1])
            col = BLUE if spans0 else TEAL
            dcol = BLUE_D if spans0 else TEAL_D
            ax_f.hlines(yv + 0.12, r['ci'][0], r['ci'][1], color=col, lw=2.3, zorder=3)
            ax_f.plot(r['d'], yv + 0.12, 'o', ms=5.8, mfc=col, mec='#FFFFFF', mew=0.9, zorder=4)
            ax_f.plot(r['naive'], yv - 0.18, 'D', ms=4.3, mfc='#FFFFFF', mec=SLATE, mew=1.1, zorder=4)
            ax_ft.text(0.24, yv, f"+{r['d']:.2f}" if r['d'] >= 0 else f"{r['d']:.2f}",
                       ha='center', va='center', fontsize=7.6, fontweight='bold', color=dcol)
            ax_ft.text(0.76, yv, f"+{r['fix']}:−{r['reg']}",
                       ha='center', va='center', fontsize=7.1, color=MUTE)
            row_idx += 1

    ax_f.set_xlim(-1.05, 4.45)
    ax_f.set_ylim(-0.6, 7.8)
    ax_f.set_yticks(y_coords)
    ax_f.set_yticklabels(y_labels, fontsize=7.3, color=SLATE)
    ax_f.set_xticks([-1, 0, 1, 2, 3, 4])
    ax_f.set_xticklabels(['−1', '0', '+1', '+2', '+3', '+4'], fontsize=7.5)
    ax_f.set_xlabel('Strict EX gain over Base (pp)', fontsize=7.9, fontweight='bold', color=INK, labelpad=3)
    ax_f.spines['top'].set_visible(False)
    ax_f.spines['right'].set_visible(False)
    ax_f.tick_params(axis='y', length=0, pad=4)

    ax_ft.set_xlim(0, 1)
    ax_ft.set_ylim(-0.6, 7.8)
    ax_ft.text(0.24, 7.85, 'Δ pp', ha='center', va='bottom', fontsize=7.4, fontweight='bold', color=MUTE)
    ax_ft.text(0.76, 7.85, 'fix:reg', ha='center', va='bottom', fontsize=7.4, fontweight='bold', color=MUTE)

    lh = [
        mpl.lines.Line2D([0], [0], color=TEAL, lw=2.2, marker='o', ms=5, mfc=TEAL, mec='#FFFFFF', label='ViewGuard (CI>0)'),
        mpl.lines.Line2D([0], [0], color=BLUE, lw=2.2, marker='o', ms=5, mfc=BLUE, mec='#FFFFFF', label='CI spans 0'),
        mpl.lines.Line2D([0], [0], linestyle='none', marker='D', ms=4.3, mfc='#FFFFFF', mec=SLATE, mew=1.1, label='Naive Retry'),
    ]
    ax_f.legend(handles=lh, loc='lower left', bbox_to_anchor=(-0.44, 1.01),
                ncol=3, frameon=False, fontsize=6.9, handletextpad=0.3, columnspacing=0.6)

    # PANEL b: 2D Per-Witness Causal Fix Heatmap + Top & Right Marginals
    panel_header(fig, 0.495, 0.972, 0.490, 'b',
                 'Per-Witness Causal Fix Intensity & Marginals',
                 'exact fixes (see Table 5 for net)')

    WIT_ROWS = [
        ('EMPTY_COLLAPSE', 'Empty Collapse'),
        ('DISJOINT_BASE_TABLES', 'Disjoint Tables'),
        ('PUSHDOWN_VIEW_LEAKAGE', 'Pushdown Leak'),
        ('EXEC_ERROR', 'Exec Error'),
        ('SETOP_COMPOSITION_WITNESS', 'Set-Op Comp.'),
        ('MULTI_FK_JOIN_EDGE_DRIFT', 'Multi-FK Drift'),
    ]
    TRACK_COLS = [
        ('causal_5arm_c1c3_q38', 'C1–C3 Q38 (7,404)', BLUE_L, BLUE_D),
        ('causal_5arm_c6_q38', 'Blind C6 Q38 (2,892)', TEAL_L, TEAL_D),
        ('causal_5arm_c6_coder', 'Blind C6 Coder (1,446)', TERRA_L, TERRA_D),
    ]
    ARM_KEYS = [('blind_fix', 'Bld'), ('exec_rows_fix', 'Row'), ('witness_only_fix', 'Wit')]

    mat = np.zeros((len(WIT_ROWS), 9), dtype=int)
    for ti, (tkey, _, _, _) in enumerate(TRACK_COLS):
        pw = C[tkey]['per_witness_causal']
        for ri, (wkey, _) in enumerate(WIT_ROWS):
            rec = pw.get(wkey)
            if rec is None and wkey == 'PUSHDOWN_VIEW_LEAKAGE':
                rec = pw.get('STRICT_OUT_OF_VIEW_LEAKAGE', {})
            if rec is None:
                rec = {}
            for ai, (akey, _) in enumerate(ARM_KEYS):
                mat[ri, ti * 3 + ai] = int(rec.get(akey, 0))

    hx, hy, hw, hh = 0.595, 0.555, 0.295, 0.255
    ax_hm = fig.add_axes([hx, hy, hw, hh])
    ax_top = fig.add_axes([hx, hy + hh + 0.012, hw, 0.095])
    ax_rgt = fig.add_axes([hx + hw + 0.010, hy, 0.075, hh])
    ax_pil = fig.add_axes([hx, hy - 0.056, hw, 0.044])
    ax_pil.axis('off')

    def cell_color(val, col_idx):
        col_max = 75.0 if col_idx < 3 else (20.0 if col_idx < 6 else 12.0)
        if val == 0:
            return '#FBF8F4'
        frac = math.sqrt(min(1.0, val / col_max))
        if frac < 0.5:
            t = frac * 2.0
            c1, c2 = np.array([245, 225, 200]), np.array([224, 142, 98])
        else:
            t = (frac - 0.5) * 2.0
            c1, c2 = np.array([224, 142, 98]), np.array([168, 56, 40])
        return tuple((c1 * (1 - t) + c2 * t) / 255.0)

    col_x = [0, 1, 2, 3.35, 4.35, 5.35, 6.70, 7.70, 8.70]
    for ri in range(len(WIT_ROWS)):
        y_row = len(WIT_ROWS) - 1 - ri
        for ci in range(9):
            v = mat[ri, ci]
            fc = cell_color(v, ci)
            ec = TEAL if (ci % 3 == 2 and v > 0) else '#E7DDD2'
            lw = 1.05 if (ci % 3 == 2 and v > 0) else 0.55
            ax_hm.add_patch(mpatches.FancyBboxPatch(
                (col_x[ci] + 0.05, y_row + 0.07), 0.88, 0.84,
                boxstyle='round,pad=0.02,rounding_size=0.10',
                facecolor=fc, edgecolor=ec, lw=lw))
            col_max = 75.0 if ci < 3 else (20.0 if ci < 6 else 12.0)
            is_dark = (v / col_max) > 0.35
            ax_hm.text(col_x[ci] + 0.49, y_row + 0.49, str(v) if v > 0 else '·',
                       ha='center', va='center', fontsize=7.4,
                       fontweight='bold' if (ci % 3 == 2 and v > 0) else 'normal',
                       color='#FFFFFF' if is_dark else (INK if v > 0 else '#CBD5E1'))

    ax_hm.set_xlim(-0.1, 9.75)
    ax_hm.set_ylim(-0.05, len(WIT_ROWS) + 0.05)
    ax_hm.set_yticks([len(WIT_ROWS) - 1 - i + 0.49 for i in range(len(WIT_ROWS))])
    ax_hm.set_yticklabels([w[1] for w in WIT_ROWS], fontsize=7.5, fontweight='bold', color=INK)
    ax_hm.set_xticks([cx + 0.49 for cx in col_x])
    ax_hm.set_xticklabels([ARM_KEYS[i % 3][1] for i in range(9)], fontsize=6.9, color=SLATE)
    ax_hm.tick_params(length=0, pad=2)
    for sp in ax_hm.spines.values():
        sp.set_visible(False)

    col_sums = mat.sum(axis=0)
    bar_colors = ['#B6C8DC', '#7FA1C3', BLUE, '#A9D3CA', '#62A89C', TEAL, '#E8B4A8', '#D17C6B', TERRA]
    bar_h = np.sqrt(col_sums)
    for ci in range(9):
        ax_top.bar(col_x[ci] + 0.49, bar_h[ci], width=0.72, facecolor=bar_colors[ci],
                   edgecolor='#FFFFFF', lw=0.6, zorder=3)
        ax_top.text(col_x[ci] + 0.49, bar_h[ci] + 0.35, str(col_sums[ci]),
                    ha='center', va='bottom', fontsize=6.9,
                    fontweight='bold' if ci % 3 == 2 else 'normal',
                    color=INK if ci % 3 == 2 else MUTE)
    ax_top.set_xlim(-0.1, 9.75)
    ax_top.set_ylim(0, max(bar_h) * 1.28)
    ax_top.set_ylabel('Σ Fixes', fontsize=7.2, fontweight='bold', color=MUTE)
    ax_top.set_xticks([])
    ax_top.set_yticks([])
    for sp in ['top', 'right', 'left']:
        ax_top.spines[sp].set_visible(False)
    ax_top.spines['bottom'].set_color('#CBD5E1')

    wit_only_totals = mat[:, 2] + mat[:, 5] + mat[:, 8]
    for ri in range(len(WIT_ROWS)):
        y_row = len(WIT_ROWS) - 1 - ri
        v = wit_only_totals[ri]
        ax_rgt.barh(y_row + 0.49, math.sqrt(v) if v > 0 else 0.15, height=0.62,
                    facecolor=TERRA if ri == 0 else (TEAL if ri in (1, 2) else SAND),
                    edgecolor='none', zorder=3)
        ax_rgt.text((math.sqrt(v) if v > 0 else 0.15) + 0.35, y_row + 0.49, str(v),
                    ha='left', va='center', fontsize=7.3, fontweight='bold', color=INK)
    ax_rgt.set_xlim(0, math.sqrt(max(wit_only_totals)) * 1.45)
    ax_rgt.set_ylim(-0.05, len(WIT_ROWS) + 0.05)
    ax_rgt.set_xticks([])
    ax_rgt.set_yticks([])
    ax_rgt.set_title('Wit Fixes Σ', fontsize=7.0, fontweight='bold', color=MUTE, pad=3, loc='left')
    for sp in ['top', 'right', 'bottom']:
        ax_rgt.spines[sp].set_visible(False)
    ax_rgt.spines['left'].set_color('#CBD5E1')

    ax_pil.set_xlim(-0.1, 9.75)
    ax_pil.set_ylim(0, 1)
    pill_spans = [(0.02, 2.96), (3.37, 6.31), (6.72, 9.66)]
    for (x0p, x1p), (_, plbl, pbg, pfg) in zip(pill_spans, TRACK_COLS):
        ax_pil.add_patch(mpatches.FancyBboxPatch(
            (x0p, 0.14), x1p - x0p, 0.72,
            boxstyle='round,pad=0.04,rounding_size=0.18',
            facecolor=pbg, edgecolor=pfg, lw=0.85))
        ax_pil.text((x0p + x1p) / 2, 0.50, plbl.split(' (')[0], ha='center', va='center',
                    fontsize=7.2, fontweight='bold', color=pfg)

    # PANEL c: Accuracy vs Token Cost Pareto Frontier
    panel_header(fig, 0.015, 0.432, 0.970, 'c',
                 'Accuracy vs. Token Cost Pareto Frontier on Blind Reserve-61 (N = 723)',
                 '1-Shot + ViewGuard matches/beats 2-call MTSQL at 46% token cost')

    facet_specs = [
        ('Qwen3.8-27B (4 Pipelines + PV-SQL)', 0.055, 0.345),
        ('Qwen3.5-27B (Preregistered Blind)', 0.445, 0.250),
        ('Coder-32B (Post-Reg. Blind)', 0.735, 0.245),
    ]

    b0_q38 = Q38['one_shot']['base_tokens']
    q38_pts = []
    for pk, pl, col in [('one_shot', '1-Shot', TEAL), ('mtsql_selfcheck', 'MTSQL', BLUE),
                        ('cqr_rewrite', 'CQR', PURPLE), ('coe_edit', 'CoE', AMBER)]:
        d = Q38[pk]
        q38_pts.append((pl, d['base_tokens'] / b0_q38, d['base_exact'] / 723 * 100,
                        d['total_tokens'] / b0_q38, d['viewguard_exact'] / 723 * 100, col))
    pv6 = C['pvsql_c6_q38']
    pv_pts = [
        ('PV-SQL B=1', (b0_q38 + pv6['tokens_and_calls']['pv1_tok']) / b0_q38, pv6['counts']['pv1_rb'] / 723 * 100),
        ('PV-SQL B≤3', (b0_q38 + pv6['tokens_and_calls']['pv3_tok']) / b0_q38, pv6['counts']['pv3_rb'] / 723 * 100),
    ]

    q35_d = M['c6_qwen35_27b_prereg']['by_pipeline']
    b0_q35 = q35_d['one_shot']['base_tok']
    q35_pts = []
    for pk, pl, col in [('one_shot', '1-Shot', TEAL), ('mtsql_selfcheck', 'MTSQL', BLUE)]:
        d = q35_d[pk]
        q35_pts.append((pl, d['base_tok'] / b0_q35, d['counts']['base'] / 723 * 100,
                        (d['base_tok'] + d['extra_tok']['v10']) / b0_q35, d['counts']['v10'] / 723 * 100, col))

    b0_cod = COD['one_shot']['base_tokens']
    cod_pts = []
    for pk, pl, col in [('one_shot', '1-Shot', TEAL), ('mtsql_selfcheck', 'MTSQL', BLUE)]:
        d = COD[pk]
        cod_pts.append((pl, d['base_tokens'] / b0_cod, d['base_exact'] / 723 * 100,
                        d['total_tokens'] / b0_cod, d['viewguard_exact'] / 723 * 100, col))

    all_facets = [
        (facet_specs[0], q38_pts, pv_pts, (70.5, 81.8)),
        (facet_specs[1], q35_pts, [], (70.5, 76.2)),
        (facet_specs[2], cod_pts, [], (69.8, 76.0)),
    ]

    for fi, ((ftitle, fx, fw), pts, pvs, ylims) in enumerate(all_facets):
        ax = fig.add_axes([fx, 0.068, fw, 0.305])
        ax.set_facecolor('#FFFFFF')
        ax.grid(True, linestyle='--', color='#E2E8F0', lw=0.65, zorder=0)
        ax.set_title(ftitle, fontsize=8.4, fontweight='bold', color=DARK, pad=5, loc='left')

        os_vg_x, os_vg_y = pts[0][3], pts[0][4]
        mtsql_base_x, mtsql_base_y = pts[1][1], pts[1][2]
        ax.axvspan(0.88, 1.32, color=TEAL_L, alpha=0.35, zorder=0)
        ax.plot([os_vg_x, mtsql_base_x], [os_vg_y, os_vg_y], color=TEAL, lw=1.0, ls=':', zorder=2)

        for pl, bx, by, vx, vy, col in pts:
            ax.plot(bx, by, 'o', ms=6.2, mfc='#FFFFFF', mec=col, mew=1.6, zorder=4)
            ax.plot(vx, vy, '*' if pl == '1-Shot' else 'o',
                    ms=11.0 if pl == '1-Shot' else 6.8,
                    mfc=col, mec='#FFFFFF', mew=0.8, zorder=5)
            ax.annotate('', xy=(vx, vy), xytext=(bx, by),
                        arrowprops=dict(arrowstyle='->', color=col, lw=1.5, shrinkA=4, shrinkB=5), zorder=3)
            if pl == '1-Shot':
                ax.text(vx + 0.07, vy + 0.25, f'1-Shot+VG\n{vy:.1f}% ({vx:.2f}×)',
                        fontsize=7.3, fontweight='bold', color=TEAL_D, va='bottom', ha='left')
                ax.text(bx + (0.04 if fi > 0 else 0.0), by - (0.55 if fi == 0 else 0.36), f'Base {by:.1f}%',
                        fontsize=6.8, color=MUTE, ha='center' if fi == 0 else 'left', va='top')
            elif pl == 'MTSQL':
                ax.text(vx - 0.02, vy + (0.35 if fi > 0 else 0.30), f'MTSQL+VG ({vy:.1f}%)',
                        fontsize=7.0, fontweight='bold', color=BLUE_D, ha='right', va='bottom')
                ax.text(bx, by - (0.55 if fi == 0 else 0.42), f'2-call Base ({by:.1f}%, {bx:.2f}×)',
                        fontsize=6.7, color=MUTE, ha='right', va='top')
            elif pl == 'CQR':
                ax.text(vx - 0.05, vy + 0.16, f'CQR+VG ({vy:.1f}%)',
                        fontsize=6.9, fontweight='bold', color=PURPLE, ha='right', va='bottom')
                ax.text(bx + 0.05, by - 0.15, 'CQR Base', fontsize=6.4, color=MUTE, ha='left', va='top')
            elif pl == 'CoE':
                ax.text(vx + 0.05, vy + 0.16, f'CoE+VG ({vy:.1f}%)',
                        fontsize=6.9, fontweight='bold', color=AMBER_D, ha='left', va='bottom')

        if pvs:
            bx0, by0 = pts[0][1], pts[0][2]
            for pi, (plbl, px, py) in enumerate(pvs):
                ax.plot(px, py, 'X', ms=7.2, mfc=TERRA, mec='#FFFFFF', mew=0.7, zorder=5)
                if pi == 1:
                    ax.annotate('', xy=(px, py), xytext=(bx0, by0),
                                arrowprops=dict(arrowstyle='->', color=TERRA, lw=1.25, ls='--', shrinkA=4, shrinkB=5), zorder=3)
                    ax.text(px + 0.05, py - 0.12, f'PV-SQL B≤3\n{py:.1f}% (−1.24 pp)',
                            fontsize=6.9, fontweight='bold', color=TERRA_D, ha='left', va='top')

        bx_pos, by_pos = (1.18, 72.1) if fi == 0 else (1.85, ylims[0] + (ylims[1] - ylims[0]) * 0.10)
        ax.text(bx_pos, by_pos,
                'Beats 2-call MTSQL\nat 46% token cost',
                ha='center', va='bottom', fontsize=6.9, fontweight='bold', color=TEAL_D,
                bbox=dict(boxstyle='round,pad=0.22', facecolor='#FFFFFF', edgecolor=TEAL, lw=0.75, alpha=0.94))

        ax.set_xlim(0.84, 2.74)
        ax.set_ylim(ylims)
        ax.set_xticks([1.0, 1.5, 2.0, 2.5])
        ax.set_xticklabels(['1.0×', '1.5×', '2.0×', '2.5×'], fontsize=7.5)
        ax.tick_params(axis='y', labelsize=7.5)
        ax.set_xlabel('Normalized Token Cost (× 1-Shot Base)', fontsize=7.7, fontweight='bold', color=INK, labelpad=3)
        if fi == 0:
            ax.set_ylabel('Strict EX (%)', fontsize=8.1, fontweight='bold', color=INK)
        ax.spines['top'].set_visible(False)
        ax.spines['right'].set_visible(False)

    save_and_verify(fig, 'fig4_reserve61_generalization')


# ============================================================================
# FIGURE 5: 1K->1M LOG SCALING FAN + COVERAGE STACK + INTERLEAVED/PARAPHRASE
# ============================================================================
def build_fig5():
    SCAL = load(D10 / 'SCALABILITY_BENCH.json')
    FAIR = load(D11 / 'FAIR_SYSTEMS_MULTIENGINE_BENCH.json')
    PARA = load(D11 / 'PARAPHRASE_ROBUSTNESS_300.json')

    fig = plt.figure(figsize=(11.5, 4.75))

    # PANEL a: 1K-1M Scaling & OS RSS (ZERO !, ZERO V9/V10 version-soup!)
    panel_header(fig, 0.015, 0.968, 0.415, 'a',
                 'DB-Native Scaling (1K–1M) & OS RSS',
                 'SQLite + DuckDB')

    ax_sc = fig.add_axes([0.068, 0.305, 0.355, 0.595])
    sizes = [1000, 10000, 100000, 1000000]
    xs = np.arange(len(sizes))

    sq_un_ne = [0.769, 72.049, 5000.0, 5000.0]
    sq_v9 = [SCAL['sqlite']['unindexed'][str(s)]['clean_contained']['v9_python_materialization']['median_ms'] for s in sizes]
    sq_ex = [SCAL['sqlite']['unindexed'][str(s)]['clean_contained']['v10_pushdown_except_limit5']['median_ms'] for s in sizes]
    dk_ne = [SCAL['duckdb']['unindexed'][str(s)]['clean_contained']['v10_pushdown_not_exists_limit5']['median_ms'] for s in sizes]
    sq_ix = [SCAL['sqlite']['indexed_pk'][str(s)]['leakage_present']['v10_pushdown_not_exists_limit5']['median_ms'] for s in sizes]

    ax_sc.axhspan(2200, 13000, color=TERRA_L, alpha=0.65, zorder=0)
    ax_sc.axhline(5000, color=TERRA, lw=1.0, ls='--', zorder=1)
    ax_sc.text(-0.08, 6100, '5,000 ms Bench Cap (unindexed O(N²); op. 3s)', fontsize=6.5, fontweight='bold', color=TERRA_D)

    ax_sc.grid(True, which='major', axis='y', color='#E2E8F0', lw=0.7, ls='--', zorder=0)

    ax_sc.plot(xs[:3], sq_un_ne[:3], '-s', color=TERRA, lw=2.1, ms=5.2, mfc='#FFFFFF', mew=1.4, zorder=4)
    ax_sc.plot(xs[2:], sq_un_ne[2:], '--X', color=TERRA, lw=1.8, ms=6.8, zorder=4)
    ax_sc.text(1.75, 420, 'Naive NOT EXISTS\n(unindexed O(N²))', fontsize=6.8, fontweight='bold', color=TERRA_D, ha='left')

    ax_sc.plot(xs, sq_v9, '-^', color=AMBER, lw=2.0, ms=5.5, mfc=AMBER_L, mec=AMBER, mew=1.2, zorder=4)
    ax_sc.text(2.98, sq_v9[-1] * 1.48, f'Client Mat. ({sq_v9[-1]:.0f} ms)', fontsize=6.8, fontweight='bold', color=AMBER_D, ha='right')

    ax_sc.plot(xs, sq_ex, '-o', color=BLUE, lw=2.1, ms=5.3, mfc=BLUE, mec='#FFFFFF', mew=0.8, zorder=4)
    ax_sc.text(3.04, 6.2, f'EXCEPT L5 ({sq_ex[-1]:.1f} ms)', fontsize=6.8, fontweight='bold', color=BLUE_D, ha='right', va='center')

    ax_sc.plot(xs, dk_ne, '-D', color=PURPLE, lw=2.1, ms=5.2, mfc=PURPLE, mec='#FFFFFF', mew=0.8, zorder=4)
    ax_sc.text(2.98, 0.48, f'DuckDB Hash ({dk_ne[-1]:.1f} ms)', fontsize=6.8, fontweight='bold', color=PURPLE, ha='right', va='center')

    ax_sc.plot(xs, sq_ix, '-o', color=TEAL, lw=2.5, ms=6.0, mfc=TEAL, mec='#FFFFFF', mew=0.9, zorder=5)
    ax_sc.fill_between(xs, [v * 0.72 for v in sq_ix], [v * 1.35 for v in sq_ix], color=TEAL, alpha=0.14, zorder=2)
    ax_sc.text(1.5, 0.015, 'Indexed NOT EXISTS: 0.008 ms (early leak, O(k) xfer)',
               fontsize=6.7, fontweight='bold', color=TEAL_D, ha='center')

    ax_sc.set_yscale('log')
    ax_sc.set_ylim(0.004, 14500)
    ax_sc.set_xlim(-0.15, 3.15)
    ax_sc.set_xticks(xs)
    ax_sc.set_xticklabels(['1K', '10K', '100K', '1M rows'], fontsize=7.6, fontweight='bold')
    ax_sc.set_ylabel('Median Probe Latency (ms, log)', fontsize=8.0, fontweight='bold', color=INK)
    ax_sc.tick_params(axis='y', labelsize=7.4)
    ax_sc.spines['top'].set_visible(False)
    ax_sc.spines['right'].set_visible(False)

    # Bottom Real Multi-Engine Workload Callout Strip (exact unrounded 0.075 ms & 2.0x vs EXCEPT!)
    ax_rss = fig.add_axes([0.018, 0.040, 0.412, 0.185])
    ax_rss.set_xlim(0, 100)
    ax_rss.set_ylim(0, 100)
    ax_rss.axis('off')
    ax_rss.add_patch(mpatches.FancyBboxPatch((0.5, 2), 99, 95,
                                             boxstyle='round,pad=0.3,rounding_size=3.0',
                                             facecolor=WARM_BG, edgecolor='#D8CFC4', lw=0.9))
    ax_rss.text(3.0, 80, 'Real 1.06M BIRD (financial.trans)', fontsize=7.3, fontweight='bold', color=BLUE_D)
    ax_rss.text(3.0, 52, 'Client Mat: 655.7 ms (row_limit)', fontsize=6.9, color=TERRA_D)
    ax_rss.text(3.0, 22, 'Adaptive: 0.075 ms · 4.9 KB (8,742×)', fontsize=7.0, fontweight='bold', color=TEAL_D)
    ax_rss.plot([51.0, 51.0], [12, 88], color='#CBD5E1', lw=0.9)
    ax_rss.text(53.5, 80, 'TPC-H 6M DuckDB Q3 (OS Peak RSS)', fontsize=7.3, fontweight='bold', color=PURPLE)
    ax_rss.add_patch(mpatches.Rectangle((53.5, 48), 33.5, 16, facecolor=TERRA_L, edgecolor=TERRA, lw=0.7))
    ax_rss.text(55.0, 56.0, 'Client Mat: 1,317 MB · 2,716 ms', fontsize=6.4, fontweight='bold', color=TERRA_D, va='center')
    ax_rss.add_patch(mpatches.Rectangle((53.5, 18), 3.2, 16, facecolor=TEAL, edgecolor=TEAL_D, lw=0.7))
    ax_rss.text(58.0, 26.0, 'Adaptive: 126 MB (10.5× / 2× EX) · 15.6ms', fontsize=6.0, fontweight='bold', color=TEAL_D, va='center')

    # PANEL b: Stacked Relational View-Mode Coverage Jump (SPJ baseline -> Full Adaptive)
    panel_header(fig, 0.452, 0.968, 0.275, 'b',
                 'View-Mode Coverage Jump',
                 '')

    ax_cov = fig.add_axes([0.488, 0.135, 0.235, 0.745])
    cov = FAIR['bench_c_coverage']
    corpora = [
        ('SParC\n(701)', 'SParC_Dev_781'),
        ('CoSQL\n(590)', 'CoSQL_Dev_714'),
        ('Res-61\n(665)', 'C6_Reserve61_723'),
        ('BIRD\n(240)', 'C7_BIRD_300'),
    ]

    spj_p, topk_p, comp_p, hav_p, v10_p, eng_p = [], [], [], [], [], []
    for _, ckey in corpora:
        d = cov[ckey]
        sh = d['shared_table_followups']
        em = d['engine_modes']
        c_spj = em.get('spj_single_pk|spj_single_pk', 0)
        c_comp = sum(v for k, v in em.items() if 'composite_pk' in k)
        c_hav = sum(v for k, v in em.items() if 'having_view' in k and 'composite_pk' not in k)
        c_topk = sum(v for k, v in em.items() if 'topk_view' in k and 'composite_pk' not in k and 'having_view' not in k)
        assert c_spj + c_comp + c_hav + c_topk == d['engine_expanded_covered']
        spj_p.append(c_spj / sh * 100)
        topk_p.append(c_topk / sh * 100)
        comp_p.append(c_comp / sh * 100)
        hav_p.append(c_hav / sh * 100)
        v10_p.append(d['v10_pct_of_shared'])
        eng_p.append(d['engine_pct_of_shared'])

    cx = np.arange(len(corpora))
    bw = 0.56
    ax_cov.grid(True, axis='y', color='#E2E8F0', lw=0.7, ls='--', zorder=0)
    b1, b2, b3, b4 = np.array(spj_p), np.array(topk_p), np.array(comp_p), np.array(hav_p)

    ax_cov.bar(cx, b1, width=bw, color='#7FA6C9', edgecolor='#FFFFFF', lw=0.7, label='Single-PK SPJ', zorder=3)
    ax_cov.bar(cx, b2, width=bw, bottom=b1, color=TEAL, edgecolor='#FFFFFF', lw=0.7, label='+ Top-K Views', zorder=3)
    ax_cov.bar(cx, b3, width=bw, bottom=b1 + b2, color=PURPLE, edgecolor='#FFFFFF', lw=0.7, label='+ Composite PK', zorder=3)
    ax_cov.bar(cx, b4, width=bw, bottom=b1 + b2 + b3, color=AMBER, edgecolor='#FFFFFF', lw=0.7, label='+ HAVING Views', zorder=3)

    for i in range(len(corpora)):
        ax_cov.hlines(v10_p[i], cx[i] - 0.34, cx[i] + 0.34, color=TERRA_D, lw=1.9, ls='--', zorder=5)
        ax_cov.text(cx[i], v10_p[i] - 3.2, f'SPJ {v10_p[i]:.1f}%', ha='center', va='top',
                    fontsize=6.4, fontweight='bold', color='#FFFFFF' if v10_p[i] > 50 else TERRA_D,
                    bbox=dict(boxstyle='round,pad=0.14', facecolor=TERRA, edgecolor='none', alpha=0.88), zorder=6)
        ax_cov.text(cx[i], eng_p[i] + 1.8, f'{eng_p[i]:.1f}%', ha='center', va='bottom',
                    fontsize=7.9, fontweight='bold', color=TEAL_D)
        ax_cov.text(cx[i], eng_p[i] + 7.5, f'+{eng_p[i]-v10_p[i]:.1f} pp', ha='center', va='bottom',
                    fontsize=6.5, fontweight='bold', color=MUTE)

    ax_cov.set_ylim(0, 114)
    ax_cov.set_xticks(cx)
    ax_cov.set_xticklabels([c[0] for c in corpora], fontsize=7.4, fontweight='bold', color=INK)
    ax_cov.set_ylabel('Pushdown Coverage (%)', fontsize=7.9, fontweight='bold', color=INK)
    ax_cov.tick_params(axis='y', labelsize=7.4)
    ax_cov.spines['top'].set_visible(False)
    ax_cov.spines['right'].set_visible(False)
    ax_cov.legend(loc='lower center', bbox_to_anchor=(0.48, -0.25), ncol=2, frameon=False,
                  fontsize=6.8, handlelength=1.0, handletextpad=0.35, columnspacing=0.65)

    # PANEL c: Interleaved Latency + Paraphrase Robustness (clean DB labels + common-pop note!)
    panel_header(fig, 0.748, 0.968, 0.237, 'c',
                 'Timing & Paraphrase',
                 '')

    ax_t = fig.add_axes([0.785, 0.560, 0.195, 0.315])
    fa = FAIR['bench_a_fair_c6']['warm_cache']
    cats = ['p50\n(ms)', 'p95\n(ms)']
    v9_ms = [fa['v9_probe']['p50_ms'], fa['v9_probe']['p95_ms']]
    v10_ms = [fa['v10_probe']['p50_ms'], fa['v10_probe']['p95_ms']]
    eng_ms = [fa['engine_bounded_probe']['p50_ms'], fa['engine_bounded_probe']['p95_ms']]
    tx = np.arange(2)
    tw = 0.24
    ax_t.grid(True, axis='y', color='#E2E8F0', lw=0.65, ls='--', zorder=0)
    ax_t.bar(tx - tw, v9_ms, width=tw, color=SAND, edgecolor=AMBER_D, lw=0.7, label='Mat.', zorder=3)
    ax_t.bar(tx, v10_ms, width=tw, color=TEAL, edgecolor=TEAL_D, lw=0.7, label='Fixed', zorder=3)
    ax_t.bar(tx + tw, eng_ms, width=tw, color=BLUE, edgecolor=BLUE_D, lw=0.7, label='Adapt.', zorder=3)
    for i in range(2):
        ax_t.text(tx[i] - tw, v9_ms[i] + 0.06, f'{v9_ms[i]:.2f}', ha='center', va='bottom', fontsize=6.6, color=AMBER_D)
        ax_t.text(tx[i], v10_ms[i] + 0.06, f'{v10_ms[i]:.2f}', ha='center', va='bottom', fontsize=6.8, fontweight='bold', color=TEAL_D)
        ax_t.text(tx[i] + tw, eng_ms[i] + 0.06, f'{eng_ms[i]:.2f}', ha='center', va='bottom', fontsize=6.6, color=BLUE_D)
    ax_t.set_ylim(0, 2.28)
    ax_t.set_xticks(tx)
    ax_t.set_xticklabels(cats, fontsize=7.4, fontweight='bold', color=INK)
    ax_t.tick_params(axis='y', labelsize=7.0)
    ax_t.set_title('Interleaved C6 (5.95s -> 4.38s)', fontsize=7.0, fontweight='bold', color=DARK, pad=4, loc='left')
    ax_t.text(0.02, 1.44, 'EXPLAIN split:\n1,018 idx · 1,261 EXCEPT',
              ha='center', va='top', fontsize=6.2, color=BLUE_D,
              bbox=dict(boxstyle='round,pad=0.18', facecolor=BLUE_L, edgecolor=BLUE, lw=0.6))
    ax_t.spines['top'].set_visible(False)
    ax_t.spines['right'].set_visible(False)
    ax_t.legend(loc='upper left', bbox_to_anchor=(-0.02, 1.02), frameon=False, fontsize=6.4, ncol=3, handlelength=0.85, columnspacing=0.45)

    ax_p = fig.add_axes([0.785, 0.115, 0.195, 0.320])
    v10_ret = PARA['v10_relational_retention_pct']      # 26.1
    cf_ret = PARA['cuefree_relational_retention_pct']   # 84.4
    st_p = PARA['stats']
    v10_fp_o, v10_fp_p = st_p['v10_drift_fp_orig'], st_p['v10_drift_fp_para']
    cf_fp_o, cf_fp_p = st_p['cuefree_drift_fp_orig'], st_p['cuefree_drift_fp_para']

    ax_p.grid(True, axis='y', color='#E2E8F0', lw=0.65, ls='--', zorder=0)
    ax_p.bar([0], [v10_ret], width=0.44, color=TERRA_L, edgecolor=TERRA, lw=1.0, zorder=3)
    ax_p.bar([1], [cf_ret], width=0.44, color=TEAL, edgecolor=TEAL_D, lw=1.0, zorder=3)
    ax_p.text(0, v10_ret + 3.0, f'{v10_ret:.1f}%\n(6/23)', ha='center', va='bottom',
              fontsize=7.2, fontweight='bold', color=TERRA_D)
    ax_p.text(1, cf_ret + 3.0, f'{cf_ret:.1f}%\n(27/32)', ha='center', va='bottom',
              fontsize=7.3, fontweight='bold', color=TEAL_D)
    ax_p.annotate('same 14:\n78.6% vs 21.4%', xy=(0.76, 76), xytext=(0.18, 57),
                  fontsize=6.2, fontweight='bold', color=TEAL_D, ha='center',
                  arrowprops=dict(arrowstyle='->', color=TEAL_D, lw=1.3, connectionstyle='arc3,rad=-0.20'))

    ax_p.text(0, 5.5, f'FP: {v10_fp_o}%->{v10_fp_p}%', ha='center', va='bottom',
              fontsize=6.2, fontweight='bold', color=TERRA_D,
              bbox=dict(boxstyle='round,pad=0.14', facecolor='#FFFFFF', edgecolor=TERRA, lw=0.6))
    ax_p.text(1, 5.5, f'FP: {cf_fp_o}%->{cf_fp_p}%', ha='center', va='bottom',
              fontsize=6.2, fontweight='bold', color=TEAL_D,
              bbox=dict(boxstyle='round,pad=0.14', facecolor='#FFFFFF', edgecolor=TEAL_D, lw=0.6))

    ax_p.set_xlim(-0.48, 1.48)
    ax_p.set_ylim(0, 110)
    ax_p.set_xticks([0, 1])
    ax_p.set_xticklabels(['Lexical\nGate', 'Cue-Free\nSemantic'], fontsize=7.3, fontweight='bold', color=INK)
    ax_p.set_ylabel('Retention (%)', fontsize=7.6, fontweight='bold', color=INK)
    ax_p.tick_params(axis='y', labelsize=7.0)
    ax_p.set_title('Cue-Stripped Paraphrase (N=300)', fontsize=7.2, fontweight='bold', color=DARK, pad=4, loc='left')
    ax_p.spines['top'].set_visible(False)
    ax_p.spines['right'].set_visible(False)

    save_and_verify(fig, 'fig5_systems_scaling')


if __name__ == '__main__':
    build_fig3()
    build_fig4()
    build_fig5()
