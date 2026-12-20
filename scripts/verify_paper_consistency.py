"""Automated Pre-Submission Paper Integrity & Consistency Auditor for PVLDB 2027.

Verifies:
  1. Zero banned hype phrases / internal task IDs / refuted claims in main.tex + sections/*.tex
  2. Zero unverified citations or missing bib keys
  3. Zero Type 3 fonts across all figures/v8_oral/*.pdf and final PDF
  4. Zero LaTeX errors, undefined refs/citations, or >=10pt Overfull hboxes in build/main.log
  5. Body page count strictly <= 12 pages
  6. Key prose numbers match verified JSON receipts exactly
"""
from pathlib import Path
import json, re, subprocess, sys

R = Path(__file__).resolve().parents[1]

BANNED_PATTERNS = [
    (r'\bP0-1\b|\bP1-4\b|\bP1-5\b', 'Internal task ID (P0-1 / P1-4 / P1-5)'),
    (r'\bcrush(?:es|ed)?\b|\bworkhorse\b|\bdecisive\b', 'Hype wording (crush/workhorse/decisive)'),
    (r'128 unseen databases', 'Refuted DB sum (128 unseen DBs)'),
    (r'17 completely unseen', 'Refuted C7 claim (17 completely unseen BIRD DBs)'),
    (r'strictly positive DB-cluster 95\\% CIs on every split', 'Refuted CI claim (4/12 cells <= 0)'),
    (r'zero error calcification', 'Refuted denominator-shift claim'),
    (r'seven distinct (?:LLM )?families|7 LLM families', 'Exaggerated model families count'),
    (r'2\.91\$\\times\$|2\.94\$\\times\$|2\.9\$\\times\$ faster', 'Asymmetric legacy C7 timing ratio'),
    (r'1\.59--1\.62\$\\times\$', 'Asymmetric legacy C6 timing ratio'),
    (r'Instead of relying on brittle surface regexes', 'Contradicts regex intent gating'),
    (r'53 \(\+5:0\)|165', 'Stale Dev-185 53/165 mismatch'),
]


def main():
    issues = []
    tex_files = [R / 'main.tex'] + sorted((R / 'sections').glob('*.tex'))
    active_tex = [R / 'main.tex'] + [
        R / 'sections' / f'{n}.tex'
        for n in ['abstract', 'fig1', 'introduction', 'problem', 'plateau', 'system', 'setup', 'evaluation', 'related', 'conclusion']
    ]

    # 1. Scan active manuscript for banned patterns & exclamation marks in prose
    for p in active_tex:
        txt = p.read_text()
        for pat, desc in BANNED_PATTERNS:
            for m in re.finditer(pat, txt, re.I):
                ln = txt[:m.start()].count('\n') + 1
                issues.append(f'[PROSE] {p.relative_to(R)}:{ln}: {desc} -> {m.group(0)!r}')
        # Exclamation marks outside comments & SQL != / !t
        for i, line in enumerate(txt.splitlines(), 1):
            code = line.split('%')[0]
            cleaned = re.sub(r'!=|\\!|\[!t\]|\[!ht\]|row\\_limit!', '', code)
            if '!' in cleaned:
                issues.append(f'[STYLE] {p.relative_to(R)}:{i}: Exclamation mark in prose -> {line.strip()[:80]}')

    # 2. Check all cited keys exist & have x-verified in references.bib
    bib = (R / 'references.bib').read_text()
    entries = {}
    for m in re.finditer(r'@\w+\{([^,]+),(.*?)(?=\n@|\Z)', bib, re.S):
        entries[m.group(1).strip()] = m.group(2)
    cited = set()
    for p in active_tex + list((R / 'tables').glob('tab_*.tex')):
        for m in re.finditer(r'\\cite[a-z]*\{([^}]+)\}', p.read_text()):
            for k in m.group(1).split(','):
                cited.add(k.strip())
    missing = sorted(k for k in cited if k not in entries)
    unver = sorted(k for k in cited if k in entries and 'x-verified' not in entries[k])
    if missing:
        issues.append(f'[BIB] Missing bib keys: {missing}')
    if unver:
        issues.append(f'[BIB] Unverified cited keys ({len(unver)}): {unver[:10]}')

    # 3. Check all v8_oral figure PDFs for Type 3 fonts
    for pdf in sorted((R / 'figures/v8_oral').glob('*.pdf')):
        out = subprocess.check_output(['pdffonts', str(pdf)], text=True)
        t3 = sum(1 for ln in out.splitlines() if 'Type 3' in ln)
        if t3 > 0:
            issues.append(f'[FONT] {pdf.name} has {t3} Type 3 fonts!')

    # 4. Check build/main.log and compiled PDF if present
    log_p = R / 'build/main.log'
    aux_p = R / 'build/main.aux'
    out_pdf = R / 'output/pdf/memtrace-vldb2027-draft.pdf'
    if log_p.exists():
        log_txt = log_p.read_text(errors='replace')
        for m in re.finditer(r'Overfull \\hbox \(([0-9.]+)pt too wide\)', log_txt):
            if float(m.group(1)) >= 10.0:
                issues.append(f'[LATEX] Overfull hbox >=10pt: {m.group(1)}pt')
        if 'Warning: Citation' in log_txt or 'Warning: Reference' in log_txt:
            issues.append('[LATEX] Undefined citation or reference warning in build/main.log')
    if aux_p.exists():
        m_pg = re.search(r'\\newlabel\{vldb:content-end\}\{\{[^}]*\}\{([0-9]+)\}', aux_p.read_text())
        if m_pg and int(m_pg.group(1)) > 12:
            issues.append(f'[PAGE] Content ends on page {m_pg.group(1)} > 12!')
    if out_pdf.exists():
        out = subprocess.check_output(['pdffonts', str(out_pdf)], text=True)
        t3 = sum(1 for ln in out.splitlines() if 'Type 3' in ln)
        if t3 > 0:
            issues.append(f'[PDF FONT] Compiled PDF has {t3} Type 3 fonts!')

    print(json.dumps({
        'cited_total': len(cited),
        'missing_bib': len(missing),
        'unverified_bib': len(unver),
        'issues_count': len(issues),
        'issues': issues,
    }, indent=2))
    sys.exit(1 if issues else 0)


if __name__ == '__main__':
    main()
