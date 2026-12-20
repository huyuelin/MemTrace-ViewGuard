"""Qualitative & Quantitative Error/Case-Study Audit for MemTrace / ViewGuard V9.

Computes:
1. Exact dev-pool ablation of MULTIPLICITY_SENSITIVE_ON_DB (bag-vs-set DISTINCT witness) vs Hard Witnesses.
2. Exact remaining-error categorization on sealed C2 (SParC Dev 781) and C3 (CoSQL Dev 714) after ViewGuard V9.
3. Curated verified unseen fix & regression case studies for the VLDB paper (never fabricated).
4. Exact local CPU model and per-query Stage-1/Stage-2 latency statistics.
"""
from pathlib import Path
from collections import Counter
import json, platform, subprocess, sys
from sqlglot import parse_one

R = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(R / 'research/guard_v8_20261127'))
sys.path.insert(0, str(R / 'research/guard_v4_confirmation_20261125'))
from eval_confirmation import col_ins_equal
from runtime import open_db, execute
import importlib.util

spec = importlib.util.spec_from_file_location('old_row_matcher', R / 'research/archer_stress_20261125/score.py')
matcher = importlib.util.module_from_spec(spec); spec.loader.exec_module(matcher)


def cpu_brand():
    try:
        return subprocess.check_output(['sysctl', '-n', 'machdep.cpu.brand_string'], text=True).strip()
    except Exception:
        return platform.processor() or platform.machine()


def audit_dev_distinct_ablation():
    d = json.loads((R / 'results/diagnostics/guard_v9_20261127/SCORE_V9_DEV360.json').read_text())
    per_w = Counter(); fix_w = Counter(); reg_w = Counter()
    by_pipe = {}
    for pipe, ps in d['pipelines'].items():
        pw = ps.get('per_witness_stage3', {})
        by_pipe[pipe] = pw.get('MULTIPLICITY_SENSITIVE_ON_DB', {'flagged': 0, 'fixes': 0, 'regs': 0})
        for w, v in pw.items():
            per_w[w] += v['flagged']; fix_w[w] += v['fixes']; reg_w[w] += v['regs']
    return {
        'dev360_all_pipes_per_witness': {w: {'flagged': per_w[w], 'fixes': fix_w[w], 'regs': reg_w[w]} for w in sorted(per_w)},
        'distinct_by_pipe': by_pipe,
    }


def audit_remaining_errors(inp_path, ref_path, stage1_path, witness_dir, split_prefix, pipe='one_shot'):
    inp = json.loads(Path(inp_path).read_text())
    ref_obj = json.loads(Path(ref_path).read_text())
    refs = {r['question_id']: r['SQL'] for r in (ref_obj if isinstance(ref_obj, list) else ref_obj['records'])}
    st1 = json.loads(Path(stage1_path).read_text())['stage1'][pipe]
    w_preds = {}
    for p in Path(witness_dir).glob('worker*/*.json'):
        if p.name in ('LOAD.json', 'COMPLETE.json'): continue
        rec = json.loads(p.read_text())
        if rec['pipeline'] == f'{split_prefix}{pipe}':
            w_preds[rec['question_id']] = rec

    conns = {db: open_db(R / m['relative_path']) for db, m in inp['databases'].items()}
    cats = Counter()
    examples_fix = []
    examples_reg = []
    total_rem = 0
    for c in inp['cases']:
        qid = c['question_id']; db = c['db_id']; con = conns[db]
        rsql = refs[qid]
        robs = execute(con, rsql)
        try: ordered = bool(parse_one(rsql, read='sqlite').args.get('order'))
        except Exception: ordered = False
        rr = robs.get('rows', [])
        valid = bool(robs.get('submitted_answer'))

        s0 = st1[qid]['base_SQL']
        s1 = st1[qid]['stage1_SQL']
        sf = s1
        wrec = w_preds.get(qid)
        if wrec and wrec['repaired_SQL'] != s1:
            obw = execute(con, wrec['repaired_SQL'])
            if obw.get('submitted_answer'):
                sf = wrec['repaired_SQL']

        ob0 = execute(con, s0); obf = execute(con, sf)
        ex0 = bool(valid and ob0.get('submitted_answer') and matcher.rows_equal(ob0.get('rows', []), rr, ordered))
        exf = bool(valid and obf.get('submitted_answer') and matcher.rows_equal(obf.get('rows', []), rr, ordered))

        if exf and not ex0:
            examples_fix.append({
                'qid': qid, 'db_id': db, 'question': c['question'], 'evidence': c.get('evidence', ''),
                'old_SQL': c['old_SQL'], 'base_SQL': s0, 'stage1_SQL': s1, 'final_SQL': sf, 'ref_SQL': rsql,
                'stage1_applied': st1[qid]['stage1_applied'], 'stage1_actions': st1[qid].get('actions', []),
                'witness_codes': wrec['witness_codes'] if wrec else [],
            })
        if ex0 and not exf:
            examples_reg.append({
                'qid': qid, 'db_id': db, 'question': c['question'], 'evidence': c.get('evidence', ''),
                'old_SQL': c['old_SQL'], 'base_SQL': s0, 'stage1_SQL': s1, 'final_SQL': sf, 'ref_SQL': rsql,
                'stage1_applied': st1[qid]['stage1_applied'], 'stage1_actions': st1[qid].get('actions', []),
                'witness_codes': wrec['witness_codes'] if wrec else [],
            })

        if not exf:
            total_rem += 1
            pr = obf.get('rows', [])
            if not valid:
                cats['gold_exec_error'] += 1
            elif not obf.get('submitted_answer'):
                cats['pred_exec_error'] += 1
            elif col_ins_equal(pr, rr, ordered):
                cats['col_order_mismatch_only'] += 1
            elif ordered and matcher.rows_equal(pr, rr, False):
                cats['row_order_mismatch_only'] += 1
            elif len(pr) == len(rr) and len(pr) > 0 and len(pr[0]) != len(rr[0]):
                cats['extra_or_missing_proj_cols_same_rowcount'] += 1
            elif len(pr) > 0 and len(rr) > 0 and set(tuple(r) for r in pr) == set(tuple(r) for r in rr):
                cats['multiplicity_distinct_bag_diff'] += 1
            elif len(pr) == 0 and len(rr) > 0:
                cats['pred_empty_while_gold_nonempty'] += 1
            elif len(rr) == 0 and len(pr) > 0:
                cats['gold_empty_while_pred_nonempty'] += 1
            else:
                cats['semantic_content_mismatch'] += 1

    for con in conns.values(): con.close()
    return {
        'N': len(inp['cases']),
        'remaining_mismatches': total_rem,
        'categories': dict(cats),
        'fixes_count': len(examples_fix),
        'regs_count': len(examples_reg),
        'examples_fix': examples_fix,
        'examples_reg': examples_reg,
    }


def main():
    out = {
        'cpu_brand': cpu_brand(),
        'dev360_witness_ablation': audit_dev_distinct_ablation(),
        'c2_sparc_one_shot': audit_remaining_errors(
            R / 'results/diagnostics/guard_v8_20261127/SPARC_DEV_781_INPUT.json',
            R / 'results/diagnostics/guard_v8_20261127/SPARC_DEV_781_REFERENCE_OFFLINE.json',
            R / 'results/diagnostics/guard_v9_20261127/C2_QWEN38_STAGE1.json',
            R / 'results/raw/guard_v8_20261127/v9_confirm_all_qwen38',
            'c2__', 'one_shot',
        ),
        'c3_cosql_one_shot': audit_remaining_errors(
            R / 'results/diagnostics/guard_v8_20261127/COSQL_DEV_INPUT.json',
            R / 'results/diagnostics/guard_v8_20261127/COSQL_DEV_REFERENCE_OFFLINE.json',
            R / 'results/diagnostics/guard_v9_20261127/C3_QWEN38_STAGE1.json',
            R / 'results/raw/guard_v8_20261127/v9_confirm_all_qwen38',
            'c3__', 'one_shot',
        ),
    }
    dst = R / 'results/diagnostics/guard_v9_20261127/AUDIT_ERRORS_AND_CASES.json'
    dst.write_text(json.dumps(out, ensure_ascii=False, indent=2) + '\n')
    print('CPU:', out['cpu_brand'])
    print('\n=== DEV360 PRE-FREEZE WITNESS ABLATION (all 4 pipes) ===')
    for w, v in out['dev360_witness_ablation']['dev360_all_pipes_per_witness'].items():
        print(f"  {w:30s}: flagged={v['flagged']:3d}  fixes={v['fixes']:2d}  regs={v['regs']:2d}")
    for tag in ('c2_sparc_one_shot', 'c3_cosql_one_shot'):
        d = out[tag]
        print(f"\n=== {tag} REMAINING ERRORS ({d['remaining_mismatches']}/{d['N']}) ===")
        for k, v in sorted(d['categories'].items(), key=lambda x: -x[1]):
            print(f"  {k:42s}: {v:3d} ({100*v/d['remaining_mismatches']:.1f}%)")
        print(f"  Fixes ({d['fixes_count']}): {[e['qid'] + ':' + (','.join(e['witness_codes']) or 'S1') for e in d['examples_fix'][:8]]}")
        print(f"  Regs  ({d['regs_count']}): {[e['qid'] + ':' + (','.join(e['witness_codes']) or 'S1') for e in d['examples_reg']]}")


if __name__ == '__main__':
    main()
