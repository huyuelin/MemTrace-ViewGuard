"""Full paired head-to-head + AST ground-truth Intent-Drift comparison on C6_RESERVE61 (61 untouched DBs).

Compares Base vs Naive Exec+Empty Retry vs S1+Blind Same-Subset vs ViewGuard V9 vs ViewGuard V10
across all 4 pipelines (2,892 queries on Qwen3.8-27B) and 2 pipelines (1,446 queries on Qwen2.5-Coder-32B),
plus objective AST ground-truth Intent-Drift stratification (chain_carryover vs retract_or_replace vs topic_switch).
"""
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib, importlib.util, json, sys
from sqlglot import parse_one

R = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(R / 'research/guard_v8_20261127'))
sys.path.insert(0, str(R / 'research/guard_v4_confirmation_20261125'))
sys.path.insert(0, str(R / 'research/guard_v10_20261128'))
from eval_confirmation import paired_stats
from runtime import open_db, execute
from stratify_intent_drift import classify_gt_transition

spec = importlib.util.spec_from_file_location('old_row_matcher', R / 'research/archer_stress_20261125/score.py')
matcher = importlib.util.module_from_spec(spec); spec.loader.exec_module(matcher)


def load_sealed_map(raw_dir: Path):
    seal = json.loads((raw_dir / 'GENERATION_SEAL.json').read_text())
    for rel, h in seal['sha256'].items():
        assert hashlib.sha256((R / rel).read_bytes()).hexdigest() == h, rel
    out = defaultdict(dict)
    for p in raw_dir.glob('worker*/*.json'):
        if p.name in ('LOAD.json', 'COMPLETE.json'):
            continue
        d = json.loads(p.read_text())
        out[d['pipeline']][d['question_id']] = d
    return out


def eval_c6_q38():
    D = R / 'results/diagnostics/guard_v10_20261128'
    RW = R / 'results/raw/guard_v10_20261128'
    task = json.loads((D / 'C6_RESERVE61_INPUT.json').read_text())
    ref_obj = json.loads((D / 'C6_RESERVE61_REFERENCE_OFFLINE.json').read_text())
    refs = {r['question_id']: r['SQL'] for r in (ref_obj if isinstance(ref_obj, list) else ref_obj['records'])}

    s1_v10 = json.loads((D / 'C6_Q38_V10_STAGE1.json').read_text())['stage1']
    s1_v9 = json.loads((D / 'C6_Q38_V9_STAGE1.json').read_text())['stage1']

    v10_map = load_sealed_map(RW / 'c6_q38_v10_witness')
    v9_map = load_sealed_map(RW / 'c6_q38_v9_witness')
    naive_map = load_sealed_map(RW / 'c6_q38_naive')
    blind_map = load_sealed_map(RW / 'c6_q38_v10_blind')

    conns = {db: open_db(R / m['relative_path']) for db, m in task['databases'].items()}
    ref_cache = {}
    gt_regimes = {}
    for c in task['cases']:
        qid = c['question_id']; db = c['db_id']; rsql = refs[qid]
        gt_regimes[qid] = classify_gt_transition(c['old_SQL'], rsql, task['databases'][db])
        robs = execute(conns[db], rsql)
        try:
            ordered = bool(parse_one(rsql, read='sqlite').args.get('order'))
        except Exception:
            ordered = False
        ref_cache[qid] = (bool(robs.get('submitted_answer')), robs.get('rows', []), ordered)

    pipes = ['one_shot', 'mtsql_selfcheck', 'cqr_rewrite', 'coe_edit']
    all_rows = []
    by_pipe = {}
    one_shot_by_regime = defaultdict(list)
    wit_h2h = defaultdict(lambda: Counter())

    for pipe in pipes:
        prows = []
        for c in task['cases']:
            qid = c['question_id']; db = c['db_id']; con = conns[db]
            valid, rr, ordered = ref_cache[qid]
            sql0 = s1_v10[pipe][qid]['base_SQL']
            sql1_10 = s1_v10[pipe][qid]['stage1_SQL']
            sql1_9 = s1_v9[pipe][qid]['stage1_SQL']

            def apply_rep(base_sql, rec):
                if rec and rec['repaired_SQL'] != base_sql and execute(con, rec['repaired_SQL']).get('submitted_answer'):
                    return rec['repaired_SQL']
                return base_sql

            w10 = v10_map[pipe].get(qid)
            w9 = v9_map[pipe].get(qid)
            wn = naive_map[pipe].get(qid)
            wb = blind_map[pipe].get(qid)

            sql_v10 = apply_rep(sql1_10, w10)
            sql_v9 = apply_rep(sql1_9, w9)
            sql_naive = apply_rep(sql0, wn)
            sql_blind = apply_rep(sql1_10, wb)

            cache = {}
            def ex(s):
                if s not in cache:
                    ob = execute(con, s)
                    cache[s] = bool(valid and ob.get('submitted_answer') and matcher.rows_equal(ob.get('rows', []), rr, ordered))
                return cache[s]

            r = {
                'qid': f'{pipe}__{qid}', 'db_id': db, 'pipe': pipe, 'regime': gt_regimes[qid],
                'base': ex(sql0), 's1_10': ex(sql1_10), 'v10': ex(sql_v10),
                'v9': ex(sql_v9), 'naive': ex(sql_naive), 'blind': ex(sql_blind),
                'v10_edited': (sql_v10 != sql0), 'v9_edited': (sql_v9 != sql0), 'naive_edited': (sql_naive != sql0),
            }
            prows.append(r)
            all_rows.append(r)
            if pipe == 'one_shot':
                one_shot_by_regime[gt_regimes[qid]].append(r)
            if w10 is not None:
                for wc in w10['witness_codes']:
                    wit_h2h[wc]['flagged'] += 1
                    if r['v10'] and not r['s1_10']: wit_h2h[wc]['v10_fix'] += 1
                    if r['s1_10'] and not r['v10']: wit_h2h[wc]['v10_reg'] += 1
                    if r['blind'] and not r['s1_10']: wit_h2h[wc]['blind_fix'] += 1
                    if r['s1_10'] and not r['blind']: wit_h2h[wc]['blind_reg'] += 1
                    if r['v10'] and not r['blind']: wit_h2h[wc]['h2h_v10_win'] += 1
                    if r['blind'] and not r['v10']: wit_h2h[wc]['h2h_blind_win'] += 1

        by_pipe[pipe] = {
            'N': len(prows),
            'base': sum(r['base'] for r in prows),
            's1_10': sum(r['s1_10'] for r in prows),
            'naive': sum(r['naive'] for r in prows),
            'blind': sum(r['blind'] for r in prows),
            'v9': sum(r['v9'] for r in prows),
            'v10': sum(r['v10'] for r in prows),
            'v10_vs_base': paired_stats(prows, 'base', 'v10'),
            'v10_vs_naive': paired_stats(prows, 'naive', 'v10'),
            'v10_vs_blind': paired_stats(prows, 'blind', 'v10'),
            'v10_vs_v9': paired_stats(prows, 'v9', 'v10'),
            'v9_vs_base': paired_stats(prows, 'base', 'v9'),
            'naive_vs_base': paired_stats(prows, 'base', 'naive'),
            'blind_vs_s1': paired_stats(prows, 's1_10', 'blind'),
            'v10_s3_vs_s1': paired_stats(prows, 's1_10', 'v10'),
        }

    pooled = {
        'N': len(all_rows),
        'base': sum(r['base'] for r in all_rows),
        's1_10': sum(r['s1_10'] for r in all_rows),
        'naive': sum(r['naive'] for r in all_rows),
        'blind': sum(r['blind'] for r in all_rows),
        'v9': sum(r['v9'] for r in all_rows),
        'v10': sum(r['v10'] for r in all_rows),
        'v10_vs_base': paired_stats(all_rows, 'base', 'v10'),
        'v10_vs_naive': paired_stats(all_rows, 'naive', 'v10'),
        'v10_vs_blind': paired_stats(all_rows, 'blind', 'v10'),
        'v10_vs_v9': paired_stats(all_rows, 'v9', 'v10'),
        'v9_vs_base': paired_stats(all_rows, 'base', 'v9'),
        'naive_vs_base': paired_stats(all_rows, 'base', 'naive'),
        'blind_vs_s1': paired_stats(all_rows, 's1_10', 'blind'),
        'v10_s3_vs_s1': paired_stats(all_rows, 's1_10', 'v10'),
    }

    strat = {}
    for reg in ('chain_carryover', 'intent_drift_retract_or_replace', 'intent_drift_topic_switch'):
        rs = one_shot_by_regime[reg]
        sv10 = paired_stats(rs, 'base', 'v10')
        sv9 = paired_stats(rs, 'base', 'v9')
        sn = paired_stats(rs, 'base', 'naive')
        N = len(rs)
        strat[reg] = {
            'N': N,
            'base': sum(r['base'] for r in rs),
            'naive': sum(r['naive'] for r in rs),
            'v9': sum(r['v9'] for r in rs),
            'v10': sum(r['v10'] for r in rs),
            'v10_fixes': sv10['fixes'], 'v10_regs': sv10['regressions'], 'v10_net': sv10['net'],
            'v10_fer_pct': round(100 * sv10['regressions'] / max(1, N), 2),
            'v9_fixes': sv9['fixes'], 'v9_regs': sv9['regressions'], 'v9_net': sv9['net'],
            'v9_fer_pct': round(100 * sv9['regressions'] / max(1, N), 2),
            'naive_fixes': sn['fixes'], 'naive_regs': sn['regressions'], 'naive_net': sn['net'],
            'naive_fer_pct': round(100 * sn['regressions'] / max(1, N), 2),
        }

    for con in conns.values():
        con.close()

    out = {
        'utc': datetime.now(timezone.utc).isoformat(),
        'split': 'C6_RESERVE61 (61 previously untouched DBs, N=723, Qwen3.8-27B)',
        'pooled_2892': pooled,
        'per_pipeline': by_pipe,
        'per_witness_v10_vs_blind_h2h': {k: dict(v) for k, v in sorted(wit_h2h.items())},
        'one_shot_gt_intent_drift_stratified': strat,
    }
    (D / 'SCORE_C6_Q38_FULL_H2H_AND_DRIFT.json').write_text(json.dumps(out, indent=2) + '\n')

    print('=== C6_RESERVE61 QWEN3.8-27B FULL HEAD-TO-HEAD (2,892 queries across 61 UNTOUCHED DBs) ===')
    print(f"POOLED (N=2892): Base={pooled['base']} | S1={pooled['s1_10']} | Naive={pooled['naive']} (+{pooled['naive_vs_base']['net']:+d}) | Blind={pooled['blind']} (S3={pooled['blind_vs_s1']['net']:+d}) | V9={pooled['v9']} ({pooled['v9_vs_base']['net']:+d}) | V10={pooled['v10']} ({pooled['v10_vs_base']['net']:+d}, +{pooled['v10_vs_base']['fixes']}:-{pooled['v10_vs_base']['regressions']}, p={pooled['v10_vs_base']['exact_McNemar_p']:.4g})")
    print(f"  H2H V10 vs Naive : {pooled['v10_vs_naive']['net']:+d} (+{pooled['v10_vs_naive']['fixes']}:-{pooled['v10_vs_naive']['regressions']}, p={pooled['v10_vs_naive']['exact_McNemar_p']:.4g})")
    print(f"  H2H V10 vs Blind : {pooled['v10_vs_blind']['net']:+d} (+{pooled['v10_vs_blind']['fixes']}:-{pooled['v10_vs_blind']['regressions']}, p={pooled['v10_vs_blind']['exact_McNemar_p']:.4g})")
    print(f"  H2H V10 vs V9    : {pooled['v10_vs_v9']['net']:+d} (+{pooled['v10_vs_v9']['fixes']}:-{pooled['v10_vs_v9']['regressions']}, p={pooled['v10_vs_v9']['exact_McNemar_p']:.4g})")
    for p in pipes:
        bp = by_pipe[p]
        print(f"  [{p:15s}] Base={bp['base']} | Naive={bp['naive']} | Blind={bp['blind']} | V9={bp['v9']} | V10={bp['v10']} (V10 vs Base {bp['v10_vs_base']['net']:+d} p={bp['v10_vs_base']['exact_McNemar_p']:.4g}; vs Naive {bp['v10_vs_naive']['net']:+d}; vs Blind {bp['v10_vs_blind']['net']:+d})")
    print('\n--- Per-Witness V10 vs Blind H2H ---')
    for k, v in sorted(wit_h2h.items()):
        print(f"  {k:28s}: flag={v['flagged']:3d} | V10=+{v['v10_fix']}:-{v['v10_reg']} | Blind=+{v['blind_fix']}:-{v['blind_reg']} | H2H V10 {v['h2h_v10_win']} vs {v['h2h_blind_win']} Blind")
    print('\n--- C6_RESERVE61 one_shot Objective AST Intent-Drift Stratification ---')
    for reg, v in strat.items():
        print(f"  {reg:32s} (N={v['N']:3d}): Base={v['base']:3d} | Naive={v['naive']:3d} (FER={v['naive_fer_pct']:.2f}%) | V9={v['v9']:3d} (+{v['v9_fixes']}:-{v['v9_regs']}, FER={v['v9_fer_pct']:.2f}%) | V10={v['v10']:3d} (+{v['v10_fixes']}:-{v['v10_regs']}, FER={v['v10_fer_pct']:.2f}%)")


if __name__ == '__main__':
    eval_c6_q38()
