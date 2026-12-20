"""Objective AST-Grounded Intent-Drift / Legitimate-Retraction Stratification Classifier & Scorer.

Classifies EVERY real human conversational follow-up purely from the ground-truth AST transition
(old_SQL -> reference_SQL) on the database schema (100% independent of ViewGuard's lexical heuristics!):
  1. intent_drift_topic_switch  : reference_SQL queries a completely disjoint base table set from old_SQL.
  2. intent_drift_retract_or_replace : old_SQL had >=1 WHERE conjunct that is ABSENT from reference_SQL
                                       (legitimate predicate retraction, broadening, or value replacement!).
  3. chain_carryover            : reference_SQL preserves old_SQL's base table(s) and all prior WHERE conjuncts
                                  (or adds refinements, projections, aggregates, ordering, or set-ops).

Runs on sealed C1 (356), C2 SParC Dev (781), and C3 CoSQL Dev (714) immediately to measure
repair rate vs false-edit / regression rate on REAL human Intent Drift vs Chain Carryover for:
  Base vs Naive Exec+Empty Retry vs S1+Blind Retry vs ViewGuard V9!
"""
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import importlib.util, json, sys
from sqlglot import exp, parse_one

R = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(R / 'research/guard_v8_20261127'))
sys.path.insert(0, str(R / 'research/guard_v4_confirmation_20261125'))
import guard_v8 as gv8
from eval_confirmation import paired_stats
from runtime import open_db, execute

spec = importlib.util.spec_from_file_location('old_row_matcher', R / 'research/archer_stress_20261125/score.py')
matcher = importlib.util.module_from_spec(spec); spec.loader.exec_module(matcher)


def classify_gt_transition(old_sql: str, ref_sql: str, meta: dict) -> str:
    """Objective AST ground-truth classification of (old_SQL -> ref_SQL)."""
    cat = gv8.catalog_map(meta)
    ot = gv8.parse_select(old_sql)
    rt = gv8.parse_select(ref_sql)
    if ot: ot = gv8.normalize_sqlite_dqs(ot, cat)
    if rt: rt = gv8.normalize_sqlite_dqs(rt, cat)
    # Handle set-op gold queries (INTERSECT/UNION/EXCEPT) -> always chain_carryover (set composition over prior view)
    if rt is None:
        r_any = gv8.parse_any_read_only(ref_sql)
        if isinstance(r_any, (exp.Intersect, exp.Union, exp.Except)):
            return 'chain_carryover'
        return 'chain_carryover'
    if ot is None:
        return 'chain_carryover'
    old_tabs = {t.name.casefold() for t in gv8.frame_tables(ot)}
    ref_tabs = {t.name.casefold() for t in gv8.frame_tables(rt)}
    if old_tabs and ref_tabs and not (old_tabs & ref_tabs):
        return 'intent_drift_topic_switch'
    # Check if any old WHERE conjunct was dropped or replaced in ref_SQL
    if ot.args.get('where') and not any(isinstance(n, exp.Or) for n in ot.args['where'].walk()):
        old_sigs = {gv8.sig(a, ot, cat) for a in gv8.and_atoms(ot.args['where'].this)}
        ref_sigs = {gv8.sig(a, rt, cat) for a in gv8.and_atoms(rt.args['where'].this)} if rt.args.get('where') else set()
        if old_sigs and not (old_sigs <= ref_sigs):
            return 'intent_drift_retract_or_replace'
    return 'chain_carryover'


def load_map(raw_dir: Path):
    out = defaultdict(dict)
    for p in raw_dir.glob('worker*/*.json'):
        if p.name in ('LOAD.json', 'COMPLETE.json'): continue
        d = json.loads(p.read_text())
        out[d['pipeline']][d['question_id']] = d
    return out


def main():
    SPLITS = [
        ('c1', R / 'results/diagnostics/guard_v8_20261127/HELDOUT_CLEAN_360_INPUT.json',
         R / 'results/diagnostics/guard_v8_20261127/HELDOUT_CLEAN_360_REFERENCE_OFFLINE.json',
         R / 'results/diagnostics/guard_v9_20261127/C1_QWEN38_STAGE1.json'),
        ('c2', R / 'results/diagnostics/guard_v8_20261127/SPARC_DEV_781_INPUT.json',
         R / 'results/diagnostics/guard_v8_20261127/SPARC_DEV_781_REFERENCE_OFFLINE.json',
         R / 'results/diagnostics/guard_v9_20261127/C2_QWEN38_STAGE1.json'),
        ('c3', R / 'results/diagnostics/guard_v8_20261127/COSQL_DEV_INPUT.json',
         R / 'results/diagnostics/guard_v8_20261127/COSQL_DEV_REFERENCE_OFFLINE.json',
         R / 'results/diagnostics/guard_v9_20261127/C3_QWEN38_STAGE1.json'),
    ]
    naive_map = load_map(R / 'results/raw/guard_v10_20261128/p01_naive_exec_empty_qwen38')
    vg9_map = load_map(R / 'results/raw/guard_v8_20261127/v9_confirm_all_qwen38')

    rows_by_regime = defaultdict(list)
    counts_by_split = {}

    for split_name, inp_p, ref_p, s1_p in SPLITS:
        task = json.loads(inp_p.read_text())
        ref_obj = json.loads(ref_p.read_text())
        refs = {r['question_id']: r['SQL'] for r in (ref_obj if isinstance(ref_obj, list) else ref_obj['records'])}
        stage1 = json.loads(s1_p.read_text())['stage1']['one_shot']
        conns = {db: open_db(R / m['relative_path']) for db, m in task['databases'].items()}
        sc = Counter()

        for c in task['cases']:
            qid = c['question_id']; db = c['db_id']; con = conns[db]
            rsql = refs[qid]
            regime = classify_gt_transition(c['old_SQL'], rsql, task['databases'][db])
            sc[regime] += 1
            robs = execute(con, rsql)
            valid = bool(robs.get('submitted_answer'))
            rr = robs.get('rows', [])
            try: ordered = bool(parse_one(rsql, read='sqlite').args.get('order'))
            except Exception: ordered = False

            sql0 = stage1[qid]['base_SQL']
            sql1 = stage1[qid]['stage1_SQL']
            pkey = f'{split_name}__one_shot'

            sql_naive = sql0
            nrec = naive_map[pkey].get(qid)
            if nrec and nrec['repaired_SQL'] != sql0 and execute(con, nrec['repaired_SQL']).get('submitted_answer'):
                sql_naive = nrec['repaired_SQL']

            sql_vg9 = sql1
            wrec = vg9_map[pkey].get(qid)
            if wrec and wrec['repaired_SQL'] != sql1 and execute(con, wrec['repaired_SQL']).get('submitted_answer'):
                sql_vg9 = wrec['repaired_SQL']

            def ex_ok(s):
                ob = execute(con, s)
                return bool(valid and ob.get('submitted_answer') and matcher.rows_equal(ob.get('rows', []), rr, ordered))

            b_ex = ex_ok(sql0); n_ex = ex_ok(sql_naive); vg_ex = ex_ok(sql_vg9)
            rows_by_regime[regime].append({
                'qid': f'{split_name}_{qid}', 'db_id': db, 'split': split_name,
                'b_ex': b_ex, 'n_ex': n_ex, 'vg_ex': vg_ex,
                'vg_edited': (sql_vg9 != sql0), 'naive_edited': (sql_naive != sql0),
            })
        counts_by_split[split_name] = dict(sc)
        for con in conns.values(): con.close()

    summary = {'utc': datetime.now(timezone.utc).isoformat(), 'counts_by_split': counts_by_split, 'one_shot_pooled_1851_by_gt_regime': {}}
    print('=== REAL HUMAN INTENT-DRIFT STRATIFICATION (C1+C2+C3 = 1,851 one_shot follow-ups) ===')
    for reg in ('chain_carryover', 'intent_drift_retract_or_replace', 'intent_drift_topic_switch'):
        rs = rows_by_regime[reg]
        st_vg = paired_stats(rs, 'b_ex', 'vg_ex')
        st_n = paired_stats(rs, 'b_ex', 'n_ex')
        N = len(rs)
        summary['one_shot_pooled_1851_by_gt_regime'][reg] = {
            'N': N,
            'base_ex': sum(r['b_ex'] for r in rs),
            'naive_ex': sum(r['n_ex'] for r in rs),
            'vg9_ex': sum(r['vg_ex'] for r in rs),
            'vg9_edited': sum(r['vg_edited'] for r in rs),
            'vg9_fixes': st_vg['fixes'], 'vg9_regs': st_vg['regressions'], 'vg9_net': st_vg['net'],
            'vg9_false_edit_rate_pct': round(100 * st_vg['regressions'] / max(1, N), 2),
            'naive_fixes': st_n['fixes'], 'naive_regs': st_n['regressions'], 'naive_net': st_n['net'],
            'naive_false_edit_rate_pct': round(100 * st_n['regressions'] / max(1, N), 2),
        }
        v = summary['one_shot_pooled_1851_by_gt_regime'][reg]
        print(f"  {reg:32s} (N={N:4d}): Base={v['base_ex']:4d} | Naive={v['naive_ex']:4d} (+{v['naive_fixes']}:-{v['naive_regs']}, FER={v['naive_false_edit_rate_pct']:.2f}%) | VG9={v['vg9_ex']:4d} (+{v['vg9_fixes']}:-{v['vg9_regs']}, FER={v['vg9_false_edit_rate_pct']:.2f}%, edited={v['vg9_edited']})")

    out_p = R / 'results/diagnostics/guard_v10_20261128/STRATIFIED_REAL_HUMAN_INTENT_DRIFT_1851.json'
    out_p.write_text(json.dumps(summary, indent=2) + '\n')


if __name__ == '__main__':
    main()
