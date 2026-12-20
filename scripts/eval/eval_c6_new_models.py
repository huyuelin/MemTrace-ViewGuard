"""Score newly completed C6 Reserve-61 models:
  1. Preregistered Qwen3.5-27B (node14 A800): Base, S1, Naive, S1+Naive, Blind, Exec+Rows, Witness-Only, Unified-Full, V9, V10
  2. Non-Qwen Frontier DeepSeek-V4-Pro (Tokenhub API): Base, S1, S1+Naive, Blind, Exec+Rows, V10
Computes Exact EX, 3-DB Test-Suite, Exact McNemar p, DB-cluster bootstrap 95% CI, and objective AST Intent-Drift FER!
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
import stratify_intent_drift as sid

spec = importlib.util.spec_from_file_location('old_row_matcher', R / 'research/archer_stress_20261125/score.py')
matcher = importlib.util.module_from_spec(spec); spec.loader.exec_module(matcher)

RAW11 = R / 'results/raw/guard_v11_audit_20261128'
RAW10 = R / 'results/raw/guard_v10_20261128'
D11 = R / 'results/diagnostics/guard_v11_audit_20261128'


def load_sealed_map(raw_dir: Path):
    if not (raw_dir / 'GENERATION_SEAL.json').exists():
        return None
    seal = json.loads((raw_dir / 'GENERATION_SEAL.json').read_text())
    for rel, h in seal['sha256'].items():
        assert hashlib.sha256((R / rel).read_bytes()).hexdigest() == h, rel
    out = defaultdict(dict)
    for p in raw_dir.glob('worker*/*.json'):
        if p.name in ('LOAD.json', 'COMPLETE.json'): continue
        d = json.loads(p.read_text())
        out[d['pipeline']][d['question_id']] = d
    return out


def load_base_tokens(base_dir: Path):
    tok = defaultdict(lambda: Counter())
    for p in base_dir.glob('worker*/*.json'):
        if p.name in ('LOAD.json', 'COMPLETE.json'): continue
        d = json.loads(p.read_text())
        ps = d['pipelines']
        for pipe, pr in ps.items():
            t = pr.get('input_tokens', 0) + pr.get('output_tokens', 0)
            if pipe == 'mtsql_selfcheck' and 'one_shot' in ps:
                t += ps['one_shot'].get('input_tokens', 0) + ps['one_shot'].get('output_tokens', 0)
            tok[pipe]['base_tok'] += t
    return tok


def score_model_c6(tag, base_dir, s1_v10_p, s1_v9_p, arm_dirs):
    if not (base_dir / 'GENERATION_SEAL.json').exists():
        print(f'[{tag}] Base not sealed yet, skipping.', flush=True)
        return None
    arm_maps = {k: load_sealed_map(v) for k, v in arm_dirs.items() if v is not None}
    if any(m is None for m in arm_maps.values()):
        miss = [k for k, m in arm_maps.items() if m is None]
        print(f'[{tag}] Missing arms {miss}, skipping.', flush=True)
        return None

    task = json.loads((R / 'results/diagnostics/guard_v10_20261128/C6_RESERVE61_INPUT.json').read_text())
    ref_o = json.loads((R / 'results/diagnostics/guard_v10_20261128/C6_RESERVE61_REFERENCE_OFFLINE.json').read_text())
    refs = {r['question_id']: r['SQL'] for r in (ref_o if isinstance(ref_o, list) else ref_o['records'])}
    s1_10 = json.loads(s1_v10_p.read_text())['stage1']
    s1_9 = json.loads(s1_v9_p.read_text())['stage1'] if s1_v9_p and s1_v9_p.exists() else None
    base_toks = load_base_tokens(base_dir)

    conns = {db: open_db(R / m['relative_path']) for db, m in task['databases'].items()}
    ts_conns = defaultdict(list)
    for db, meta in task['databases'].items():
        p = R / meta['relative_path']
        for si in range(3):
            ts_conns[db].append(build_perturbed_db_in_memory(p, seed=271127 + si * 97 + sum(ord(ch) for ch in db)))

    ref_cache = {}
    drift_reg = {}
    for c in task['cases']:
        qid = c['question_id']; db = c['db_id']; rsql = refs[qid]
        robs = execute(conns[db], rsql)
        try: ordered = bool(parse_one(rsql, read='sqlite').args.get('order'))
        except Exception: ordered = False
        ts_refs = [execute(tc, rsql) for tc in ts_conns[db]]
        ref_cache[qid] = (bool(robs.get('submitted_answer')), robs.get('rows', []), ordered, ts_refs)
        drift_reg[qid] = sid.classify_gt_transition(c['old_SQL'], rsql, task['databases'][db])

    pipes = ['one_shot', 'mtsql_selfcheck']
    by_pipe = {}
    all_rows = []
    wit_stats = defaultdict(lambda: Counter())
    drift_stats = defaultdict(lambda: Counter())

    for pipe in pipes:
        rows = []
        extra_tok = Counter()
        calls = Counter()
        for c in task['cases']:
            qid = c['question_id']; db = c['db_id']; con = conns[db]
            valid, rr, ordered, ts_refs = ref_cache[qid]
            s1i = s1_10[pipe][qid]
            sql_base = s1i['base_SQL']
            sql_s1 = s1i['stage1_SQL']
            sql_s1_9 = s1_9[pipe][qid]['stage1_SQL'] if s1_9 else sql_s1

            def apply(amap, start_sql, label):
                if amap is None: return start_sql, None
                rec = amap[pipe].get(qid)
                if rec is None: return start_sql, None
                calls[label] += 1
                extra_tok[label] += rec.get('input_tokens', 0) + rec.get('output_tokens', 0)
                cand = rec['repaired_SQL']
                if cand != start_sql and execute(con, cand).get('submitted_answer'):
                    return cand, rec
                return start_sql, rec

            sqls = {'base': sql_base, 's1': sql_s1}
            recs = {}
            for ak, amap in arm_maps.items():
                st_sql = sql_base if ak == 'naive' else (sql_s1_9 if ak == 'v9' else sql_s1)
                sqls[ak], recs[ak] = apply(amap, st_sql, ak)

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

            row = {'qid': qid, 'db_id': db}
            for k, s in sqls.items():
                ex, ts = ev(s)
                row[k] = ex; row[k + '_ts'] = ts
            rows.append(row)
            all_rows.append(row)

            if 'v10' in recs and recs['v10'] is not None:
                for wc in recs['v10'].get('witness_codes', []):
                    wit_stats[wc]['N'] += 1
                    if row['v10'] and not row['s1']: wit_stats[wc]['fix'] += 1
                    if row['s1'] and not row['v10']: wit_stats[wc]['reg'] += 1
            if pipe == 'one_shot' and 'v10' in row:
                rg = drift_reg[qid]
                drift_stats[rg]['N'] += 1
                if row['v10'] and not row['base']: drift_stats[rg]['fix'] += 1
                if row['base'] and not row['v10']: drift_stats[rg]['reg'] += 1

        N = len(rows)
        base_calls = 1.0 if pipe == 'one_shot' else 2.0
        entry = {
            'N': N,
            'counts': {k: sum(r[k] for r in rows) for k in sqls.keys()},
            'ts_counts': {k: sum(r[k + '_ts'] for r in rows) for k in sqls.keys()},
            'base_tok': base_toks[pipe]['base_tok'],
            'extra_tok': dict(extra_tok),
            'calls': dict(calls),
            'avg_calls_v10': round(base_calls + calls.get('v10', 0) / N, 3),
            'v10_vs_base': paired_stats(rows, 'base', 'v10'),
        }
        for other in ['naive', 's1_naive', 'blind', 'exec_rows', 'v9']:
            if other in sqls:
                entry[f'v10_vs_{other}'] = paired_stats(rows, other, 'v10')
        if 'unified_full' in sqls and 'exec_rows' in sqls:
            entry['full_vs_exec_rows'] = paired_stats(rows, 'exec_rows', 'unified_full')
            entry['exec_rows_vs_blind'] = paired_stats(rows, 'blind', 'exec_rows')
        if 'witness_only' in sqls and 'exec_rows' in sqls:
            entry['wit_only_vs_exec_rows'] = paired_stats(rows, 'exec_rows', 'witness_only')
            entry['wit_only_vs_blind'] = paired_stats(rows, 'blind', 'witness_only')
            if 's1_naive' in sqls:
                entry['wit_only_vs_s1_naive'] = paired_stats(rows, 's1_naive', 'witness_only')
        by_pipe[pipe] = entry

    for con in conns.values(): con.close()
    for cl in ts_conns.values():
        for tc in cl: tc.close()

    return {
        'tag': tag,
        'by_pipeline': by_pipe,
        'per_witness_v10': {k: dict(v) for k, v in sorted(wit_stats.items())},
        'one_shot_intent_drift': {k: dict(v) for k, v in sorted(drift_stats.items())},
    }


def main():
    rep = {'utc': datetime.now(timezone.utc).isoformat()}
    rep['c6_qwen35_27b_prereg'] = score_model_c6(
        'Qwen3.5-27B (C6 Preregistered)',
        RAW10 / 'c6_reserve61_qwen35',
        D11 / 'C6_Q35_V10_STAGE1.json',
        D11 / 'C6_Q35_V9_STAGE1.json',
        {
            'v9': RAW11 / 'c6_q35_v9_witness',
            'v10': RAW11 / 'c6_q35_v10_witness',
            'naive': RAW11 / 'c6_q35_naive',
            's1_naive': RAW11 / 'c6_q35_s1_naive',
            'blind': RAW11 / 'c6_q35_unified_blind',
            'exec_rows': RAW11 / 'c6_q35_exec_rows_only',
            'witness_only': RAW11 / 'c6_q35_witness_only',
            'unified_full': RAW11 / 'c6_q35_unified_full',
        },
    )
    rep['c6_deepseek_v4_pro'] = score_model_c6(
        'DeepSeek-V4-Pro (C6 Non-Qwen Frontier)',
        RAW11 / 'c6_reserve61_deepseek_v4_pro',
        D11 / 'C6_DEEPSEEK_V4_PRO_V10_STAGE1.json',
        None,
        {
            'v10': RAW11 / 'c6_deepseek_v4_pro_v10_witness',
            's1_naive': RAW11 / 'c6_deepseek_v4_pro_s1_naive',
            'blind': RAW11 / 'c6_deepseek_v4_pro_unified_blind',
            'exec_rows': RAW11 / 'c6_deepseek_v4_pro_exec_rows_only',
        },
    )
    out_p = D11 / 'SCORE_V11_C6_NEW_MODELS.json'
    out_p.write_text(json.dumps(rep, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({k: (None if v is None else {p: v['by_pipeline'][p]['counts'] for p in v['by_pipeline']}) for k, v in rep.items() if k != 'utc'}, indent=2))


if __name__ == '__main__':
    main()
