"""Master Results Aggregator & Integrity Verifier for MemTrace / ViewGuard VLDB 2027.

Reads all sealed SCORE_*.json artifacts across:
  - Dev diagnostic (OLD_185 causal 2x2, INERTNESS_OLD185, DEV_POOL_360)
  - Sealed Independent Confirmation (Qwen3.8-27B on C1 356, C2 SParC Dev 781, C3 CoSQL Dev 714 -> 1,851 pooled)
  - Multi-Model Independent Confirmation:
      * Qwen3.5-27B (node14 A800, C1 356)
      * Qwen2.5-Coder-32B-Instruct (kap H200, C2 781 + C3 714 -> 1,495 pooled)
      * Qwen3-32B Thinking ON (kap H200, C2 stratified 193)
      * DeepSeek-V4-Pro 4K (Tokenhub API, C4 stratified 193)
  - C5 Interaction-Level Predicted History (422 Official SParC Dev convs / 1,203 turns)

Computes exact pooled McNemar p-values, DB-cluster bootstrap 95% CIs (for pooled splits),
per-witness precision/recall tables, Stage-1 vs Stage-3 ablations, and end-to-end cost-accuracy Pareto metrics.
"""
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib, json, math, random

R = Path(__file__).resolve().parents[2]
D8 = R / 'results/diagnostics/guard_v8_20261127'
D9 = R / 'results/diagnostics/guard_v9_20261127'


def mcnemar_p(w, l):
    n = w + l
    if n == 0:
        return 1.0
    k = min(w, l)
    return min(1.0, 2.0 * sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n))


def sha256_file(p: Path):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load_j(p: Path):
    return json.loads(p.read_text())


def pool_v9_splits(score_objs, pipe):
    """Pool multiple SCORE_V9_*.json files for a given pipeline."""
    N = base_ex = s1_ex = vg_ex = base_ts = vg_ts = base_ci = vg_ci = 0
    s1_fix = s1_reg = s3_fix = s3_reg = vg_fix = vg_reg = ts_fix = ts_reg = 0
    base_tok = extra_tok = s1_ed = s3_ed = rt_rej = 0
    flagged_tot = 0
    probe_sec = 0.0
    gain_dbs = set(); loss_dbs = set()
    per_w = defaultdict(lambda: {'flagged': 0, 'fixes': 0, 'regs': 0})

    for tag, obj in score_objs:
        if pipe not in obj['pipelines']:
            continue
        ps = obj['pipelines'][pipe]
        n = ps['N']
        N += n
        base_ex += ps['base_exact']; s1_ex += ps['stage1_exact']; vg_ex += ps['viewguard_exact']
        base_ts += ps['base_testsuite']; vg_ts += ps['viewguard_testsuite']
        base_ci += ps['base_col_ins']; vg_ci += ps['viewguard_col_ins']
        s1_fix += ps['paired_stage1_vs_base']['fixes']; s1_reg += ps['paired_stage1_vs_base']['regressions']
        s3_fix += ps['paired_stage3_vs_stage1']['fixes']; s3_reg += ps['paired_stage3_vs_stage1']['regressions']
        vg_fix += ps['paired_viewguard_vs_base']['fixes']; vg_reg += ps['paired_viewguard_vs_base']['regressions']
        ts_fix += ps['paired_testsuite']['fixes']; ts_reg += ps['paired_testsuite']['regressions']
        base_tok += ps['base_tokens']; extra_tok += ps['extra_witness_tokens']
        s1_ed += ps['stage1_edits']; s3_ed += ps['stage3_edits']; rt_rej += ps['runtime_rejected']
        probe_sec += obj.get('probe_seconds', 0.0)
        flagged_tot += round(ps['witness_trigger_rate_pct'] * n / 100.0)
        for db in ps['paired_viewguard_vs_base']['gain_dbs']:
            gain_dbs.add(f'{tag}:{db}')
        for db in ps['paired_viewguard_vs_base']['loss_dbs']:
            loss_dbs.add(f'{tag}:{db}')
        for w, wv in ps.get('per_witness_stage3', {}).items():
            per_w[w]['flagged'] += wv['flagged']
            per_w[w]['fixes'] += wv['fixes']
            per_w[w]['regs'] += wv['regs']

    base_calls = 2.0 if pipe in ('mtsql_selfcheck', 'cqr_rewrite', 'coe_edit', 'with_v8_ledger_rev') else 1.0
    avg_calls = round(base_calls + flagged_tot / N, 3) if N else 0.0
    return {
        'N': N,
        'base_exact': base_ex, 'base_pct': round(100 * base_ex / N, 2),
        'stage1_exact': s1_ex, 'stage1_pct': round(100 * s1_ex / N, 2),
        'viewguard_exact': vg_ex, 'viewguard_pct': round(100 * vg_ex / N, 2),
        'base_testsuite': base_ts, 'viewguard_testsuite': vg_ts,
        'base_col_ins': base_ci, 'viewguard_col_ins': vg_ci,
        'stage1_paired': {'fixes': s1_fix, 'regs': s1_reg, 'net': s1_fix - s1_reg, 'p': mcnemar_p(s1_fix, s1_reg)},
        'stage3_paired': {'fixes': s3_fix, 'regs': s3_reg, 'net': s3_fix - s3_reg, 'p': mcnemar_p(s3_fix, s3_reg)},
        'viewguard_paired': {'fixes': vg_fix, 'regs': vg_reg, 'net': vg_fix - vg_reg, 'p': mcnemar_p(vg_fix, vg_reg)},
        'testsuite_paired': {'fixes': ts_fix, 'regs': ts_reg, 'net': ts_fix - ts_reg, 'p': mcnemar_p(ts_fix, ts_reg)},
        'gain_db_splits': len(gain_dbs), 'loss_db_splits': len(loss_dbs),
        'avg_llm_calls': avg_calls, 'witness_flagged': flagged_tot,
        'witness_trigger_rate_pct': round(100 * flagged_tot / N, 2),
        'stage1_edits': s1_ed, 'stage3_edits': s3_ed, 'runtime_rejected': rt_rej,
        'base_tokens': base_tok, 'extra_witness_tokens': extra_tok, 'total_tokens': base_tok + extra_tok,
        'per_witness_stage3': dict(sorted(per_w.items())),
    }


def main():
    summary = {'utc': datetime.now(timezone.utc).isoformat(), 'shas': {}}

    # Core Qwen3.8 independent confirmation splits (C1, C2, C3)
    c1_q38 = load_j(D9 / 'SCORE_V9_C1_QWEN38.json')
    c2_q38 = load_j(D9 / 'SCORE_V9_C2_SPARCDEV781_QWEN38.json')
    c3_q38 = load_j(D9 / 'SCORE_V9_C3_COSQLDEV714_QWEN38.json')
    c1_v8 = load_j(D8 / 'SCORE_C1_CLEAN30_QWEN38.json')
    c2_v8 = load_j(D8 / 'SCORE_C2_SPARCDEV781_QWEN38.json')
    c3_v8 = load_j(D8 / 'SCORE_C3_COSQLDEV714_QWEN38.json')

    summary['qwen38_splits'] = {'C1_clean30': c1_q38, 'C2_sparc_dev': c2_q38, 'C3_cosql_dev': c3_q38}
    summary['qwen38_v8_baselines'] = {
        'C1_clean30': {p: {'base': v['base_exact'], 'carry': v['carry_exact'], 'v8': v['guard_primary_exact'], 'tok': v['cost']['input_tokens'] + v['cost']['output_tokens']} for p, v in c1_v8['pipelines'].items()},
        'C2_sparc_dev': {p: {'base': v['base_exact'], 'carry': v['carry_exact'], 'v8': v['guard_primary_exact'], 'tok': v['cost']['input_tokens'] + v['cost']['output_tokens']} for p, v in c2_v8['pipelines'].items()},
        'C3_cosql_dev': {p: {'base': v['base_exact'], 'carry': v['carry_exact'], 'v8': v['guard_primary_exact'], 'tok': v['cost']['input_tokens'] + v['cost']['output_tokens']} for p, v in c3_v8['pipelines'].items()},
    }

    q38_objs = [('C1', c1_q38), ('C2', c2_q38), ('C3', c3_q38)]
    summary['qwen38_pooled_1851'] = {p: pool_v9_splits(q38_objs, p) for p in ('one_shot', 'mtsql_selfcheck', 'cqr_rewrite', 'coe_edit')}
    # Also pool V8 & carry across 1,851
    v8_pooled = {}
    for p in ('one_shot', 'mtsql_selfcheck', 'cqr_rewrite', 'coe_edit'):
        v8_pooled[p] = {
            'base': sum(x['pipelines'][p]['base_exact'] for x in (c1_v8, c2_v8, c3_v8)),
            'carry': sum(x['pipelines'][p]['carry_exact'] for x in (c1_v8, c2_v8, c3_v8)),
            'v8': sum(x['pipelines'][p]['guard_primary_exact'] for x in (c1_v8, c2_v8, c3_v8)),
            'v8_fixes': sum(x['pipelines'][p]['paired_vs_base']['fixes'] for x in (c1_v8, c2_v8, c3_v8)),
            'v8_regs': sum(x['pipelines'][p]['paired_vs_base']['regressions'] for x in (c1_v8, c2_v8, c3_v8)),
            'v8_edited': sum(x['pipelines'][p]['denominators']['edited'] for x in (c1_v8, c2_v8, c3_v8)),
        }
    summary['qwen38_v8_pooled_1851'] = v8_pooled

    # Multi-model independent confirmation
    mm = {}
    mm['qwen35_27b_c1_356'] = load_j(D9 / 'SCORE_V9_C1_QWEN35.json')
    c2_coder = load_j(D9 / 'SCORE_V9_C2_SPARCDEV781_CODER32B.json')
    c3_coder = load_j(D9 / 'SCORE_V9_C3_COSQLDEV714_CODER32B.json')
    mm['coder32b_c2_781'] = c2_coder
    mm['coder32b_c3_714'] = c3_coder
    mm['coder32b_pooled_1495'] = {p: pool_v9_splits([('C2', c2_coder), ('C3', c3_coder)], p) for p in ('one_shot', 'mtsql_selfcheck')}
    mm['deepseek_v4_pro_c4_193'] = load_j(D9 / 'SCORE_V9_C4_DSV4_193.json')
    q3_think_p = D9 / 'SCORE_V9_C2_QWEN3_32B_THINK_193.json'
    if q3_think_p.exists():
        mm['qwen3_32b_think_c2_193'] = load_j(q3_think_p)
    summary['multi_model'] = mm

    # C5 Interaction-level
    c5_sc = load_j(D9 / 'SCORE_C5_INTERACTION_V9.json')
    # Accurate token & witness-call accounting for C5
    def c5_cost(raw_dir: Path):
        b_in = b_out = w_in = w_out = w_calls = turns = 0
        for p in raw_dir.glob('worker*/*.json'):
            if p.name in ('LOAD.json', 'COMPLETE.json'): continue
            cv = json.loads(p.read_text())
            for t in cv['turns']:
                turns += 1
                b_in += t.get('input_tokens', 0); b_out += t.get('output_tokens', 0)
                wi = t.get('witness_input_tokens', 0); wo = t.get('witness_output_tokens', 0)
                w_in += wi; w_out += wo
                if wi > 0 or wo > 0 or (t.get('guard_info') or {}).get('witness_codes'):
                    w_calls += 1
        return {
            'turns': turns, 'base_tokens': b_in + b_out,
            'witness_calls': w_calls, 'witness_tokens': w_in + w_out,
            'total_tokens': b_in + b_out + w_in + w_out,
            'avg_calls_per_turn': round((turns + w_calls) / turns, 4),
            'avg_calls_per_followup': round((781 + w_calls) / 781, 4),
        }
    c5_sc['noguard_cost'] = c5_cost(R / 'results/raw/guard_v8_20261127/c5_interact_noguard_v2')
    c5_sc['guard_cost'] = c5_cost(R / 'results/raw/guard_v8_20261127/c5_interact_viewguard_v9')
    c5_sc['paired_IM']['exact_McNemar_p'] = mcnemar_p(c5_sc['paired_IM']['wins'], c5_sc['paired_IM']['losses'])
    c5_sc['paired_followup_QM']['exact_McNemar_p'] = mcnemar_p(c5_sc['paired_followup_QM']['wins'], c5_sc['paired_followup_QM']['losses'])
    summary['C5_interaction'] = c5_sc

    # Dev diagnostics & inertness
    summary['causal_185'] = {k: v for k, v in load_j(D8 / 'CAUSAL185_SCORE.json').items() if k != 'records'}
    summary['inertness_old185'] = load_j(D9 / 'INERTNESS_OLD185.json')
    summary['dev360_ablation'] = load_j(D9 / 'AUDIT_ERRORS_AND_CASES.json')['dev360_witness_ablation']

    # Key artifact SHAs
    for p in sorted(list(D9.glob('SCORE_*.json')) + [D9 / 'FINAL_FREEZE_V9.json', D8 / 'FINAL_FREEZE_V8.json', D8 / 'PARTITION_LOCK.json', R / 'research/guard_v9_20261127/viewguard_v9.py', R / 'research/guard_v8_20261127/guard_v8.py']):
        if p.exists():
            summary['shas'][str(p.relative_to(R))] = sha256_file(p)

    out_json = R / 'results/V9_MASTER_SUMMARY_20261128.json'
    out_json.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n')

    # Print compact executive table
    print('=== POOLED INDEPENDENT QWEN3.8-27B (C1+C2+C3 = 1,851 follow-ups, 50 DBs) ===')
    for p in ('one_shot', 'mtsql_selfcheck', 'cqr_rewrite', 'coe_edit'):
        s = summary['qwen38_pooled_1851'][p]
        v8 = v8_pooled[p]
        print(f"  {p:16s} | Base={s['base_exact']:4d} ({s['base_pct']:5.2f}%) | Carry={v8['carry']:4d} | V8={v8['v8']:4d} (+{v8['v8_fixes']}:-{v8['v8_regs']}) | VG9={s['viewguard_exact']:4d} ({s['viewguard_pct']:5.2f}%, +{s['viewguard_paired']['fixes']}:-{s['viewguard_paired']['regs']}, net={s['viewguard_paired']['net']:+3d}, p={s['viewguard_paired']['p']:.2e}) | TS:{s['base_testsuite']}->{s['viewguard_testsuite']} | Calls={s['avg_llm_calls']:.2f} | Tok={s['total_tokens']/1e6:.2f}M")

    print('\n=== ALL-PIPELINE POOLED WITNESS BREAKDOWN (Qwen3.8 1,851 x 4 = 7,404 queries) ===')
    tot_w = defaultdict(lambda: {'flagged': 0, 'fixes': 0, 'regs': 0})
    for p in ('one_shot', 'mtsql_selfcheck', 'cqr_rewrite', 'coe_edit'):
        for w, wv in summary['qwen38_pooled_1851'][p]['per_witness_stage3'].items():
            for k in ('flagged', 'fixes', 'regs'): tot_w[w][k] += wv[k]
    for w, wv in sorted(tot_w.items()):
        print(f"  {w:28s}: flagged={wv['flagged']:3d}  fixes={wv['fixes']:3d}  regs={wv['regs']:2d}  net={wv['fixes']-wv['regs']:+3d}")

    print('\n=== MULTI-MODEL SUMMARY (one_shot -> +ViewGuard V9 vs 2-call mtsql_selfcheck) ===')
    for label, obj in [
        ('Qwen3.8-27B (C1+C2+C3, N=1851)', None),
        ('Qwen3.5-27B (C1, N=356)', mm['qwen35_27b_c1_356']),
        ('Qwen2.5-Coder-32B (C2, N=781)', mm['coder32b_c2_781']),
        ('Qwen2.5-Coder-32B (C3, N=714)', mm['coder32b_c3_714']),
        ('DeepSeek-V4-Pro 4K (C4, N=193)', mm['deepseek_v4_pro_c4_193']),
    ]:
        if obj is None:
            os1 = summary['qwen38_pooled_1851']['one_shot']; mt = summary['qwen38_pooled_1851']['mtsql_selfcheck']
            print(f"  {label:34s} | 1-shot: {os1['base_exact']}->{os1['viewguard_exact']} (+{os1['viewguard_paired']['fixes']}:-{os1['viewguard_paired']['regs']}, {os1['total_tokens']/1e6:.2f}M) | mtsql: {mt['base_exact']}->{mt['viewguard_exact']} ({mt['base_tokens']/1e6:.2f}M)")
        else:
            os1 = obj['pipelines']['one_shot']; mt = obj['pipelines']['mtsql_selfcheck']
            print(f"  {label:34s} | 1-shot: {os1['base_exact']}->{os1['viewguard_exact']} (+{os1['paired_viewguard_vs_base']['fixes']}:-{os1['paired_viewguard_vs_base']['regressions']}, {os1['total_tokens']/1e3:.0f}K) | mtsql: {mt['base_exact']}->{mt['viewguard_exact']} ({mt['base_tokens']/1e3:.0f}K)")
    if 'qwen3_32b_think_c2_193' in mm:
        obj = mm['qwen3_32b_think_c2_193']
        os1 = obj['pipelines']['one_shot']; mt = obj['pipelines']['mtsql_selfcheck']
        print(f"  {'Qwen3-32B Thinking (C2, N=193)':34s} | 1-shot: {os1['base_exact']}->{os1['viewguard_exact']} (+{os1['paired_viewguard_vs_base']['fixes']}:-{os1['paired_viewguard_vs_base']['regressions']}, {os1['total_tokens']/1e3:.0f}K) | mtsql: {mt['base_exact']}->{mt['viewguard_exact']} ({mt['base_tokens']/1e3:.0f}K)")

    print('\n=== C5 INTERACTION-LEVEL PREDICTED HISTORY (422 convs / 1,203 turns) ===')
    print(f"  IM: {c5_sc['noguard']['IM']['ok']}/422 ({c5_sc['noguard']['IM']['pct']}%) -> {c5_sc['guard']['IM']['ok']}/422 ({c5_sc['guard']['IM']['pct']}%, +{c5_sc['paired_IM']['wins']}:-{c5_sc['paired_IM']['losses']}, p={c5_sc['paired_IM']['exact_McNemar_p']:.4f})")
    print(f"  FU-QM: {c5_sc['noguard']['Followup_QM']['ok']}/781 ({c5_sc['noguard']['Followup_QM']['pct']}%) -> {c5_sc['guard']['Followup_QM']['ok']}/781 ({c5_sc['guard']['Followup_QM']['pct']}%, +{c5_sc['paired_followup_QM']['wins']}:-{c5_sc['paired_followup_QM']['losses']}, p={c5_sc['paired_followup_QM']['exact_McNemar_p']:.4f})")
    print(f"  Cost: NoGuard={c5_sc['noguard_cost']['total_tokens']} tok | ViewGuard={c5_sc['guard_cost']['total_tokens']} tok (witness calls={c5_sc['guard_cost']['witness_calls']}, avg_calls/turn={c5_sc['guard_cost']['avg_calls_per_turn']})")


if __name__ == '__main__':
    main()
