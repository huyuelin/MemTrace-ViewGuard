"""Comprehensive ViewGuard V9 Scorer: Base vs Stage-1 Symbolic vs Full ViewGuard (Stage 1 + Witness-Gated Repair).

Includes strict exact match, column-order-insensitive match, multi-instance Test-Suite execution,
McNemar p-value, DB-cluster bootstrap 95% CI, per-witness-code fix/regression breakdown,
and full end-to-end Cost-Accuracy (calls, tokens, CPU+DB probe ms, GPU seconds).
"""
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import argparse, hashlib, importlib.util, itertools, json, math, random, sys
from sqlglot import parse_one

R = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(R / 'research/guard_v8_20261127'))
sys.path.insert(0, str(R / 'research/guard_v4_confirmation_20261125'))
from eval_confirmation import col_ins_equal, build_perturbed_db_in_memory, paired_stats
from runtime import open_db, execute

def load_mod(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    obj = importlib.util.module_from_spec(spec); spec.loader.exec_module(obj); return obj

matcher = load_mod('old_row_matcher', R / 'research/archer_stress_20261125/score.py')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--input', required=True)
    ap.add_argument('--ref', required=True)
    ap.add_argument('--base-raw-dir', required=True)
    ap.add_argument('--stage1-json', required=True)
    ap.add_argument('--witness-raw-dir', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--testsuite-instances', type=int, default=3)
    ap.add_argument('--split-prefix', default='')
    args = ap.parse_args()

    task = json.loads(Path(args.input).read_text())
    ref_obj = json.loads(Path(args.ref).read_text())
    refs = {r['question_id']: r['SQL'] for r in (ref_obj if isinstance(ref_obj, list) else ref_obj['records'])}
    st1_obj = json.loads(Path(args.stage1_json).read_text())
    stage1 = st1_obj['stage1']

    base_preds = {}
    for p in Path(args.base_raw_dir).glob('worker*/*.json'):
        if p.name in ('LOAD.json', 'COMPLETE.json'): continue
        d = json.loads(p.read_text()); base_preds[d['question_id']] = d['pipelines']

    w_raw = Path(args.witness_raw_dir)
    seal = json.loads((w_raw / 'GENERATION_SEAL.json').read_text())
    for rel, h in seal['sha256'].items():
        assert hashlib.sha256((R / rel).read_bytes()).hexdigest() == h, rel

    w_preds = defaultdict(dict)
    for p in w_raw.glob('worker*/*.json'):
        if p.name in ('LOAD.json', 'COMPLETE.json'): continue
        d = json.loads(p.read_text())
        pl = d['pipeline']
        if args.split_prefix:
            if not pl.startswith(args.split_prefix):
                continue
            pl = pl[len(args.split_prefix):]
        w_preds[pl][d['question_id']] = d

    conns = {}
    ts_conns = defaultdict(list)
    for db, meta in task['databases'].items():
        p = R / meta['relative_path']
        conns[db] = open_db(p)
        for si in range(args.testsuite_instances):
            ts_conns[db].append(build_perturbed_db_in_memory(p, seed=271127 + si * 97 + sum(ord(ch) for ch in db)))

    ref_cache = {}
    for c in task['cases']:
        qid = c['question_id']; db = c['db_id']; rsql = refs[qid]
        robs = execute(conns[db], rsql)
        try: ordered = bool(parse_one(rsql, read='sqlite').args.get('order'))
        except Exception: ordered = False
        ts_refs = [execute(tc, rsql) for tc in ts_conns[db]]
        ref_cache[qid] = (bool(robs.get('submitted_answer')), robs.get('rows', []), ordered, ts_refs)

    report = {'utc': datetime.now(timezone.utc).isoformat(), 'N': len(task['cases']), 'DBs': len(task['databases']), 'probe_seconds': st1_obj['probe_seconds'], 'pipelines': {}}
    print(f"=== VIEWGUARD V9 SCORE (N={len(task['cases'])}, DBs={len(task['databases'])}) ===")

    for pipe in sorted(stage1.keys()):
        rows = []
        wit_fix = Counter(); wit_reg = Counter(); wit_tot = Counter()
        base_tok = 0; extra_tok = 0; extra_calls = 0; s1_edits = 0; s3_edits = 0; rt_rej = 0
        for c in task['cases']:
            qid = c['question_id']; db = c['db_id']; con = conns[db]
            valid, rr, ordered, ts_refs = ref_cache[qid]
            s1i = stage1[pipe][qid]
            sql0 = s1i['base_SQL']
            sql1 = s1i['stage1_SQL']
            if s1i['stage1_applied']: s1_edits += 1

            # Base token accounting
            pr = base_preds[qid][pipe]
            bt = pr.get('input_tokens', 0) + pr.get('output_tokens', 0) + pr.get('stage1', {}).get('input_tokens', 0) + pr.get('stage1', {}).get('output_tokens', 0)
            if pipe in ('mtsql_selfcheck', 'with_v8_ledger_rev') and 'one_shot' in base_preds[qid]:
                bt += base_preds[qid]['one_shot'].get('input_tokens', 0) + base_preds[qid]['one_shot'].get('output_tokens', 0)
            base_tok += bt

            wrec = w_preds[pipe].get(qid)
            sql_final = sql1
            if wrec is not None:
                extra_calls += 1
                extra_tok += wrec.get('input_tokens', 0) + wrec.get('output_tokens', 0)
                cand_w = wrec['repaired_SQL']
                if cand_w != sql1:
                    ob_w = execute(con, cand_w)
                    if ob_w.get('submitted_answer'):
                        sql_final = cand_w; s3_edits += 1
                    else:
                        rt_rej += 1

            def ev(sql_s):
                ob = execute(con, sql_s)
                sub = bool(ob.get('submitted_answer'))
                ex = bool(valid and sub and matcher.rows_equal(ob.get('rows', []), rr, ordered))
                ci = bool(valid and sub and col_ins_equal(ob.get('rows', []), rr, ordered))
                ts = ex
                if ts and args.testsuite_instances > 0:
                    for tc, trob in zip(ts_conns[db], ts_refs):
                        if not trob.get('submitted_answer'): continue
                        tob = execute(tc, sql_s)
                        if not (tob.get('submitted_answer') and matcher.rows_equal(tob.get('rows', []), trob.get('rows', []), ordered)):
                            ts = False; break
                return sub, ex, ci, ts

            sub0, ex0, ci0, ts0 = ev(sql0)
            sub1, ex1, ci1, ts1 = (sub0, ex0, ci0, ts0) if sql1 == sql0 else ev(sql1)
            subf, exf, cif, tsf = (sub1, ex1, ci1, ts1) if sql_final == sql1 else ev(sql_final)

            if wrec is not None:
                for wc in wrec['witness_codes']:
                    wit_tot[wc] += 1
                    if exf and not ex1: wit_fix[wc] += 1
                    if ex1 and not exf: wit_reg[wc] += 1

            rows.append({
                'qid': qid, 'db_id': db,
                'b_ex': ex0, 's1_ex': ex1, 'vg_ex': exf,
                'b_ci': ci0, 'vg_ci': cif,
                'b_ts': ts0, 's1_ts': ts1, 'vg_ts': tsf,
                'b_sub': sub0, 'vg_sub': subf,
            })

        N = len(rows)
        st_s1 = paired_stats(rows, 'b_ex', 's1_ex')
        st_vg = paired_stats(rows, 'b_ex', 'vg_ex')
        st_s3 = paired_stats(rows, 's1_ex', 'vg_ex')
        st_ts = paired_stats(rows, 'b_ts', 'vg_ts')
        st_ci = paired_stats(rows, 'b_ci', 'vg_ci')
        base_calls_per_q = 2.0 if pipe in ('mtsql_selfcheck', 'cqr_rewrite', 'coe_edit', 'with_v8_ledger_rev') else 1.0
        avg_calls = base_calls_per_q + extra_calls / N

        ps = {
            'N': N,
            'base_exact': sum(r['b_ex'] for r in rows),
            'stage1_exact': sum(r['s1_ex'] for r in rows),
            'viewguard_exact': sum(r['vg_ex'] for r in rows),
            'base_testsuite': sum(r['b_ts'] for r in rows),
            'viewguard_testsuite': sum(r['vg_ts'] for r in rows),
            'base_col_ins': sum(r['b_ci'] for r in rows),
            'viewguard_col_ins': sum(r['vg_ci'] for r in rows),
            'avg_llm_calls': round(avg_calls, 3),
            'witness_trigger_rate_pct': round(100 * extra_calls / N, 2),
            'stage1_edits': s1_edits, 'stage3_edits': s3_edits, 'runtime_rejected': rt_rej,
            'base_tokens': base_tok, 'extra_witness_tokens': extra_tok, 'total_tokens': base_tok + extra_tok,
            'paired_stage1_vs_base': st_s1,
            'paired_stage3_vs_stage1': st_s3,
            'paired_viewguard_vs_base': st_vg,
            'paired_testsuite': st_ts,
            'paired_col_ins': st_ci,
            'per_witness_stage3': {k: {'flagged': wit_tot[k], 'fixes': wit_fix[k], 'regs': wit_reg[k]} for k in sorted(wit_tot)},
        }
        report['pipelines'][pipe] = ps
        print(f"\n[{pipe}] base={ps['base_exact']}/{N} ({100*ps['base_exact']/N:.1f}%) -> S1={ps['stage1_exact']} (+{st_s1['fixes']}:-{st_s1['regressions']}) -> Full_VG9={ps['viewguard_exact']}/{N} ({100*ps['viewguard_exact']/N:.1f}%, +{st_vg['fixes']}:-{st_vg['regressions']}, net={st_vg['net']:+d}, DBs={len(st_vg['gain_dbs'])}, p={st_vg['exact_McNemar_p']:.4g}, CI={st_vg['db_cluster_ci95_pct']})")
        print(f"    Stage3 delta: +{st_s3['fixes']}:-{st_s3['regressions']} | TestSuite: {ps['base_testsuite']}->{ps['viewguard_testsuite']} (+{st_ts['fixes']}:-{st_ts['regressions']}, p={st_ts['exact_McNemar_p']:.4g}) | ColIns: {ps['base_col_ins']}->{ps['viewguard_col_ins']} | avg_calls={avg_calls:.2f} (trig={ps['witness_trigger_rate_pct']:.1f}%) tot_tok={ps['total_tokens']}")
        if wit_tot:
            print("    Per-witness (flagged/fix/reg):", {k: (wit_tot[k], wit_fix[k], wit_reg[k]) for k in sorted(wit_tot)})

    for con in conns.values(): con.close()
    for cl in ts_conns.values():
        for tc in cl: tc.close()
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()
