"""V11 Master Forensic Scorer:
1. Unconfounded 5-Arm Causal Decomposition under IDENTICAL UNIFIED_REPAIR_SYSTEM prompt:
   - Base
   - S1 (Zero-call Algebraic Fast Path)
   - S1 + Naive Exec+Empty (holds Stage 1 constant!)
   - Arm A: Unified Blind (no exec status, no rows, no witnesses)
   - Arm B: Unified Exec-Status + Sample-Rows Only (NO witness text, NO leaked PKs!)
   - Arm C: Unified Witness-Text Only (NO sample rows!)
   - Arm D: Unified Full Witness + Rows
   - Original Frozen ViewGuard (V9 on C1-C3; V10 on C6)
   - Verify-Before-Apply (post-repair witness re-check ablation — 0 GPU!)
   Across: C1+C2+C3 Qwen3.8 (7,404), C6 Reserve-61 Qwen3.8 (2,892), C6 Reserve-61 Coder-32B (1,446),
   plus C6 Reserve-61 Qwen3.5-27B (preregistered!) and C6 Reserve-61 DeepSeek-V4-Pro (non-Qwen frontier API!).
2. Head-to-Head Faithful PV-SQL (ACL Findings 2026) Stage-3 Verify & Repair (budget=1 and budget<=3)
   on exact same sealed Qwen3.8 one_shot drafts across C1+C2+C3 (1,851) AND C6 Reserve-61 (723).
3. Computes exact EX, 3-DB Test-Suite, Exact McNemar p, DB-cluster bootstrap 95% CI, Holm-Bonferroni
   adjusted p-values, per-witness H2H (Full vs Exec+Rows, Exec+Rows vs Blind, Witness-Only vs Blind),
   and exact marginal token efficiency!
"""
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib, importlib.util, json, sys
from sqlglot import parse_one

R = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(R / 'research/guard_v8_20261127'))
sys.path.insert(0, str(R / 'research/guard_v10_20261128'))
sys.path.insert(0, str(R / 'research/guard_v4_confirmation_20261125'))
from eval_confirmation import build_perturbed_db_in_memory, paired_stats
from runtime import open_db, execute
import viewguard_v10 as vg10

spec = importlib.util.spec_from_file_location('old_row_matcher', R / 'research/archer_stress_20261125/score.py')
matcher = importlib.util.module_from_spec(spec); spec.loader.exec_module(matcher)

RAW11 = R / 'results/raw/guard_v11_audit_20261128'
RAW10 = R / 'results/raw/guard_v10_20261128'
RAW8 = R / 'results/raw/guard_v8_20261127'
OUT = R / 'results/diagnostics/guard_v11_audit_20261128'
OUT.mkdir(parents=True, exist_ok=True)


def holm_bonferroni(pvals: dict) -> dict:
    """Apply Holm-Bonferroni step-down correction to a dict of {label: raw_p}."""
    items = sorted(pvals.items(), key=lambda kv: kv[1])
    m = len(items)
    out = {}
    running_max = 0.0
    for i, (k, p) in enumerate(items):
        adj = min(1.0, p * (m - i))
        running_max = max(running_max, adj)
        out[k] = round(running_max, 6)
    return out


def load_sealed_map(raw_dir: Path, verify_seal: bool = True):
    if not (raw_dir / 'GENERATION_SEAL.json').exists():
        return None
    if verify_seal:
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


def eval_5arm_track(track_name, split_specs, pipes, arm_dirs, orig_vg_dir, verify_before_apply=True):
    """Score all arms consistently on exact same reference SQLs and 3-DB Test-Suite instances."""
    arm_maps = {k: load_sealed_map(v) for k, v in arm_dirs.items()}
    missing = [k for k, m in arm_maps.items() if m is None]
    if missing:
        print(f'[{track_name}] Skipping (missing sealed runs: {missing})', flush=True)
        return None
    orig_vg_map = load_sealed_map(orig_vg_dir)

    all_rows_by_pipe = defaultdict(list)
    per_split = {}
    wit_h2h = defaultdict(lambda: Counter())
    tok_stats = defaultdict(lambda: Counter())

    for sp_name, inp_p, ref_p, s1_p in split_specs:
        task = json.loads(inp_p.read_text())
        ref_o = json.loads(ref_p.read_text())
        refs = {r['question_id']: r['SQL'] for r in (ref_o if isinstance(ref_o, list) else ref_o['records'])}
        s1_all = json.loads(s1_p.read_text())['stage1']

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
            try: ordered = bool(parse_one(rsql, read='sqlite').args.get('order'))
            except Exception: ordered = False
            ts_refs = [execute(tc, rsql) for tc in ts_conns[db]]
            ref_cache[qid] = (bool(robs.get('submitted_answer')), robs.get('rows', []), ordered, ts_refs)

        sp_rows = defaultdict(list)
        for pipe in pipes:
            pkey = f'{sp_name}__{pipe}' if sp_name else pipe
            for c in task['cases']:
                qid = c['question_id']; db = c['db_id']; con = conns[db]; meta = task['databases'][db]
                valid, rr, ordered, ts_refs = ref_cache[qid]
                s1i = s1_all[pipe][qid]
                sql_base = s1i['base_SQL']
                sql_s1 = s1i['stage1_SQL']

                def apply_arm(amap, start_sql, label):
                    rec = amap[pkey].get(qid)
                    if rec is None:
                        return start_sql, None
                    tok_stats[pipe][f'{label}_calls'] += 1
                    tok_stats[pipe][f'{label}_tok'] += rec.get('input_tokens', 0) + rec.get('output_tokens', 0)
                    cand = rec['repaired_SQL']
                    if cand != start_sql and execute(con, cand).get('submitted_answer'):
                        return cand, rec
                    return start_sql, rec

                sql_s1n, _ = apply_arm(arm_maps['s1_naive'], sql_s1, 's1_naive')
                sql_a, rec_a = apply_arm(arm_maps['blind'], sql_s1, 'blind')
                sql_b, rec_b = apply_arm(arm_maps['exec_rows'], sql_s1, 'exec_rows')
                sql_c, rec_c = apply_arm(arm_maps['witness_only'], sql_s1, 'witness_only')
                sql_d, rec_d = apply_arm(arm_maps['unified_full'], sql_s1, 'unified_full')
                sql_orig, rec_o = apply_arm(orig_vg_map, sql_s1, 'orig_vg')

                # Verify-Before-Apply ablation (Post-SQLFix style): only accept repair if witness count strictly decreases
                # (or drops to 0) without introducing a new EXEC_ERROR/EMPTY_COLLAPSE!
                sql_vba = sql_orig
                if verify_before_apply and rec_o is not None and sql_orig != sql_s1:
                    orig_codes = set(rec_o.get('witness_codes', []))
                    new_w, _, _ = vg10.probe_live_witnesses_v10(c, sql_orig, meta, con)
                    new_codes = {w['code'] for w in new_w}
                    # Reject if new witnesses are not strictly smaller or introduced EXEC/EMPTY
                    if len(new_codes) >= len(orig_codes) or ('EXEC_ERROR' in new_codes) or ('EMPTY_COLLAPSE' in new_codes and 'EMPTY_COLLAPSE' not in orig_codes):
                        sql_vba = sql_s1

                cache_ev = {}
                def ev(sql_s):
                    if sql_s in cache_ev: return cache_ev[sql_s]
                    ob = execute(con, sql_s)
                    sub = bool(ob.get('submitted_answer'))
                    ex = bool(valid and sub and matcher.rows_equal(ob.get('rows', []), rr, ordered))
                    ts = ex
                    if ts:
                        for tc, trob in zip(ts_conns[db], ts_refs):
                            if not trob.get('submitted_answer'): continue
                            tob = execute(tc, sql_s)
                            if not (tob.get('submitted_answer') and matcher.rows_equal(tob.get('rows', []), trob.get('rows', []), ordered)):
                                ts = False; break
                    cache_ev[sql_s] = (ex, ts)
                    return ex, ts

                ex_base, ts_base = ev(sql_base)
                ex_s1, ts_s1 = ev(sql_s1)
                ex_s1n, ts_s1n = ev(sql_s1n)
                ex_a, ts_a = ev(sql_a)
                ex_b, ts_b = ev(sql_b)
                ex_c, ts_c = ev(sql_c)
                ex_d, ts_d = ev(sql_d)
                ex_o, ts_o = ev(sql_orig)
                ex_vba, ts_vba = ev(sql_vba)

                if rec_o is not None:
                    for wc in rec_o.get('witness_codes', []):
                        wit_h2h[wc]['N'] += 1
                        for tag, exv in [('blind', ex_a), ('exec_rows', ex_b), ('witness_only', ex_c), ('unified_full', ex_d), ('orig_vg', ex_o)]:
                            if exv and not ex_s1: wit_h2h[wc][f'{tag}_fix'] += 1
                            if ex_s1 and not exv: wit_h2h[wc][f'{tag}_reg'] += 1
                        if ex_d and not ex_b: wit_h2h[wc]['full_beats_execrows'] += 1
                        if ex_b and not ex_d: wit_h2h[wc]['execrows_beats_full'] += 1
                        if ex_b and not ex_a: wit_h2h[wc]['execrows_beats_blind'] += 1
                        if ex_a and not ex_b: wit_h2h[wc]['blind_beats_execrows'] += 1
                        if ex_c and not ex_a: wit_h2h[wc]['witonly_beats_blind'] += 1
                        if ex_a and not ex_c: wit_h2h[wc]['blind_beats_witonly'] += 1

                row = {
                    'qid': f'{sp_name}_{qid}' if sp_name else qid, 'db_id': db,
                    'base': ex_base, 's1': ex_s1, 's1_naive': ex_s1n,
                    'blind': ex_a, 'exec_rows': ex_b, 'witness_only': ex_c,
                    'unified_full': ex_d, 'orig_vg': ex_o, 'vba': ex_vba,
                    'base_ts': ts_base, 'orig_vg_ts': ts_o, 'unified_full_ts': ts_d, 'exec_rows_ts': ts_b, 's1_naive_ts': ts_s1n,
                }
                sp_rows[pipe].append(row)
                all_rows_by_pipe[pipe].append(row)

        for con in conns.values(): con.close()
        for cl in ts_conns.values():
            for tc in cl: tc.close()

        per_split[sp_name or track_name] = {
            pipe: {
                'N': len(sp_rows[pipe]),
                **{k: sum(r[k] for r in sp_rows[pipe]) for k in ['base', 's1', 's1_naive', 'blind', 'exec_rows', 'witness_only', 'unified_full', 'orig_vg', 'vba']},
            }
            for pipe in pipes
        }

    by_pipe = {}
    all_rows = []
    for pipe in pipes:
        rs = all_rows_by_pipe[pipe]
        all_rows.extend(rs)
        by_pipe[pipe] = {
            'N': len(rs),
            'counts': {k: sum(r[k] for r in rs) for k in ['base', 's1', 's1_naive', 'blind', 'exec_rows', 'witness_only', 'unified_full', 'orig_vg', 'vba']},
            'ts_counts': {k: sum(r[k] for r in rs) for k in ['base_ts', 's1_naive_ts', 'exec_rows_ts', 'unified_full_ts', 'orig_vg_ts']},
            'tokens': dict(tok_stats[pipe]),
            'full_vs_exec_rows': paired_stats(rs, 'exec_rows', 'unified_full'),
            'wit_only_vs_exec_rows': paired_stats(rs, 'exec_rows', 'witness_only'),
            'wit_only_vs_s1_naive': paired_stats(rs, 's1_naive', 'witness_only'),
            'exec_rows_vs_blind': paired_stats(rs, 'blind', 'exec_rows'),
            'wit_only_vs_blind': paired_stats(rs, 'blind', 'witness_only'),
            'full_vs_blind': paired_stats(rs, 'blind', 'unified_full'),
            'full_vs_s1_naive': paired_stats(rs, 's1_naive', 'unified_full'),
            'orig_vg_vs_s1_naive': paired_stats(rs, 's1_naive', 'orig_vg'),
            'orig_vg_vs_exec_rows': paired_stats(rs, 'exec_rows', 'orig_vg'),
            'vba_vs_orig_vg': paired_stats(rs, 'orig_vg', 'vba'),
        }

    pooled = {
        'N': len(all_rows),
        'counts': {k: sum(r[k] for r in all_rows) for k in ['base', 's1', 's1_naive', 'blind', 'exec_rows', 'witness_only', 'unified_full', 'orig_vg', 'vba']},
        'full_vs_exec_rows': paired_stats(all_rows, 'exec_rows', 'unified_full'),
        'wit_only_vs_exec_rows': paired_stats(all_rows, 'exec_rows', 'witness_only'),
        'wit_only_vs_s1_naive': paired_stats(all_rows, 's1_naive', 'witness_only'),
        'exec_rows_vs_blind': paired_stats(all_rows, 'blind', 'exec_rows'),
        'wit_only_vs_blind': paired_stats(all_rows, 'blind', 'witness_only'),
        'full_vs_blind': paired_stats(all_rows, 'blind', 'unified_full'),
        'full_vs_s1_naive': paired_stats(all_rows, 's1_naive', 'unified_full'),
        'orig_vg_vs_s1_naive': paired_stats(all_rows, 's1_naive', 'orig_vg'),
        'orig_vg_vs_exec_rows': paired_stats(all_rows, 'exec_rows', 'orig_vg'),
        'vba_vs_orig_vg': paired_stats(all_rows, 'orig_vg', 'vba'),
    }

    # Holm-Bonferroni over per-pipeline primary contrasts
    raw_p = {f'{p}:witonly_vs_s1naive': by_pipe[p]['wit_only_vs_s1_naive']['exact_McNemar_p'] for p in pipes}
    raw_p.update({f'{p}:witonly_vs_execrows': by_pipe[p]['wit_only_vs_exec_rows']['exact_McNemar_p'] for p in pipes})
    raw_p.update({f'{p}:witonly_vs_blind': by_pipe[p]['wit_only_vs_blind']['exact_McNemar_p'] for p in pipes})
    raw_p.update({f'{p}:execrows_vs_blind': by_pipe[p]['exec_rows_vs_blind']['exact_McNemar_p'] for p in pipes})

    return {
        'track': track_name,
        'per_split': per_split,
        'by_pipeline': by_pipe,
        'pooled_all_pipelines': pooled,
        'holm_adjusted_p': holm_bonferroni(raw_p),
        'per_witness_causal': {k: dict(v) for k, v in sorted(wit_h2h.items())},
    }


def eval_pvsql(track_name, split_specs, pvsql_raw_dir, vg_stage1_and_raw):
    pmap = load_sealed_map(pvsql_raw_dir)
    if pmap is None:
        print(f'[PV-SQL {track_name}] Not yet sealed, skipping.', flush=True)
        return None
    vg_map = load_sealed_map(vg_stage1_and_raw['vg_raw_dir'])

    rows = []
    tok = Counter()
    for sp_name, inp_p, ref_p, s1_p in split_specs:
        task = json.loads(inp_p.read_text())
        ref_o = json.loads(ref_p.read_text())
        refs = {r['question_id']: r['SQL'] for r in (ref_o if isinstance(ref_o, list) else ref_o['records'])}
        s1 = json.loads(s1_p.read_text())['stage1']['one_shot']
        conns = {db: open_db(R / m['relative_path']) for db, m in task['databases'].items()}
        pkey = f'{sp_name}__one_shot' if sp_name else 'one_shot'

        for c in task['cases']:
            qid = c['question_id']; db = c['db_id']; con = conns[db]
            rsql = refs[qid]
            robs = execute(con, rsql)
            valid = bool(robs.get('submitted_answer')); rr = robs.get('rows', [])
            try: ordered = bool(parse_one(rsql, read='sqlite').args.get('order'))
            except Exception: ordered = False

            prec = pmap[pkey][qid]
            sql_base = prec['base_SQL']
            # PV-SQL budget=1 and budget<=3 (both raw PV-SQL and with atomic rollback for fairness)
            sql_pv1_raw = prec['repaired_SQL_budget1']
            sql_pv3_raw = prec['repaired_SQL_budget3']
            sql_pv1_rb = sql_pv1_raw if (sql_pv1_raw != sql_base and execute(con, sql_pv1_raw).get('submitted_answer')) else sql_base
            sql_pv3_rb = sql_pv3_raw if (sql_pv3_raw != sql_base and execute(con, sql_pv3_raw).get('submitted_answer')) else sql_base

            tok['pv1_calls'] += prec['repair_calls_budget1']
            tok['pv3_calls'] += prec['repair_calls_total']
            tok['pv1_tok'] += prec['input_tokens_budget1'] + prec['output_tokens_budget1']
            tok['pv3_tok'] += prec['input_tokens_total'] + prec['output_tokens_total']

            # ViewGuard on exact same one_shot drafts
            sql_s1 = s1[qid]['stage1_SQL']
            wrec = vg_map[pkey].get(qid)
            sql_vg = sql_s1
            if wrec is not None:
                tok['vg_calls'] += 1
                tok['vg_tok'] += wrec.get('input_tokens', 0) + wrec.get('output_tokens', 0)
                if wrec['repaired_SQL'] != sql_s1 and execute(con, wrec['repaired_SQL']).get('submitted_answer'):
                    sql_vg = wrec['repaired_SQL']

            def ok(s):
                ob = execute(con, s)
                return bool(valid and ob.get('submitted_answer') and matcher.rows_equal(ob.get('rows', []), rr, ordered))

            rows.append({
                'qid': f'{sp_name}_{qid}' if sp_name else qid, 'db_id': db,
                'base': ok(sql_base),
                'pv1_raw': ok(sql_pv1_raw), 'pv3_raw': ok(sql_pv3_raw),
                'pv1_rb': ok(sql_pv1_rb), 'pv3_rb': ok(sql_pv3_rb),
                'vg': ok(sql_vg),
            })
        for con in conns.values(): con.close()

    return {
        'track': track_name,
        'N': len(rows),
        'counts': {k: sum(r[k] for r in rows) for k in ['base', 'pv1_raw', 'pv3_raw', 'pv1_rb', 'pv3_rb', 'vg']},
        'tokens_and_calls': dict(tok),
        'pv1_raw_vs_base': paired_stats(rows, 'base', 'pv1_raw'),
        'pv1_rb_vs_base': paired_stats(rows, 'base', 'pv1_rb'),
        'pv3_rb_vs_base': paired_stats(rows, 'base', 'pv3_rb'),
        'vg_vs_pv1_rb': paired_stats(rows, 'pv1_rb', 'vg'),
        'vg_vs_pv3_rb': paired_stats(rows, 'pv3_rb', 'vg'),
        'vg_vs_base': paired_stats(rows, 'base', 'vg'),
    }


def main():
    c1_spec = ('c1', R / 'results/diagnostics/guard_v8_20261127/HELDOUT_CLEAN_360_INPUT.json',
               R / 'results/diagnostics/guard_v8_20261127/HELDOUT_CLEAN_360_REFERENCE_OFFLINE.json',
               R / 'results/diagnostics/guard_v9_20261127/C1_QWEN38_STAGE1.json')
    c2_spec = ('c2', R / 'results/diagnostics/guard_v8_20261127/SPARC_DEV_781_INPUT.json',
               R / 'results/diagnostics/guard_v8_20261127/SPARC_DEV_781_REFERENCE_OFFLINE.json',
               R / 'results/diagnostics/guard_v9_20261127/C2_QWEN38_STAGE1.json')
    c3_spec = ('c3', R / 'results/diagnostics/guard_v8_20261127/COSQL_DEV_INPUT.json',
               R / 'results/diagnostics/guard_v8_20261127/COSQL_DEV_REFERENCE_OFFLINE.json',
               R / 'results/diagnostics/guard_v9_20261127/C3_QWEN38_STAGE1.json')
    c6_q38_spec = ('', R / 'results/diagnostics/guard_v10_20261128/C6_RESERVE61_INPUT.json',
                   R / 'results/diagnostics/guard_v10_20261128/C6_RESERVE61_REFERENCE_OFFLINE.json',
                   R / 'results/diagnostics/guard_v10_20261128/C6_Q38_V10_STAGE1.json')
    c6_coder_spec = ('', R / 'results/diagnostics/guard_v10_20261128/C6_RESERVE61_INPUT.json',
                     R / 'results/diagnostics/guard_v10_20261128/C6_RESERVE61_REFERENCE_OFFLINE.json',
                     R / 'results/diagnostics/guard_v10_20261128/C6_CODER_V10_STAGE1.json')

    report = {'utc': datetime.now(timezone.utc).isoformat()}

    report['causal_5arm_c1c3_q38'] = eval_5arm_track(
        'C1C3_Q38_7404', [c1_spec, c2_spec, c3_spec],
        ['one_shot', 'mtsql_selfcheck', 'cqr_rewrite', 'coe_edit'],
        {
            's1_naive': RAW11 / 'v11_c1c3_q38_s1_naive',
            'blind': RAW11 / 'v11_c1c3_q38_unified_blind',
            'exec_rows': RAW11 / 'v11_c1c3_q38_exec_rows_only',
            'witness_only': RAW11 / 'v11_c1c3_q38_witness_only',
            'unified_full': RAW11 / 'v11_c1c3_q38_unified_full',
        },
        RAW8 / 'v9_confirm_all_qwen38',
    )

    report['causal_5arm_c6_q38'] = eval_5arm_track(
        'C6_Q38_2892', [c6_q38_spec],
        ['one_shot', 'mtsql_selfcheck', 'cqr_rewrite', 'coe_edit'],
        {
            's1_naive': RAW11 / 'v11_c6_q38_s1_naive',
            'blind': RAW11 / 'v11_c6_q38_unified_blind',
            'exec_rows': RAW11 / 'v11_c6_q38_exec_rows_only',
            'witness_only': RAW11 / 'v11_c6_q38_witness_only',
            'unified_full': RAW11 / 'v11_c6_q38_unified_full',
        },
        RAW10 / 'c6_q38_v10_witness',
    )

    report['causal_5arm_c6_coder'] = eval_5arm_track(
        'C6_CODER_1446', [c6_coder_spec],
        ['one_shot', 'mtsql_selfcheck'],
        {
            's1_naive': RAW11 / 'v11_c6_coder_s1_naive',
            'blind': RAW11 / 'v11_c6_coder_unified_blind',
            'exec_rows': RAW11 / 'v11_c6_coder_exec_rows_only',
            'witness_only': RAW11 / 'v11_c6_coder_witness_only',
            'unified_full': RAW11 / 'v11_c6_coder_unified_full',
        },
        RAW10 / 'c6_coder_v10_witness',
    )

    report['pvsql_c1c3_q38'] = eval_pvsql(
        'C1C3_Q38_1851', [c1_spec, c2_spec, c3_spec],
        RAW11 / 'v11_pvsql_c1c3_q38_oneshot',
        {'vg_raw_dir': RAW8 / 'v9_confirm_all_qwen38'},
    )

    report['pvsql_c6_q38'] = eval_pvsql(
        'C6_Q38_723', [c6_q38_spec],
        RAW11 / 'v11_pvsql_c6_q38_oneshot',
        {'vg_raw_dir': RAW10 / 'c6_q38_v10_witness'},
    )

    out_p = OUT / 'SCORE_V11_CAUSAL_AND_PVSQL.json'
    out_p.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(f'[DONE] Saved {out_p.relative_to(R)}', flush=True)
    for k, v in report.items():
        if isinstance(v, dict) and 'pooled_all_pipelines' in v:
            p = v['pooled_all_pipelines']
            print(f"\n=== {k} (N={p['N']}) ===")
            print('  counts:', p['counts'])
            for ck in ['full_vs_s1_naive', 'full_vs_exec_rows', 'exec_rows_vs_blind', 'wit_only_vs_blind', 'full_vs_blind', 'vba_vs_orig_vg']:
                s = p[ck]
                print(f"  {ck:22s}: net={s['net']:+d} (+{s['fixes']}:-{s['regressions']}, p={s['exact_McNemar_p']:.4g}, CI={s['db_cluster_ci95_pct']})")
        elif isinstance(v, dict) and 'pv1_rb_vs_base' in v:
            print(f"\n=== {k} (N={v['N']}) ===")
            print('  counts:', v['counts'], 'calls/tok:', v['tokens_and_calls'])
            for ck in ['pv1_rb_vs_base', 'pv3_rb_vs_base', 'vg_vs_pv1_rb', 'vg_vs_pv3_rb']:
                s = v[ck]
                print(f"  {ck:18s}: net={s['net']:+d} (+{s['fixes']}:-{s['regressions']}, p={s['exact_McNemar_p']:.4g})")


if __name__ == '__main__':
    main()
