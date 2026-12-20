"""P1-5 Official MTSQL-R1-4B Scorer (SParC Dev 781 & CoSQL Dev 714) + ViewGuard V10 Readiness Check.

Scores official taicheng/MTSQL-R1-SPARC-4B and taicheng/MTSQL-R1-CoSQL-4B checkpoints:
  - mtsql_r1_turn1 (1-call official RL checkpoint)
  - mtsql_r1_2step (2-call official RL checkpoint with SQLite execution feedback)
  - + ViewGuard V10 Stage 1 symbolic fast path (0 extra LLM calls!)
  - Reports exact EX, 3-DB Test-Suite, ColIns, token count, and Stage-2 witness trigger counts.
"""
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import argparse, hashlib, importlib.util, json, sys
from sqlglot import parse_one

R = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(R / 'research/guard_v10_20261128'))
sys.path.insert(0, str(R / 'research/guard_v8_20261127'))
sys.path.insert(0, str(R / 'research/guard_v4_confirmation_20261125'))
import viewguard_v10 as vg10
from eval_confirmation import col_ins_equal, build_perturbed_db_in_memory, paired_stats
from runtime import open_db, execute

spec = importlib.util.spec_from_file_location('old_row_matcher', R / 'research/archer_stress_20261125/score.py')
matcher = importlib.util.module_from_spec(spec); spec.loader.exec_module(matcher)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--input', required=True)
    ap.add_argument('--ref', required=True)
    ap.add_argument('--raw-dir', required=True)
    ap.add_argument('--out', required=True)
    args = ap.parse_args()

    task = json.loads(Path(args.input).read_text())
    ref_obj = json.loads(Path(args.ref).read_text())
    refs = {r['question_id']: r['SQL'] for r in (ref_obj if isinstance(ref_obj, list) else ref_obj['records'])}

    raw_dir = Path(args.raw_dir)
    seal = json.loads((raw_dir / 'GENERATION_SEAL.json').read_text())
    for rel, h in seal['sha256'].items():
        assert hashlib.sha256((R / rel).read_bytes()).hexdigest() == h, rel

    preds = {}
    for p in raw_dir.glob('worker*/*.json'):
        if p.name in ('LOAD.json', 'COMPLETE.json'): continue
        d = json.loads(p.read_text()); preds[d['question_id']] = d['pipelines']

    conns = {db: open_db(R / m['relative_path']) for db, m in task['databases'].items()}
    ts_conns = defaultdict(list)
    for db, meta in task['databases'].items():
        p = R / meta['relative_path']
        for si in range(3):
            ts_conns[db].append(build_perturbed_db_in_memory(p, seed=281128 + si * 97 + sum(ord(ch) for ch in db)))

    ref_cache = {}
    for c in task['cases']:
        qid = c['question_id']; db = c['db_id']; rsql = refs[qid]
        robs = execute(conns[db], rsql)
        try: ordered = bool(parse_one(rsql, read='sqlite').args.get('order'))
        except Exception: ordered = False
        ts_refs = [execute(tc, rsql) for tc in ts_conns[db]]
        ref_cache[qid] = (bool(robs.get('submitted_answer')), robs.get('rows', []), ordered, ts_refs)

    report = {'utc': datetime.now(timezone.utc).isoformat(), 'N': len(task['cases']), 'DBs': len(task['databases']), 'pipelines': {}}
    for pipe in ('mtsql_r1_turn1', 'mtsql_r1_2step'):
        rows = []; tok_tot = 0; trunc_cnt = 0; exec_ok_cnt = 0; s1_ed = 0; w_flag = 0
        for c in task['cases']:
            qid = c['question_id']; db = c['db_id']; con = conns[db]; meta = task['databases'][db]
            valid, rr, ordered, ts_refs = ref_cache[qid]
            pr = preds[qid][pipe]
            tok_tot += pr.get('input_tokens', 0) + pr.get('output_tokens', 0) + pr.get('stage1', {}).get('input_tokens', 0) + pr.get('stage1', {}).get('output_tokens', 0)
            if pr.get('truncated_at_budget'): trunc_cnt += 1
            sql0 = pr['decoded_SQL']
            s1 = vg10.apply_symbolic_fast_path_v10(c, sql0, meta)
            sql1 = s1['SQL'] if (s1['changed'] and execute(con, s1['SQL']).get('submitted_answer')) else sql0
            if sql1 != sql0: s1_ed += 1
            w, _, _ = vg10.probe_live_witnesses_v10(c, sql1, meta, con)
            if w: w_flag += 1

            def ev(sql_s):
                ob = execute(con, sql_s)
                sub = bool(ob.get('submitted_answer'))
                ex = bool(valid and sub and matcher.rows_equal(ob.get('rows', []), rr, ordered))
                ci = bool(valid and sub and col_ins_equal(ob.get('rows', []), rr, ordered))
                ts = ex
                if ts:
                    for tc, trob in zip(ts_conns[db], ts_refs):
                        if not trob.get('submitted_answer'): continue
                        tob = execute(tc, sql_s)
                        if not (tob.get('submitted_answer') and matcher.rows_equal(tob.get('rows', []), trob.get('rows', []), ordered)):
                            ts = False; break
                return sub, ex, ci, ts

            sub0, ex0, ci0, ts0 = ev(sql0)
            sub1, ex1, ci1, ts1 = (sub0, ex0, ci0, ts0) if sql1 == sql0 else ev(sql1)
            if sub0: exec_ok_cnt += 1
            rows.append({'qid': qid, 'db_id': db, 'b_ex': ex0, 's1_ex': ex1, 'b_ts': ts0, 's1_ts': ts1, 'b_ci': ci0})

        N = len(rows)
        st_s1 = paired_stats(rows, 'b_ex', 's1_ex')
        report['pipelines'][pipe] = {
            'N': N,
            'base_exact': sum(r['b_ex'] for r in rows),
            'base_exact_pct': round(100 * sum(r['b_ex'] for r in rows) / N, 2),
            'base_testsuite': sum(r['b_ts'] for r in rows),
            'base_col_ins': sum(r['b_ci'] for r in rows),
            'exec_valid': exec_ok_cnt,
            'truncated_count': trunc_cnt,
            'total_tokens': tok_tot,
            'v10_stage1_exact': sum(r['s1_ex'] for r in rows),
            'v10_stage1_edits': s1_ed,
            'v10_stage1_paired': st_s1,
            'v10_stage2_flagged': w_flag,
        }
        p = report['pipelines'][pipe]
        print(f"[{pipe:15s}] EX={p['base_exact']}/{N} ({p['base_exact_pct']}%) | TS={p['base_testsuite']} | ExecOK={exec_ok_cnt} | Trunc={trunc_cnt} | Tok={tok_tot:,} | +V10_S1={p['v10_stage1_exact']} (+{st_s1['fixes']}:-{st_s1['regressions']}) | V10_S2_flagged={w_flag}")

    for con in conns.values(): con.close()
    for cl in ts_conns.values():
        for tc in cl: tc.close()
    Path(args.out).write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
