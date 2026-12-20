"""Step-3 Causal Diagnostic Evaluator: 1-call draft vs 2-call no-ledger vs 2-call with-ledger vs +Guard.

Reads:
  - V7 immutable SCORE.json (draft=160, ordinary_revision[with_ledger]=158, guard_dependency=158)
  - V7 immutable replay SCORE.json (draft+carryover=163, draft+guard=164)
  - V8 sealed causal185_no_ledger raw outputs
Evaluates on the exact same 47 SHA-verified read-only SQLite snapshots with the exact same matcher.
"""
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib, importlib.util, json, math, random, sys

R = Path(__file__).resolve().parents[2]
M7 = R / 'results/diagnostics/guard_dependency_v7_20261127'
M8 = R / 'results/diagnostics/guard_v8_20261127'
sys.path.insert(0, str(R / 'research/guard_v4_confirmation_20261125'))
from runtime import open_db, execute

def load_mod(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    obj = importlib.util.module_from_spec(spec); spec.loader.exec_module(obj); return obj

matcher = load_mod('old_row_matcher', R / 'research/archer_stress_20261125/score.py')
decoder = load_mod('shared_decoder_v4', R / 'research/guard_contract_v4_20261125/guard.py')
v7guard = load_mod('v7guard', R / 'research/guard_dependency_v7_20261127/guard.py')


def main():
    raw_dir = R / 'results/raw/guard_v8_20261127/causal185_no_ledger'
    seal = json.loads((raw_dir / 'GENERATION_SEAL.json').read_text())
    for rel, h in seal['sha256'].items():
        assert hashlib.sha256((R / rel).read_bytes()).hexdigest() == h, rel

    v7_score = json.loads((R / 'results/raw/guard_dependency_v7_20261127/development_kap_development_20261127T035736Z/SCORE.json').read_text())
    v7_rep = json.loads((R / 'results/raw/guard_dependency_v7_20261127/development_replay_final/SCORE.json').read_text())
    v7_by_id = {r['question_id']: r for r in v7_score['records']}
    rep_by_id = {r['question_id']: r for r in v7_rep['records']}

    dev_in = json.loads((M7 / 'DEVELOPMENT_INPUT.json').read_text())
    conns = {}
    for db, meta in dev_in['databases'].items():
        p = R / meta['relative_path']
        assert hashlib.sha256(p.read_bytes()).hexdigest() == meta['sha256'], db
        conns[db] = open_db(p)

    # Load all 185 no_ledger outputs
    nl_recs = {}
    for p in raw_dir.glob('worker*/*_no_ledger.json'):
        obj = json.loads(p.read_text())
        nl_recs[obj['question_id']] = obj
    assert len(nl_recs) == len(dev_in['cases']), f'Expected 185, got {len(nl_recs)}'

    by_cohort = defaultdict(lambda: Counter())
    total = Counter()
    tokens_nl = Counter()
    diffs_nl_vs_draft = {'fixes': [], 'regressions': []}
    diffs_wl_vs_nl = {'wl_wins': [], 'nl_wins': []}
    per_case = []

    for c in dev_in['cases']:
        qid = c['question_id']; db = c['db_id']; cohort = c['cohort']
        meta = dev_in['databases'][db]; con = conns[db]
        v7r = v7_by_id[qid]; repr_ = rep_by_id[qid]
        rr = v7r['reference_rows']; ordered = v7r['reference_ordered']; valid = v7r['reference_valid']

        nl = nl_recs[qid]
        tokens_nl['input'] += nl['input_tokens']; tokens_nl['output'] += nl['output_tokens']
        sql_nl, _ = decoder.decode(nl['raw_text'])
        if sql_nl is None:
            sql_nl = nl['draft_SQL']
        obs_nl = execute(con, sql_nl)
        if not obs_nl.get('submitted_answer', False):
            sql_nl = nl['draft_SQL']
            obs_nl = execute(con, sql_nl)
        ok_nl = bool(valid and obs_nl.get('submitted_answer', False) and matcher.rows_equal(obs_nl.get('rows', []), rr, ordered))
        ok_nl_tol = bool(valid and obs_nl.get('submitted_answer', False) and matcher.rows_equal(obs_nl.get('rows', []), rr, ordered, True))

        # Also apply V7 guard on top of no_ledger_revision!
        ct = v7guard.compile_changes(c, meta)
        g_on_nl = v7guard.atomic_rewrite(c, sql_nl, meta, ct)
        sql_nl_g = g_on_nl['SQL']
        if sql_nl_g != sql_nl:
            obs_nlg = execute(con, sql_nl_g)
            if not obs_nlg.get('submitted_answer', False):
                sql_nl_g = sql_nl; obs_nlg = obs_nl
        else:
            obs_nlg = obs_nl
        ok_nl_g = bool(valid and obs_nlg.get('submitted_answer', False) and matcher.rows_equal(obs_nlg.get('rows', []), rr, ordered))

        ok_draft = v7r['methods']['draft']['exact']
        ok_wl = v7r['methods']['ordinary_revision']['exact']
        ok_wl_g = v7r['methods']['guard_dependency']['exact']
        ok_draft_g = repr_['methods']['guard_dependency']['exact']
        ok_draft_c = repr_['methods']['ordinary_carryover']['exact']

        for name, val in [
            ('N', 1),
            ('draft_1call', int(ok_draft)),
            ('draft_plus_v7carry', int(ok_draft_c)),
            ('draft_plus_v7guard', int(ok_draft_g)),
            ('no_ledger_rev_2call', int(ok_nl)),
            ('no_ledger_rev_tolerant', int(ok_nl_tol)),
            ('no_ledger_plus_v7guard', int(ok_nl_g)),
            ('with_ledger_rev_2call', int(ok_wl)),
            ('with_ledger_plus_v7guard', int(ok_wl_g)),
        ]:
            total[name] += val
            by_cohort[cohort][name] += val

        if ok_nl and not ok_draft: diffs_nl_vs_draft['fixes'].append(qid)
        if ok_draft and not ok_nl: diffs_nl_vs_draft['regressions'].append(qid)
        if ok_wl and not ok_nl: diffs_wl_vs_nl['wl_wins'].append(qid)
        if ok_nl and not ok_wl: diffs_wl_vs_nl['nl_wins'].append(qid)

        per_case.append({
            'question_id': qid, 'db_id': db, 'cohort': cohort,
            'draft': ok_draft, 'draft_v7guard': ok_draft_g,
            'no_ledger': ok_nl, 'no_ledger_v7guard': ok_nl_g,
            'with_ledger': ok_wl, 'with_ledger_v7guard': ok_wl_g,
            'no_ledger_SQL': sql_nl,
        })

    for con in conns.values(): con.close()

    out = {
        'utc': datetime.now(timezone.utc).isoformat(),
        'total': dict(total),
        'by_cohort': {k: dict(v) for k, v in by_cohort.items()},
        'tokens_no_ledger': dict(tokens_nl),
        'tokens_with_ledger': v7_score['tokens'],
        'no_ledger_vs_draft': diffs_nl_vs_draft,
        'with_ledger_vs_no_ledger': diffs_wl_vs_nl,
        'records': per_case,
    }
    (M8 / 'CAUSAL185_SCORE.json').write_text(json.dumps(out, ensure_ascii=False, indent=2) + '\n')
    print("=== CAUSAL 2x2 DECOMPOSITION (185 DEV TASKS) ===")
    for k, v in total.items():
        print(f"  {k:28s}: {v}")
    print("\n=== BY COHORT ===")
    for ch, cnt in by_cohort.items():
        print(f"  {ch:24s}: N={cnt['N']} | draft={cnt['draft_1call']} | draft+G={cnt['draft_plus_v7guard']} | no_ledger={cnt['no_ledger_rev_2call']} | no_ledger+G={cnt['no_ledger_plus_v7guard']} | with_ledger={cnt['with_ledger_rev_2call']}")
    print("\nno_ledger vs draft:", diffs_nl_vs_draft)
    print("with_ledger vs no_ledger:", diffs_wl_vs_nl)
    print("tokens no_ledger:", dict(tokens_nl), "| with_ledger:", v7_score['tokens'])


if __name__ == '__main__':
    main()
