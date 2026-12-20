"""Score any Naive Exec+Empty Retry sealed run against Base & compare head-to-head with V10/V9."""
from pathlib import Path
from collections import defaultdict
from datetime import datetime, timezone
import argparse, hashlib, importlib.util, json, sys
from sqlglot import parse_one

R = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(R / 'research/guard_v8_20261127'))
sys.path.insert(0, str(R / 'research/guard_v4_confirmation_20261125'))
from eval_confirmation import paired_stats
from runtime import open_db, execute

spec = importlib.util.spec_from_file_location('old_row_matcher', R / 'research/archer_stress_20261125/score.py')
matcher = importlib.util.module_from_spec(spec); spec.loader.exec_module(matcher)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--input', required=True)
    ap.add_argument('--ref', required=True)
    ap.add_argument('--base-raw-dir', required=True)
    ap.add_argument('--naive-raw-dir', required=True)
    ap.add_argument('--pipelines', default='one_shot,mtsql_selfcheck')
    ap.add_argument('--out', required=True)
    ap.add_argument('--stratify-field', default='')
    args = ap.parse_args()

    task = json.loads(Path(args.input).read_text())
    ref_obj = json.loads(Path(args.ref).read_text())
    refs = {r['question_id']: r['SQL'] for r in (ref_obj if isinstance(ref_obj, list) else ref_obj['records'])}

    base_preds = {}
    for p in Path(args.base_raw_dir).glob('worker*/*.json'):
        if p.name in ('LOAD.json', 'COMPLETE.json'): continue
        d = json.loads(p.read_text()); base_preds[d['question_id']] = d['pipelines']

    n_raw = Path(args.naive_raw_dir)
    seal = json.loads((n_raw / 'GENERATION_SEAL.json').read_text())
    for rel, h in seal['sha256'].items():
        assert hashlib.sha256((R / rel).read_bytes()).hexdigest() == h, rel

    n_preds = defaultdict(dict)
    for p in n_raw.glob('worker*/*.json'):
        if p.name in ('LOAD.json', 'COMPLETE.json'): continue
        d = json.loads(p.read_text()); n_preds[d['pipeline']][d['question_id']] = d

    conns = {db: open_db(R / m['relative_path']) for db, m in task['databases'].items()}
    pipes = [p.strip() for p in args.pipelines.split(',') if p.strip()]
    report = {'utc': datetime.now(timezone.utc).isoformat(), 'N': len(task['cases']), 'DBs': len(task['databases']), 'pipelines': {}}

    for pipe in pipes:
        rows = []; strat_rows = defaultdict(list)
        base_tok = 0; extra_tok = 0; calls = 0
        for c in task['cases']:
            qid = c['question_id']; db = c['db_id']; con = conns[db]
            rsql = refs[qid]
            robs = execute(con, rsql)
            valid = bool(robs.get('submitted_answer')); rr = robs.get('rows', [])
            try: ordered = bool(parse_one(rsql, read='sqlite').args.get('order'))
            except Exception: ordered = False

            pr = base_preds[qid][pipe]
            bt = pr.get('input_tokens', 0) + pr.get('output_tokens', 0) + pr.get('stage1', {}).get('input_tokens', 0) + pr.get('stage1', {}).get('output_tokens', 0)
            if pipe == 'mtsql_selfcheck' and 'one_shot' in base_preds[qid]:
                bt += base_preds[qid]['one_shot'].get('input_tokens', 0) + base_preds[qid]['one_shot'].get('output_tokens', 0)
            base_tok += bt

            sql0 = pr['decoded_SQL']
            sql_n = sql0
            nrec = n_preds[pipe].get(qid)
            if nrec is not None:
                calls += 1
                extra_tok += nrec.get('input_tokens', 0) + nrec.get('output_tokens', 0)
                cand = nrec['repaired_SQL']
                if cand != sql0 and execute(con, cand).get('submitted_answer'):
                    sql_n = cand

            ob0 = execute(con, sql0)
            ex0 = bool(valid and ob0.get('submitted_answer') and matcher.rows_equal(ob0.get('rows', []), rr, ordered))
            if sql_n == sql0:
                exn = ex0
            else:
                obn = execute(con, sql_n)
                exn = bool(valid and obn.get('submitted_answer') and matcher.rows_equal(obn.get('rows', []), rr, ordered))
            r_obj = {'qid': qid, 'db_id': db, 'b_ex': ex0, 'n_ex': exn}
            rows.append(r_obj)
            if args.stratify_field:
                strat_rows[str(c.get(args.stratify_field, 'unknown'))].append(r_obj)

        st = paired_stats(rows, 'b_ex', 'n_ex')
        strat_out = {}
        for sk, srs in sorted(strat_rows.items()):
            sst = paired_stats(srs, 'b_ex', 'n_ex')
            strat_out[sk] = {'N': len(srs), 'base_exact': sum(r['b_ex'] for r in srs), 'naive_exact': sum(r['n_ex'] for r in srs), 'fixes': sst['fixes'], 'regs': sst['regressions'], 'net': sst['net']}
        report['pipelines'][pipe] = {
            'N': len(rows), 'base_exact': sum(r['b_ex'] for r in rows), 'naive_exact': sum(r['n_ex'] for r in rows),
            'naive_calls': calls, 'base_tokens': base_tok, 'extra_tokens': extra_tok, 'total_tokens': base_tok + extra_tok,
            'paired': st, 'stratified': strat_out,
        }
        print(f"[NAIVE {pipe:15s}] {report['pipelines'][pipe]['base_exact']}->{report['pipelines'][pipe]['naive_exact']}/{len(rows)} (+{st['fixes']}:-{st['regressions']}, net={st['net']:+d}, p={st['exact_McNemar_p']:.4g}, calls={calls}, tok={base_tok+extra_tok})")

    for con in conns.values(): con.close()
    Path(args.out).write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
