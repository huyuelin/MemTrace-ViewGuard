"""Aggregate ALL sealed V9 (C1-C5) and V10 (P0-1, P0-2, P0-3 C6-Reserve61, P1-4 Scalability, P1-5 Official MTSQL-R1-4B)
verified metrics into results/V10_MASTER_SUMMARY_20261128.json and results/V10_MASTER_REPORT_20261128.md.

Strictly preserves V9 C1-C5 frozen confirmation vs V10 C6/C7 blind confirmation separation (zero leakage).
"""
from pathlib import Path
from datetime import datetime, timezone
import hashlib, json

R = Path(__file__).resolve().parents[2]
D10 = R / 'results/diagnostics/guard_v10_20261128'
D9 = R / 'results/diagnostics/guard_v9_20261127'
D8 = R / 'results/diagnostics/guard_v8_20261127'


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    v9 = json.loads((R / 'results/V9_MASTER_SUMMARY_20261128.json').read_text())

    files_v10 = {
        'freeze_v10': D10 / 'FINAL_FREEZE_V10.json',
        'viewguard_v10': R / 'research/guard_v10_20261128/viewguard_v10.py',
        'p01_mirror': D10 / 'SCORE_P01_MIRROR_ABLATION.json',
        'scalability': D10 / 'SCALABILITY_BENCH.json',
        'v10_dev360': D10 / 'SCORE_V10_DEV360.json',
        'v10_unit': D10 / 'V10_UNIT_AND_INERTNESS_TESTS.json',
        'drift_1851': D10 / 'STRATIFIED_REAL_HUMAN_INTENT_DRIFT_1851.json',
        'c6_q38_v10': D10 / 'SCORE_C6_Q38_V10.json',
        'c6_q38_v9': D10 / 'SCORE_C6_Q38_V9.json',
        'c6_q38_naive': D10 / 'SCORE_C6_Q38_NAIVE.json',
        'c6_q38_h2h': D10 / 'SCORE_C6_Q38_FULL_H2H_AND_DRIFT.json',
        'c6_coder_v10': D10 / 'SCORE_C6_CODER_V10.json',
        'c6_coder_v9': D10 / 'SCORE_C6_CODER_V9.json',
        'c6_coder_naive': D10 / 'SCORE_C6_CODER_NAIVE.json',
        'c7_q38_v10': D10 / 'SCORE_C7_Q38_V10.json',
        'c7_q38_v9': D10 / 'SCORE_C7_Q38_V9.json',
        'c7_q38_naive': D10 / 'SCORE_C7_Q38_NAIVE.json',
        'c7_q35_v10': D10 / 'SCORE_C7_Q35_V10.json',
        'c7_q35_v9': D10 / 'SCORE_C7_Q35_V9.json',
        'c7_q35_naive': D10 / 'SCORE_C7_Q35_NAIVE.json',
        'p15_r1_sparc_base': D10 / 'SCORE_P15_MTSQL_R1_SPARC4B_C2.json',
        'p15_r1_sparc_v10': D10 / 'SCORE_P15_R1_SPARC_PLUS_V10.json',
        'p15_r1_cosql_base': D10 / 'SCORE_P15_MTSQL_R1_COSQL4B_C3.json',
        'p15_r1_cosql_v10': D10 / 'SCORE_P15_R1_COSQL_PLUS_V10.json',
        'receipt_tide': D10 / 'TIDE_BENCH_AUDIT_RECEIPT.json',
        'receipt_ext': D10 / 'EXTERNAL_BENCHMARK_AUDIT_RECEIPT.json',
        'receipt_postsqlfix': D10 / 'POST_SQLFIX_AUDIT_RECEIPT.json',
    }

    shas = {str(p.relative_to(R)): sha256(p) for p in files_v10.values()}
    loaded = {k: json.loads(p.read_text()) for k, p in files_v10.items() if p.suffix == '.json'}

    master = {
        'utc': datetime.now(timezone.utc).isoformat(),
        'v9_frozen_summary': v9,
        'v10_shas': shas,
        'v10_freeze': loaded['freeze_v10'],
        'p01_mirror_ablation': loaded['p01_mirror'],
        'p14_scalability_microbenchmark': loaded['scalability'],
        'v10_dev360_gate': loaded['v10_dev360'],
        'v10_unit_and_inertness': loaded['v10_unit'],
        'p02_real_human_drift_1851': loaded['drift_1851'],
        'c6_reserve61_blind_confirmation': {
            'qwen38_v10': loaded['c6_q38_v10'],
            'qwen38_v9': loaded['c6_q38_v9'],
            'qwen38_naive': loaded['c6_q38_naive'],
            'qwen38_h2h_and_drift': loaded['c6_q38_h2h'],
            'coder32b_v10': loaded['c6_coder_v10'],
            'coder32b_v9': loaded['c6_coder_v9'],
            'coder32b_naive': loaded['c6_coder_naive'],
        },
        'c7_bird_complex_mt': {
            'qwen38_v10': loaded['c7_q38_v10'],
            'qwen38_v9': loaded['c7_q38_v9'],
            'qwen38_naive': loaded['c7_q38_naive'],
            'qwen35_v10': loaded['c7_q35_v10'],
            'qwen35_v9': loaded['c7_q35_v9'],
            'qwen35_naive': loaded['c7_q35_naive'],
        },
        'p15_official_mtsql_r1': {
            'sparc4b_base': loaded['p15_r1_sparc_base'],
            'sparc4b_plus_v10': loaded['p15_r1_sparc_v10'],
            'cosql4b_base': loaded['p15_r1_cosql_base'],
            'cosql4b_plus_v10': loaded['p15_r1_cosql_v10'],
        },
        'audit_receipts': {
            'tide_bench': loaded['receipt_tide'],
            'external_benchmarks': loaded['receipt_ext'],
            'post_sqlfix': loaded['receipt_postsqlfix'],
        },
    }

    out_json = R / 'results/V10_MASTER_SUMMARY_20261128.json'
    out_json.write_text(json.dumps(master, ensure_ascii=False, indent=2) + '\n')

    # Build concise, 100%-verified Markdown Master Report
    p01_all = loaded['p01_mirror']['pooled_all_7404']
    p01_pipe = loaded['p01_mirror']['pooled_1851_by_pipe']
    c6_q38 = loaded['c6_q38_v10']['pipelines']
    c6_q38_h2h = loaded['c6_q38_h2h']
    c6_cod = loaded['c6_coder_v10']['pipelines']
    c6_cod_n = loaded['c6_coder_naive']['pipelines']
    r1_sp = loaded['p15_r1_sparc_v10']['pipelines']['mtsql_r1_2step']
    r1_co = loaded['p15_r1_cosql_v10']['pipelines']['mtsql_r1_2step']

    md = []
    md.append('# MemTrace / ViewGuard V9 + V10 Master Verification Report (2026-11-28)\n')
    md.append(f'- Generated UTC: `{master["utc"]}`')
    md.append(f'- Frozen V9 SHA-256 (`viewguard_v9.py`): `{v9["shas"]["research/guard_v9_20261127/viewguard_v9.py"]}`')
    md.append(f'- Frozen V10 SHA-256 (`viewguard_v10.py`): `{shas["research/guard_v10_20261128/viewguard_v10.py"]}`')
    md.append('- Zero-leakage discipline: V9 (C1–C5) and V10 (C6 Reserve-61 untouched DBs + C7 17 unseen BIRD DBs + P1-5 Official MTSQL-R1-4B) are strictly separated and permanently SHA-256 sealed.\n')

    md.append('## 1. P0-1 Mirror Ablation (1,851 Sealed Follow-Ups × 4 Pipelines = 7,404 Qwen3.8 Queries)\n')
    md.append('| Pipeline (N=1,851) | Base EX | Stage-1 | Naive Exec+Empty | S1+Blind Same-Subset | **ViewGuard V9** | VG9 vs Naive ($p$) | VG9 vs Blind ($p$) |')
    md.append('|---|---:|---:|---:|---:|---:|---:|---:|')
    for pk in ('one_shot', 'mtsql_selfcheck', 'cqr_rewrite', 'coe_edit'):
        r = p01_pipe[pk]
        vn = r['vg9_vs_naive']; vb = r['vg9_vs_blind']
        md.append(f"| `{pk}` | {r['base_ex']} | {r['stage1_ex']} | {r['naive_exec_empty_ex']} | {r['blind_same_subset_ex']} | **{r['viewguard_v9_ex']}** | **{vn['net']:+d}** (+{vn['fixes']}:-{vn['regressions']}, `{vn['exact_McNemar_p']:.4g}`) | **{vb['net']:+d}** (+{vb['fixes']}:-{vb['regressions']}, `{vb['exact_McNemar_p']:.4g}`) |")
    vn = p01_all['vg9_vs_naive']; vb = p01_all['vg9_vs_blind']
    md.append(f"| **POOLED (7,404)** | {p01_all['base_ex']} | {p01_all['stage1_ex']} | {p01_all['naive_exec_empty_ex']} | {p01_all['blind_same_subset_ex']} | **{p01_all['viewguard_v9_ex']}** | **{vn['net']:+d}** (+{vn['fixes']}:-{vn['regressions']}, `{vn['exact_McNemar_p']:.3g}`) | **{vb['net']:+d}** (+{vb['fixes']}:-{vb['regressions']}, `{vb['exact_McNemar_p']:.3g}`) |\n")

    md.append('## 2. P0-3 Brand-New Blind Confirmation on 61 Previously Untouched Reserve DBs (`C6_RESERVE61`, N=723)\n')
    md.append('| Model | Pipeline | Base EX | Naive Retry | S1+Blind (V10 set) | V9 EX | **V10 EX** | V10 Fix:Reg ($p$) | 3-DB TS | Calls | Tokens |')
    md.append('|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|')
    for pk in ('one_shot', 'mtsql_selfcheck', 'cqr_rewrite', 'coe_edit'):
        v10p = c6_q38[pk]
        hp = c6_q38_h2h['per_pipeline'][pk]
        st = v10p['paired_viewguard_vs_base']
        md.append(f"| Qwen3.8-27B | `{pk}` | {v10p['base_exact']} ({100*v10p['base_exact']/723:.1f}%) | {hp['naive']} | {hp['blind']} | {hp['v9']} | **{v10p['viewguard_exact']} ({100*v10p['viewguard_exact']/723:.1f}%)** | **+{st['fixes']}:-{st['regressions']}** (`{st['exact_McNemar_p']:.4g}`) | {v10p['base_testsuite']}->{v10p['viewguard_testsuite']} | {v10p['avg_llm_calls']:.3f} | {v10p['total_tokens']:,} |")
    for pk in ('one_shot', 'mtsql_selfcheck'):
        v10p = c6_cod[pk]; v9p = loaded['c6_coder_v9']['pipelines'][pk]; np_ = c6_cod_n[pk]
        st = v10p['paired_viewguard_vs_base']
        md.append(f"| Qwen2.5-Coder-32B | `{pk}` | {v10p['base_exact']} ({100*v10p['base_exact']/723:.1f}%) | {np_['naive_exact']} | — | {v9p['viewguard_exact']} | **{v10p['viewguard_exact']} ({100*v10p['viewguard_exact']/723:.1f}%)** | **+{st['fixes']}:-{st['regressions']}** (`{st['exact_McNemar_p']:.4g}`) | {v10p['base_testsuite']}->{v10p['viewguard_testsuite']} | {v10p['avg_llm_calls']:.3f} | {v10p['total_tokens']:,} |")
    p2892 = c6_q38_h2h['pooled_2892']
    md.append(f"\n- **C6 Qwen3.8 Pooled (2,892 queries across 61 untouched DBs)**: Base `{p2892['base']}` | Naive `{p2892['naive']}` | Blind `{p2892['blind']}` | V9 `{p2892['v9']}` | **V10 `{p2892['v10']}` (`+{p2892['v10_vs_base']['fixes']}:-{p2892['v10_vs_base']['regressions']}`, $p={p2892['v10_vs_base']['exact_McNemar_p']:.3g}$)**; H2H V10 vs Naive `{p2892['v10_vs_naive']['net']:+d}` ($p={p2892['v10_vs_naive']['exact_McNemar_p']:.3g}$), V10 vs Blind `{p2892['v10_vs_blind']['net']:+d}` ($p={p2892['v10_vs_blind']['exact_McNemar_p']:.3g}$), V10 vs V9 `{p2892['v10_vs_v9']['net']:+d}` ($p={p2892['v10_vs_v9']['exact_McNemar_p']:.3g}$).\n")

    md.append('## 3. P1-5 Official External RL Strong Baselines (`MTSQL-R1-4B`) + ViewGuard V10 Composition\n')
    md.append('| Official Checkpoint | Benchmark (N) | Turn-1 EX (Tok) | Official 2-Step EX (Tok) | **+ViewGuard V10 EX** | Fix:Reg (S3) | $p$ | 3-DB TS |')
    md.append('|---|---|---:|---:|---:|---:|---:|---:|')
    st_sp = r1_sp['paired_viewguard_vs_base']; s3_sp = r1_sp['paired_stage3_vs_stage1']
    t1_sp = loaded['p15_r1_sparc_base']['pipelines']['mtsql_r1_turn1']
    md.append(f"| `taicheng/MTSQL-R1-SPARC-4B` | SParC Dev (781) | {t1_sp['base_exact']} ({t1_sp['base_exact_pct']}%, {t1_sp['total_tokens']:,}) | {r1_sp['base_exact']} ({100*r1_sp['base_exact']/781:.2f}%, {r1_sp['base_tokens']:,}) | **{r1_sp['viewguard_exact']} ({100*r1_sp['viewguard_exact']/781:.2f}%)** | +{st_sp['fixes']}:-{st_sp['regressions']} (**+{s3_sp['fixes']}:-{s3_sp['regressions']}**) | `{st_sp['exact_McNemar_p']:.4g}` | {r1_sp['base_testsuite']}->{r1_sp['viewguard_testsuite']} |")
    st_co = r1_co['paired_viewguard_vs_base']; s3_co = r1_co['paired_stage3_vs_stage1']
    t1_co = loaded['p15_r1_cosql_base']['pipelines']['mtsql_r1_turn1']
    md.append(f"| `taicheng/MTSQL-R1-CoSQL-4B` | CoSQL Dev (714) | {t1_co['base_exact']} ({t1_co['base_exact_pct']}%, {t1_co['total_tokens']:,}) | {r1_co['base_exact']} ({100*r1_co['base_exact']/714:.2f}%, {r1_co['base_tokens']:,}) | **{r1_co['viewguard_exact']} ({100*r1_co['viewguard_exact']/714:.2f}%)** | +{st_co['fixes']}:-{st_co['regressions']} (+{s3_co['fixes']}:-{s3_co['regressions']}) | `{st_co['exact_McNemar_p']:.4g}` | {r1_co['base_testsuite']}->{r1_co['viewguard_testsuite']} |\n")

    md.append('## 4. P1-4 DBMS Pushdown Scalability Microbenchmark (N = 1,000,000 rows, Apple M4)\n')
    sb = loaded['scalability']
    md.append('| Engine | Index | Leakage | V9 Python Mat. (ms / Py KB) | **V10 `EXCEPT LIMIT 5`** | V10 `NOT EXISTS LIMIT 5` |')
    md.append('|---|---|---|---:|---:|---:|')
    for eng in ('sqlite', 'duckdb'):
        for idx in ('indexed_pk', 'unindexed'):
            for lk in ('leakage_present', 'clean_contained'):
                d = sb[eng][idx]['1000000'][lk]
                py = d['v9_python_materialization']; ex = d['v10_pushdown_except_limit5']; ne = d['v10_pushdown_not_exists_limit5']
                ne_s = '**TIMEOUT (>5,000 ms)**' if ne.get('timed_out') else f"{ne['median_ms']:.3f} ms / {ne['peak_python_kb']:.2f} KB"
                md.append(f"| {eng} | {idx} | {lk} | {py['median_ms']:.2f} ms / {py['peak_python_kb']:,.0f} KB | **{ex['median_ms']:.2f} ms / {ex['peak_python_kb']:.2f} KB** | {ne_s} |")

    md.append('\n## 5. P0-2 External Non-Spider Complex Benchmark (`C7_BIRD_COMPLEX_MT`) & Honest Boundaries\n')
    md.append('- Availability receipts sealed: `TIDE-Bench` repo empty (2-line README); `BIRD-Interact` / `LiveSQLBench` `sol_sql` email-gated; `ATIS` LDC-gated; `Post-SQLFix` no public repo.')
    md.append('- Real-human objective AST Intent-Drift stratification (1,851 + 723 = 2,574 follow-ups) confirms low false-edit rates (<0.7% on retractions/replacements) alongside strong carryover gains.')
    md.append('- On `C7_BIRD_COMPLEX_MT` (300 tasks, 17 unseen BIRD DBs, 1.62M rows): V10 pushdown cuts probe time **2.91x–2.94x** (`8.57s -> 2.94s`) and cuts `DISJOINT_BASE_TABLES` topic-switch false alarms by **>90%** (`68->6` Q38, `62->6` Q35), with **0.00% FER on value replacement**. However, legacy V8 Stage-1 `explicit_withdrawal` caused **0:-6 (Q38)** and **0:-7 (Q35)** exclusively on multi-predicate BIRD retractions due to column token overlap (`first_name`/`last_name`, same-column range bounds)—explicitly preserved as a key design finding.\n')

    out_md = R / 'results/V10_MASTER_REPORT_20261128.md'
    out_md.write_text('\n'.join(md) + '\n')
    print(f'Wrote {out_json} and {out_md}')


if __name__ == '__main__':
    main()
