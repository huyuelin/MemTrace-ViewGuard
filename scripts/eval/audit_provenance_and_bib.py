"""Step 5a: Complete Forensic Data Provenance, Overlap, SHA-Freeze & Bibliography Audit.

Produces: results/diagnostics/guard_v11_audit_20261128/PROVENANCE_AND_BIB_AUDIT.json
Audits:
  1. Exact DB overlap between EVERY track (Dev-185, Dev-360, C1 Clean-30, C2 SParC Dev, C3 CoSQL Dev, C6 Reserve-61, C7 BIRD)
     and DEVELOPMENT_DB_EXCLUSION.json + Nov 20 bird sequences.
  2. Exact SQL overlap for C7 vs prior BIRD samples.
  3. Exact file mtime & SHA-256 verification for V9 & V10 freezes.
  4. All cited BibTeX entries vs `references.bib` (identifies missing x-verified / unverified / missing model citations).
"""
from pathlib import Path
from datetime import datetime, timezone
import hashlib, json, re

R = Path(__file__).resolve().parents[2]
OUT = R / 'results/diagnostics/guard_v11_audit_20261128'
OUT.mkdir(parents=True, exist_ok=True)


def main():
    excl = json.loads((R / 'results/diagnostics/guard_v4_confirmation_20261125/DEVELOPMENT_DB_EXCLUSION.json').read_text())
    excl_dbs = set(x.lower() for x in excl.get('database_names', []))
    part = json.loads((R / 'results/diagnostics/guard_v8_20261127/PARTITION_LOCK.json').read_text())

    tracks = {
        'Dev-185': R / 'results/diagnostics/guard_v8_20261127/CAUSAL185_INPUT.json',
        'Dev-360': R / 'results/diagnostics/guard_v8_20261127/DEV_POOL_360_INPUT.json',
        'C1_Clean30': R / 'results/diagnostics/guard_v8_20261127/HELDOUT_CLEAN_360_INPUT.json',
        'C2_SParC_Dev': R / 'results/diagnostics/guard_v8_20261127/SPARC_DEV_781_INPUT.json',
        'C3_CoSQL_Dev': R / 'results/diagnostics/guard_v8_20261127/COSQL_DEV_INPUT.json',
        'C6_Reserve61': R / 'results/diagnostics/guard_v10_20261128/C6_RESERVE61_INPUT.json',
        'C7_BIRD_MT': R / 'results/diagnostics/guard_v10_20261128/C7_BIRD_COMPLEX_MT_INPUT.json',
    }

    # Load Nov 20 BIRD sequences for exact SQL overlap check
    nov20_sqls = set()
    nov20_p = R / 'results/raw/benchmark/bird_test_selected_v3_dictionary_20261120/sequences.jsonl'
    if nov20_p.exists():
        for ln in nov20_p.read_text().splitlines():
            if not ln.strip(): continue
            obj = json.loads(ln)
            db = (obj.get('db_id') or '').lower()
            for k in ('SQL', 'sql', 'reference_SQL', 'query', 'old_SQL'):
                if isinstance(obj.get(k), str):
                    nov20_sqls.add((db, obj[k].strip()))
            for t in obj.get('turns', []):
                for k in ('SQL', 'sql', 'query'):
                    if isinstance(t.get(k), str):
                        nov20_sqls.add((db, t[k].strip()))

    prov = {}
    all_db_sets = {}
    for name, p in tracks.items():
        if not p.exists():
            prov[name] = {'missing': True}; continue
        obj = json.loads(p.read_text())
        dbs = sorted({c['db_id'] for c in obj['cases']})
        # Strip prefix like bird__ / dr__ / archer__ / sparc__ for normalized source DB name
        norm_dbs = sorted({d.split('__')[-1].lower() for d in dbs})
        all_db_sets[name] = set(norm_dbs)
        in_excl = sorted(d for d in norm_dbs if d in excl_dbs)
        prov[name] = {
            'N_cases': len(obj['cases']),
            'N_unique_dbs': len(norm_dbs),
            'overlap_with_dev_exclusion_dbs': len(in_excl),
            'overlap_db_sample': in_excl[:10],
            'file_mtime_utc': datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc).isoformat(),
        }

    # Cross-track DB overlaps
    cross = {}
    names = list(all_db_sets.keys())
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            ov = sorted(all_db_sets[names[i]] & all_db_sets[names[j]])
            if ov:
                cross[f'{names[i]}__VS__{names[j]}'] = {'count': len(ov), 'dbs': ov[:10]}

    # C7 exact SQL overlap with Nov 20
    c7_inp = json.loads(tracks['C7_BIRD_MT'].read_text())
    c7_ref = json.loads((R / 'results/diagnostics/guard_v10_20261128/C7_BIRD_COMPLEX_MT_REFERENCE_OFFLINE.json').read_text())
    c7_rmap = {r['question_id']: r['SQL'].strip() for r in (c7_ref if isinstance(c7_ref, list) else c7_ref['records'])}
    c7_old_match = 0; c7_ref_match = 0; c7_any_match = 0
    for c in c7_inp['cases']:
        db = c['db_id'].lower()
        om = (db, c['old_SQL'].strip()) in nov20_sqls
        rm = (db, c7_rmap[c['question_id']]) in nov20_sqls
        if om: c7_old_match += 1
        if rm: c7_ref_match += 1
        if om or rm: c7_any_match += 1

    # Freeze file audit
    freezes = {}
    for tag, fp in [('V9', R / 'results/diagnostics/guard_v9_20261127/FINAL_FREEZE_V9.json'),
                    ('V10', R / 'results/diagnostics/guard_v10_20261128/FINAL_FREEZE_V10.json')]:
        fo = json.loads(fp.read_text())
        checks = {}
        for rel, exp_h in fo.get('sha256', {}).items():
            cur_p = R / rel
            cur_h = hashlib.sha256(cur_p.read_bytes()).hexdigest() if cur_p.exists() else 'MISSING'
            checks[rel] = {'match': cur_h == exp_h, 'expected': exp_h[:12], 'actual': cur_h[:12],
                           'mtime_utc': datetime.fromtimestamp(cur_p.stat().st_mtime, tz=timezone.utc).isoformat() if cur_p.exists() else None}
        freezes[tag] = {'freeze_utc': fo.get('utc'), 'checks': checks}

    # Bibliography audit
    bib_txt = (R / 'references.bib').read_text()
    cited = set()
    for tex in (R / 'sections').glob('*.tex'):
        for m in re.findall(r'\\cite[a-z]*\{([^}]+)\}', tex.read_text()):
            for k in m.split(','):
                cited.add(k.strip())
    entries = re.split(r'\n(?=@)', bib_txt)
    bib_status = {}
    for ent in entries:
        m = re.match(r'@\w+\{([^,]+),', ent.strip())
        if not m: continue
        key = m.group(1).strip()
        bib_status[key] = {
            'cited': key in cited,
            'has_x_verified': 'x-verified' in ent.lower(),
            'has_url_or_doi': bool(re.search(r'\b(?:url|doi|eprint)\s*=', ent, re.I)),
        }
    unverified_cited = sorted(k for k in cited if not bib_status.get(k, {}).get('has_x_verified'))
    missing_from_bib = sorted(k for k in cited if k not in bib_status)

    report = {
        'utc': datetime.now(timezone.utc).isoformat(),
        'track_provenance': prov,
        'cross_track_db_overlaps': cross,
        'c7_nov20_sql_overlap': {'old_sql_matches': c7_old_match, 'ref_sql_matches': c7_ref_match, 'any_matches': c7_any_match, 'total': len(c7_inp['cases'])},
        'freeze_audit': freezes,
        'bibliography': {
            'total_cited': len(cited),
            'missing_from_bib': missing_from_bib,
            'unverified_cited_count': len(unverified_cited),
            'unverified_cited_keys': unverified_cited,
        },
    }
    (OUT / 'PROVENANCE_AND_BIB_AUDIT.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
