"""P0-1 Mirror Ablation ("照妖镜") Scorer.

Scores on C1 (356) + C2 SParC Dev (781) + C3 CoSQL Dev (714) = 1,851 follow-ups x 4 pipelines (7,404 queries):
  - Base (sealed Qwen3.8-27B)
  - Control 1: Naive Exec+Empty Retry (single-turn exec-error or empty/NULL retry, NO prior view, NO witness, NO Stage 1)
  - Control 2: Stage 1 + Witness-Free Blind Retry on EXACT SAME 650 flagged subset (NO live-DB witnesses / sample rows)
  - Frozen ViewGuard V9 (Stage 1 + Live-DB Relational Witness Repair on exact same 650 flagged subset)

Computes exact EX, 3-DB Test-Suite, ColIns, Exact McNemar p-values for:
  - ViewGuard V9 vs Base
  - Naive Exec+Empty Retry vs Base
  - ViewGuard V9 vs Naive Exec+Empty Retry (paired head-to-head!)
  - ViewGuard V9 vs Witness-Free Blind Retry (paired causal witness-payload test on identical 650 subset!)
  - Per-witness causal breakdown (V9 fix/reg vs Blind Retry fix/reg on each witness code!)
  - Exact call & token accounting.
"""
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib, importlib.util, json, sys
from sqlglot import parse_one

R = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(R / 'research/guard_v8_20261127'))
sys.path.insert(0, str(R / 'research/guard_v4_confirmation_20261125'))
from eval_confirmation import col_ins_equal, build_perturbed_db_in_memory, paired_stats
from runtime import open_db, execute

spec = importlib.util.spec_from_file_location('old_row_matcher', R / 'research/archer_stress_20261125/score.py')
matcher = importlib.util.module_from_spec(spec); spec.loader.exec_module(matcher)

SPLITS = [
    ('c1', R / 'results/diagnostics/guard_v8_20261127/HELDOUT_CLEAN_360_INPUT.json',
     R / 'results/diagnostics/guard_v8_20261127/HELDOUT_CLEAN_360_REFERENCE_OFFLINE.json',
     R / 'results/raw/guard_v8_20261127/c1_qwen38_5pipes',
     R / 'results/diagnostics/guard_v9_20261127/C1_QWEN38_STAGE1.json'),
    ('c2', R / 'results/diagnostics/guard_v8_20261127/SPARC_DEV_781_INPUT.json',
     R / 'results/diagnostics/guard_v8_20261127/SPARC_DEV_781_REFERENCE_OFFLINE.json',
     R / 'results/raw/guard_v8_20261127/c2_qwen38_sparcdev781',
     R / 'results/diagnostics/guard_v9_20261127/C2_QWEN38_STAGE1.json'),
    ('c3', R / 'results/diagnostics/guard_v8_20261127/COSQL_DEV_INPUT.json',
     R / 'results/diagnostics/guard_v8_20261127/COSQL_DEV_REFERENCE_OFFLINE.json',
     R / 'results/raw/guard_v8_20261127/c3_qwen38_cosqldev714',
     R / 'results/diagnostics/guard_v9_20261127/C3_QWEN38_STAGE1.json'),
]
PIPES = ['one_shot', 'mtsql_selfcheck', 'cqr_rewrite', 'coe_edit']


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


def main():
    naive_map = load_sealed_map(R / 'results/raw/guard_v10_20261128/p01_naive_exec_empty_qwen38')
    blind_map = load_sealed_map(R / 'results/raw/guard_v10_20261128/p01_blind_same_subset_qwen38')
    vg9_map = load_sealed_map(R / 'results/raw/guard_v8_20261127/v9_confirm_all_qwen38')

    all_rows_by_pipe = defaultdict(list)
    split_reports = {}
    tok_acc = defaultdict(lambda: Counter())
    wit_compare = defaultdict(lambda: Counter())

    for split_name, inp_p, ref_p, base_dir, s1_p in SPLITS:
        task = json.loads(inp_p.read_text())
        ref_obj = json.loads(ref_p.read_text())
        refs = {r['question_id']: r['SQL'] for r in (ref_obj if isinstance(ref_obj, list) else ref_obj['records'])}
        stage1 = json.loads(s1_p.read_text())['stage1']

        base_preds = {}
        for p in base_dir.glob('worker*/*.json'):
            if p.name in ('LOAD.json', 'COMPLETE.json'):
                continue
            d = json.loads(p.read_text())
            base_preds[d['question_id']] = d['pipelines']

        conns = {db: open_db(R / m['relative_path']) for db, m in task['databases'].items()}
        ts_conns = defaultdict(list)
        for db, meta in task['databases'].items():
            p = R / meta['relative_path']
            for si in range(3):
                ts_conns[db].append(build_perturbed_db_in_memory(p, seed=271127 + si * 97 + sum(ord(ch) for ch in db)))

        ref_cache = {}
        for c in task['cases']:
            qid = c['question_id']; db = c['db_id']; rsql = refs[qid]
            robs = execute(conns[db], rsql)
            try:
                ordered = bool(parse_one(rsql, read='sqlite').args.get('order'))
            except Exception:
                ordered = False
            ts_refs = [execute(tc, rsql) for tc in ts_conns[db]]
            ref_cache[qid] = (bool(robs.get('submitted_answer')), robs.get('rows', []), ordered, ts_refs)

        split_rows = defaultdict(list)

        for pipe in PIPES:
            pkey = f'{split_name}__{pipe}'
            for c in task['cases']:
                qid = c['question_id']; db = c['db_id']; con = conns[db]
                valid, rr, ordered, ts_refs = ref_cache[qid]
                s1i = stage1[pipe][qid]
                sql_base = s1i['base_SQL']
                sql_s1 = s1i['stage1_SQL']

                # Base tokens
                pr = base_preds[qid][pipe]
                bt = pr.get('input_tokens', 0) + pr.get('output_tokens', 0) + pr.get('stage1', {}).get('input_tokens', 0) + pr.get('stage1', {}).get('output_tokens', 0)
                if pipe == 'mtsql_selfcheck' and 'one_shot' in base_preds[qid]:
                    bt += base_preds[qid]['one_shot'].get('input_tokens', 0) + base_preds[qid]['one_shot'].get('output_tokens', 0)
                tok_acc[pipe]['base_tok'] += bt

                # Control 1: Naive Exec+Empty Retry (from sql_base, atomic rollback)
                sql_naive = sql_base
                nrec = naive_map[pkey].get(qid)
                if nrec is not None:
                    tok_acc[pipe]['naive_calls'] += 1
                    tok_acc[pipe]['naive_extra_tok'] += nrec.get('input_tokens', 0) + nrec.get('output_tokens', 0)
                    cand_n = nrec['repaired_SQL']
                    if cand_n != sql_base and execute(con, cand_n).get('submitted_answer'):
                        sql_naive = cand_n

                # Control 2: Stage 1 + Blind Retry on EXACT SAME 650 subset
                sql_blind = sql_s1
                brec = blind_map[pkey].get(qid)
                if brec is not None:
                    tok_acc[pipe]['blind_calls'] += 1
                    tok_acc[pipe]['blind_extra_tok'] += brec.get('input_tokens', 0) + brec.get('output_tokens', 0)
                    cand_b = brec['repaired_SQL']
                    if cand_b != sql_s1 and execute(con, cand_b).get('submitted_answer'):
                        sql_blind = cand_b

                # ViewGuard V9 (frozen)
                sql_vg9 = sql_s1
                wrec = vg9_map[pkey].get(qid)
                if wrec is not None:
                    tok_acc[pipe]['vg9_calls'] += 1
                    tok_acc[pipe]['vg9_extra_tok'] += wrec.get('input_tokens', 0) + wrec.get('output_tokens', 0)
                    cand_w = wrec['repaired_SQL']
                    if cand_w != sql_s1 and execute(con, cand_w).get('submitted_answer'):
                        sql_vg9 = cand_w

                assert (brec is None) == (wrec is None), f'Subset mismatch {pkey} {qid}'

                cache_ev = {}
                def ev(sql_s):
                    if sql_s in cache_ev:
                        return cache_ev[sql_s]
                    ob = execute(con, sql_s)
                    sub = bool(ob.get('submitted_answer'))
                    ex = bool(valid and sub and matcher.rows_equal(ob.get('rows', []), rr, ordered))
                    ts = ex
                    if ts:
                        for tc, trob in zip(ts_conns[db], ts_refs):
                            if not trob.get('submitted_answer'):
                                continue
                            tob = execute(tc, sql_s)
                            if not (tob.get('submitted_answer') and matcher.rows_equal(tob.get('rows', []), trob.get('rows', []), ordered)):
                                ts = False; break
                    cache_ev[sql_s] = (ex, ts)
                    return ex, ts

                b_ex, b_ts = ev(sql_base)
                s1_ex, s1_ts = ev(sql_s1)
                n_ex, n_ts = ev(sql_naive)
                bl_ex, bl_ts = ev(sql_blind)
                vg_ex, vg_ts = ev(sql_vg9)

                if wrec is not None:
                    for wc in wrec['witness_codes']:
                        wit_compare[wc]['flagged'] += 1
                        if vg_ex and not s1_ex: wit_compare[wc]['vg9_fix'] += 1
                        if s1_ex and not vg_ex: wit_compare[wc]['vg9_reg'] += 1
                        if bl_ex and not s1_ex: wit_compare[wc]['blind_fix'] += 1
                        if s1_ex and not bl_ex: wit_compare[wc]['blind_reg'] += 1
                        if vg_ex and not bl_ex: wit_compare[wc]['vg9_beats_blind'] += 1
                        if bl_ex and not vg_ex: wit_compare[wc]['blind_beats_vg9'] += 1

                row = {
                    'qid': f'{split_name}_{qid}', 'db_id': db,
                    'b_ex': b_ex, 's1_ex': s1_ex, 'n_ex': n_ex, 'bl_ex': bl_ex, 'vg_ex': vg_ex,
                    'b_ts': b_ts, 'n_ts': n_ts, 'bl_ts': bl_ts, 'vg_ts': vg_ts,
                    'flagged_vg9': wrec is not None,
                    'flagged_naive': nrec is not None,
                }
                split_rows[pipe].append(row)
                all_rows_by_pipe[pipe].append(row)

        for con in conns.values(): con.close()
        for cl in ts_conns.values():
            for tc in cl: tc.close()

        split_reports[split_name] = {}
        for pipe in PIPES:
            rs = split_rows[pipe]
            N = len(rs)
            split_reports[split_name][pipe] = {
                'N': N,
                'base_ex': sum(r['b_ex'] for r in rs),
                'stage1_ex': sum(r['s1_ex'] for r in rs),
                'naive_exec_empty_ex': sum(r['n_ex'] for r in rs),
                'blind_same_subset_ex': sum(r['bl_ex'] for r in rs),
                'viewguard_v9_ex': sum(r['vg_ex'] for r in rs),
                'vg9_vs_naive': paired_stats(rs, 'n_ex', 'vg_ex'),
                'vg9_vs_blind': paired_stats(rs, 'bl_ex', 'vg_ex'),
                'naive_vs_base': paired_stats(rs, 'b_ex', 'n_ex'),
                'blind_vs_s1': paired_stats(rs, 's1_ex', 'bl_ex'),
                'vg9_vs_s1': paired_stats(rs, 's1_ex', 'vg_ex'),
            }

    # Pooled across all 1,851 follow-ups (and pooled across all 7,404 queries!)
    pooled = {}
    all_7404 = []
    for pipe in PIPES:
        rs = all_rows_by_pipe[pipe]
        all_7404.extend(rs)
        N = len(rs)
        ta = tok_acc[pipe]
        base_calls = 2.0 if pipe != 'one_shot' else 1.0
        pooled[pipe] = {
            'N': N,
            'base_ex': sum(r['b_ex'] for r in rs),
            'stage1_ex': sum(r['s1_ex'] for r in rs),
            'naive_exec_empty_ex': sum(r['n_ex'] for r in rs),
            'blind_same_subset_ex': sum(r['bl_ex'] for r in rs),
            'viewguard_v9_ex': sum(r['vg_ex'] for r in rs),
            'base_ts': sum(r['b_ts'] for r in rs),
            'naive_ts': sum(r['n_ts'] for r in rs),
            'blind_ts': sum(r['bl_ts'] for r in rs),
            'vg9_ts': sum(r['vg_ts'] for r in rs),
            'naive_calls': ta['naive_calls'],
            'blind_calls': ta['blind_calls'],
            'vg9_calls': ta['vg9_calls'],
            'avg_calls_naive': round(base_calls + ta['naive_calls'] / N, 3),
            'avg_calls_blind': round(base_calls + ta['blind_calls'] / N, 3),
            'avg_calls_vg9': round(base_calls + ta['vg9_calls'] / N, 3),
            'total_tokens_base': ta['base_tok'],
            'total_tokens_naive': ta['base_tok'] + ta['naive_extra_tok'],
            'total_tokens_blind': ta['base_tok'] + ta['blind_extra_tok'],
            'total_tokens_vg9': ta['base_tok'] + ta['vg9_extra_tok'],
            'naive_vs_base': paired_stats(rs, 'b_ex', 'n_ex'),
            'blind_vs_base': paired_stats(rs, 'b_ex', 'bl_ex'),
            'blind_vs_s1': paired_stats(rs, 's1_ex', 'bl_ex'),
            'vg9_vs_s1': paired_stats(rs, 's1_ex', 'vg_ex'),
            'vg9_vs_base': paired_stats(rs, 'b_ex', 'vg_ex'),
            'vg9_vs_naive': paired_stats(rs, 'n_ex', 'vg_ex'),
            'vg9_vs_blind': paired_stats(rs, 'bl_ex', 'vg_ex'),
            'vg9_vs_naive_ts': paired_stats(rs, 'n_ts', 'vg_ts'),
            'vg9_vs_blind_ts': paired_stats(rs, 'bl_ts', 'vg_ts'),
        }

    pooled_all_7404 = {
        'N': len(all_7404),
        'base_ex': sum(r['b_ex'] for r in all_7404),
        'stage1_ex': sum(r['s1_ex'] for r in all_7404),
        'naive_exec_empty_ex': sum(r['n_ex'] for r in all_7404),
        'blind_same_subset_ex': sum(r['bl_ex'] for r in all_7404),
        'viewguard_v9_ex': sum(r['vg_ex'] for r in all_7404),
        'naive_vs_base': paired_stats(all_7404, 'b_ex', 'n_ex'),
        'blind_vs_s1': paired_stats(all_7404, 's1_ex', 'bl_ex'),
        'vg9_vs_s1': paired_stats(all_7404, 's1_ex', 'vg_ex'),
        'vg9_vs_naive': paired_stats(all_7404, 'n_ex', 'vg_ex'),
        'vg9_vs_blind': paired_stats(all_7404, 'bl_ex', 'vg_ex'),
    }

    report = {
        'utc': datetime.now(timezone.utc).isoformat(),
        'role': 'P0-1 Mirror Ablation ("照妖镜"): Base vs Naive Exec+Empty Retry vs Witness-Free Blind Retry vs ViewGuard V9 (C1+C2+C3 = 1,851 follow-ups x 4 = 7,404 queries)',
        'pooled_1851_by_pipe': pooled,
        'pooled_all_7404': pooled_all_7404,
        'per_witness_causal_vg9_vs_blind': {k: dict(v) for k, v in sorted(wit_compare.items())},
        'per_split': split_reports,
    }
    out_p = R / 'results/diagnostics/guard_v10_20261128/SCORE_P01_MIRROR_ABLATION.json'
    out_p.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')

    print('=== P0-1 MIRROR ABLATION SUMMARY (POOLED C1+C2+C3, N=1,851 per pipeline) ===')
    for pipe in PIPES:
        p = pooled[pipe]
        print(f"[{pipe:15s}] Base={p['base_ex']} | S1={p['stage1_ex']} | NaiveRetry={p['naive_exec_empty_ex']} (calls={p['naive_calls']}) | S1+BlindRetry={p['blind_same_subset_ex']} (calls={p['blind_calls']}) | ViewGuardV9={p['viewguard_v9_ex']} (calls={p['vg9_calls']})")
        print(f"   VG9 vs Naive: net={p['vg9_vs_naive']['net']:+d} (+{p['vg9_vs_naive']['fixes']}:-{p['vg9_vs_naive']['regressions']}, p={p['vg9_vs_naive']['exact_McNemar_p']:.4g}) | VG9 vs Blind: net={p['vg9_vs_blind']['net']:+d} (+{p['vg9_vs_blind']['fixes']}:-{p['vg9_vs_blind']['regressions']}, p={p['vg9_vs_blind']['exact_McNemar_p']:.4g})")
    pa = pooled_all_7404
    print(f"\n[ALL 7,404 QUERIES] Base={pa['base_ex']} | S1={pa['stage1_ex']} | NaiveRetry={pa['naive_exec_empty_ex']} (+{pa['naive_vs_base']['fixes']}:-{pa['naive_vs_base']['regressions']}, net={pa['naive_vs_base']['net']:+d}) | S1+BlindRetry={pa['blind_same_subset_ex']} (S3={pa['blind_vs_s1']['net']:+d}) | ViewGuardV9={pa['viewguard_v9_ex']} (S3={pa['vg9_vs_s1']['net']:+d})")
    print(f"   ALL 7,404 VG9 vs Naive: net={pa['vg9_vs_naive']['net']:+d} (+{pa['vg9_vs_naive']['fixes']}:-{pa['vg9_vs_naive']['regressions']}, p={pa['vg9_vs_naive']['exact_McNemar_p']:.4g})")
    print(f"   ALL 7,404 VG9 vs Blind: net={pa['vg9_vs_blind']['net']:+d} (+{pa['vg9_vs_blind']['fixes']}:-{pa['vg9_vs_blind']['regressions']}, p={pa['vg9_vs_blind']['exact_McNemar_p']:.4g})")
    print('\n=== PER-WITNESS CAUSAL HEAD-TO-HEAD (VG9 vs BLIND RETRY ON IDENTICAL 650 CASES) ===')
    for wc, c in sorted(wit_compare.items()):
        print(f"  {wc:28s}: N={c['flagged']:3d} | VG9=+{c['vg9_fix']}:-{c['vg9_reg']} (net {c['vg9_fix']-c['vg9_reg']:+d}) | Blind=+{c['blind_fix']}:-{c['blind_reg']} (net {c['blind_fix']-c['blind_reg']:+d}) | H2H VG9>Blind={c['vg9_beats_blind']} vs Blind>VG9={c['blind_beats_vg9']}")


if __name__ == '__main__':
    main()
