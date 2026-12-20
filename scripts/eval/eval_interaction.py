"""C5 Interaction-Level (Predicted-History) Evaluator for Official SParC Dev (422 conversations / 1,203 turns).

Compares:
  - one_shot (predicted history, NO Guard)
  - one_shot + RelGuard V8 (predicted history, live turn-by-turn repair BEFORE feeding into next turn!)

Reports:
  - Question Match (QM) overall and on follow-ups (turn >= 1)
  - Interaction Match (IM): % of full conversations with ALL turns correct
  - Error-propagation stratification: follow-up accuracy when previous predicted turn was CORRECT vs INCORRECT!
"""
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import argparse, hashlib, importlib.util, json, math, random, sys
from sqlglot import parse_one

R = Path(__file__).resolve().parents[2]
M = R / 'results/diagnostics/guard_v8_20261127'
sys.path.insert(0, str(R / 'research/guard_v4_confirmation_20261125'))
from runtime import open_db, execute

def load_mod(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    obj = importlib.util.module_from_spec(spec); spec.loader.exec_module(obj); return obj

matcher = load_mod('old_row_matcher', R / 'research/archer_stress_20261125/score.py')


def load_run(raw_dir: Path):
    seal = json.loads((raw_dir / 'GENERATION_SEAL.json').read_text())
    for rel, h in seal['sha256'].items():
        assert hashlib.sha256((R / rel).read_bytes()).hexdigest() == h, rel
    out = {}
    for p in raw_dir.glob('worker*/*.json'):
        if p.name in ('LOAD.json', 'COMPLETE.json'): continue
        d = json.loads(p.read_text()); out[d['conversation_id']] = d
    return out


def eval_arm(run_map, refs, conns):
    qm_all = qm_ok = fu_all = fu_ok = im_all = im_ok = 0
    strat = Counter()  # prev_ok_cur_ok, prev_ok_cur_fail, prev_err_cur_ok, prev_err_cur_fail
    edits = 0; rt_rej = 0
    per_conv = {}
    for cid, ref_cv in refs.items():
        pred_cv = run_map[cid]
        con = conns[ref_cv['db_id']]
        all_ok = True
        prev_ok = True
        turn_ok = []
        for rt, pt in zip(ref_cv['turns'], pred_cv['turns']):
            robs = execute(con, rt['SQL'])
            pobs = execute(con, pt['final_sql'])
            try: ordered = bool(parse_one(rt['SQL'], read='sqlite').args.get('order'))
            except Exception: ordered = False
            ok = bool(robs.get('submitted_answer') and pobs.get('submitted_answer') and matcher.rows_equal(pobs.get('rows', []), robs.get('rows', []), ordered))
            qm_all += 1; qm_ok += int(ok)
            if rt['turn_index'] > 0:
                fu_all += 1; fu_ok += int(ok)
                key = ('prev_ok' if prev_ok else 'prev_err') + '_' + ('cur_ok' if ok else 'cur_fail')
                strat[key] += 1
                gi = pt.get('guard_info') or {}
                if gi.get('changed'): edits += 1
                if gi.get('runtime_rejected'): rt_rej += 1
            if not ok: all_ok = False
            prev_ok = ok
            turn_ok.append(ok)
        im_all += 1; im_ok += int(all_ok)
        per_conv[cid] = {'db_id': ref_cv['db_id'], 'im': all_ok, 'turn_ok': turn_ok}
    return {
        'QM': {'ok': qm_ok, 'total': qm_all, 'pct': round(100 * qm_ok / qm_all, 2)},
        'Followup_QM': {'ok': fu_ok, 'total': fu_all, 'pct': round(100 * fu_ok / fu_all, 2)},
        'IM': {'ok': im_ok, 'total': im_all, 'pct': round(100 * im_ok / im_all, 2)},
        'stratified_by_prev_turn': dict(strat),
        'live_guard_edits': edits,
        'runtime_rejected': rt_rej,
        'per_conv': per_conv,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--noguard-dir', required=True)
    ap.add_argument('--guard-dir', required=True)
    ap.add_argument('--out', required=True)
    args = ap.parse_args()

    inp = json.loads((M / 'SPARC_DEV_INTERACTION_INPUT.json').read_text())
    refs = {r['conversation_id']: r for r in json.loads((M / 'SPARC_DEV_INTERACTION_REFERENCE_OFFLINE.json').read_text())['records']}
    conns = {db: open_db(R / m['relative_path']) for db, m in inp['databases'].items()}

    r_ng = eval_arm(load_run(Path(args.noguard_dir)), refs, conns)
    r_g = eval_arm(load_run(Path(args.guard_dir)), refs, conns)
    for con in conns.values(): con.close()

    # Paired IM and Follow-up QM comparison
    im_win = sum(1 for cid in refs if r_g['per_conv'][cid]['im'] and not r_ng['per_conv'][cid]['im'])
    im_lose = sum(1 for cid in refs if not r_g['per_conv'][cid]['im'] and r_ng['per_conv'][cid]['im'])
    fu_win = fu_lose = 0
    for cid in refs:
        for a, b in zip(r_ng['per_conv'][cid]['turn_ok'][1:], r_g['per_conv'][cid]['turn_ok'][1:]):
            if b and not a: fu_win += 1
            if a and not b: fu_lose += 1

    out = {
        'utc': datetime.now(timezone.utc).isoformat(),
        'noguard': {k: v for k, v in r_ng.items() if k != 'per_conv'},
        'guard': {k: v for k, v in r_g.items() if k != 'per_conv'},
        'paired_IM': {'wins': im_win, 'losses': im_lose, 'net': im_win - im_lose},
        'paired_followup_QM': {'wins': fu_win, 'losses': fu_lose, 'net': fu_win - fu_lose},
    }
    Path(args.out).write_text(json.dumps(out, indent=2) + '\n')
    print(json.dumps(out, indent=2))


if __name__ == '__main__':
    main()
