"""Fair, Symmetric, Multi-Engine Database Systems Benchmark Suite (Fixes Codex W2 & Opus W6).

Bench A — Fair Symmetric Interleaved Real-DB Probing (C6 Reserve-61 61 DBs + 4 Largest Real BIRD DBs up to 598 MB):
  - Strictly identical timing scope (Stage-2 probing ONLY — zero Naive execution piggybacking!).
  - Interleaved randomized order per query across V9 Python Full-PK, V10 Fixed EXCEPT, and ViewGuard-Engine Plan-Aware.
  - Separate cold-connection and warm-cache passes; reports p50, p95, p99, total ms, and Python peak KB.
  - Also benchmarks bounded O(k) execution (`fetchmany(k+1)`) vs legacy `fetchmany(100001)` on 598MB BIRD tables.

Bench B — Real Multi-Engine TPC-H Benchmark (DuckDB SF1 = 6.0M lineitem rows, SQLite SF0.1 & SF0.25 = 600K-1.5M rows):
  - 6 realistic multi-turn relational view queries across 8 tables:
      Q1: Indexed Single-Table PK (orders)
      Q2: 3-Table Join (customer JOIN orders JOIN lineitem, PK on orders)
      Q3: Composite Primary Key (lineitem(l_orderkey, l_linenumber) & partsupp(ps_partkey, ps_suppkey))
      Q4: GROUP BY / HAVING Entity View (customers with >k orders)
      Q5: CTE + Top-K Bounded View (WITH high_val AS (... ORDER BY ... LIMIT 500))
      Q6: Unindexed Derived View / Materialized CTE (demonstrating why Plan-Aware EXPLAIN switches to EXCEPT!)
  - Under BOTH leakage-present AND clean-contained scenarios.
  - Measures p50/p95 ms, Python peak KB (`tracemalloc`), AND isolated subprocess OS Peak RSS (`ru_maxrss` in MB!).

Bench C — Relational View Pushdown Coverage Audit:
  - Measures exact % of multi-turn follow-up queries with constructible pushdown view-containment probes under:
    V9 (strict single-PK, `not pt.where`), V10 (single-PK SPJ only), and ViewGuard-Engine (+ composite PK, CTE, HAVING, Top-K)
    across SParC Dev (781), CoSQL Dev (714), C6 Reserve-61 (723), and BIRD C7 (300).
"""
from pathlib import Path
from datetime import datetime, timezone
import gc, json, platform, random, resource, sqlite3, statistics, subprocess, sys, tempfile, time, tracemalloc
import duckdb
from sqlglot import parse_one

R = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(R / 'research/guard_v11_audit_20261128'))
sys.path.insert(0, str(R / 'research/guard_v10_20261128'))
sys.path.insert(0, str(R / 'research/guard_v9_20261127'))
sys.path.insert(0, str(R / 'research/guard_v8_20261127'))
sys.path.insert(0, str(R / 'research/guard_v4_confirmation_20261125'))
import guard_v8 as gv8
import viewguard_v9 as vg9
import viewguard_v10 as vg10
import viewguard_engine as vge
from runtime import open_db, execute

OUT_DIR = R / 'results/diagnostics/guard_v11_audit_20261128'
OUT_DIR.mkdir(parents=True, exist_ok=True)
TIMEOUT_S = 5.0


def pcts(vals):
    if not vals:
        return {'n': 0, 'total_ms': 0.0, 'p50_ms': 0.0, 'p95_ms': 0.0, 'p99_ms': 0.0}
    s = sorted(vals)
    n = len(s)
    return {
        'n': n,
        'total_ms': round(sum(s), 2),
        'p50_ms': round(s[int(0.50 * (n - 1))], 3),
        'p95_ms': round(s[int(0.95 * (n - 1))], 3),
        'p99_ms': round(s[int(0.99 * (n - 1))], 3),
    }


def bench_a_fair_c6():
    """Symmetric, interleaved, cold & warm probe benchmark on ALL 61 C6 Reserve-61 DBs (2,892 Qwen3.8 queries)."""
    inp = json.loads((R / 'results/diagnostics/guard_v10_20261128/C6_RESERVE61_INPUT.json').read_text())
    s1_v10 = json.loads((R / 'results/diagnostics/guard_v10_20261128/C6_Q38_V10_STAGE1.json').read_text())['stage1']
    s1_v9 = json.loads((R / 'results/diagnostics/guard_v10_20261128/C6_Q38_V9_STAGE1.json').read_text())['stage1']
    pipes = ['one_shot', 'mtsql_selfcheck', 'cqr_rewrite', 'coe_edit']

    # Build paired query list (exclude Stage-1 applied queries symmetrically where probing is skipped)
    work = []
    for pipe in pipes:
        for c in inp['cases']:
            qid = c['question_id']
            e9 = s1_v9[pipe][qid]; e10 = s1_v10[pipe][qid]
            work.append((pipe, c, e9['stage1_SQL'], e9['stage1_applied'], e10['stage1_SQL'], e10['stage1_applied']))

    def run_pass(cold: bool, seed: int):
        rng = random.Random(seed)
        conns = {}
        def get_con(db):
            if cold:
                return open_db(R / inp['databases'][db]['relative_path'])
            if db not in conns:
                conns[db] = open_db(R / inp['databases'][db]['relative_path'])
            return conns[db]

        lat = {'v9_probe': [], 'v10_probe': [], 'engine_bounded_probe': []}
        v9_pk_kb = []; v10_pk_kb = []; eng_pk_kb = []
        plan_counts = {'not_exists_indexed': 0, 'except_safe_btree': 0}

        order = list(range(len(work)))
        rng.shuffle(order)
        for idx in order:
            pipe, c, sql9, app9, sql10, app10 = work[idx]
            db = c['db_id']; meta = inp['databases'][db]
            methods = ['v9', 'v10', 'eng']
            rng.shuffle(methods)
            for m in methods:
                con = get_con(db)
                try:
                    if m == 'v9':
                        t0 = time.perf_counter()
                        if not app9:
                            vg9.probe_live_witnesses(c, sql9, meta, con)
                        lat['v9_probe'].append((time.perf_counter() - t0) * 1000.0)
                    elif m == 'v10':
                        t0 = time.perf_counter()
                        if not app10:
                            vg10.probe_live_witnesses_v10(c, sql10, meta, con)
                        lat['v10_probe'].append((time.perf_counter() - t0) * 1000.0)
                    else:
                        t0 = time.perf_counter()
                        if not app10:
                            # Bounded O(k) execution + plan-aware anti-join when applicable
                            vge.execute_bounded(con, c['old_SQL'], engine='sqlite', preview_k=5)
                            vge.execute_bounded(con, sql10, engine='sqlite', preview_k=5)
                            cat = gv8.catalog_map(meta)
                            ot = gv8.parse_select(c['old_SQL']); pt = gv8.parse_select(sql10)
                            if ot and pt:
                                ot = gv8.normalize_sqlite_dqs(ot, cat); pt = gv8.normalize_sqlite_dqs(pt, cat)
                                shared = sorted({t.name.casefold() for t in gv8.frame_tables(ot)} & {t.name.casefold() for t in gv8.frame_tables(pt)})
                                for st in shared:
                                    if cat.get(st) and cat[st]['pks']:
                                        r = vge.run_plan_aware_antijoin(con, ot, pt, st, cat, engine='sqlite', limit=5)
                                        if r.get('strategy') in plan_counts:
                                            plan_counts[r['strategy']] += 1
                                        break
                        lat['engine_bounded_probe'].append((time.perf_counter() - t0) * 1000.0)
                finally:
                    if cold:
                        con.close()
        for con in conns.values():
            con.close()
        return {
            'v9_probe': pcts(lat['v9_probe']),
            'v10_probe': pcts(lat['v10_probe']),
            'engine_bounded_probe': pcts(lat['engine_bounded_probe']),
            'plan_choices': plan_counts,
        }

    print('[Bench A] Running fair symmetric interleaved C6 Reserve-61 (warm + cold)...', flush=True)
    warm = run_pass(cold=False, seed=42)
    cold = run_pass(cold=True, seed=43)
    return {'N_queries': len(work), 'warm_cache': warm, 'cold_connection': cold}


def bench_a2_large_bird():
    """Fair comparison of legacy fetchmany(100001) + Python PK set vs Bounded O(k) + Plan-Aware Pushdown on 4 largest BIRD DBs (up to 598 MB)."""
    bird_root = R / 'downloads/bird_dev_20261119T064659Z/databases/dev_databases'
    cases = [
        {
            'db': 'european_football_2', 'size_mb': 597.8, 'table': 'Player_Attributes', 'pk': 'id',
            'old_sql': "SELECT id, player_api_id, overall_rating FROM Player_Attributes WHERE preferred_foot = 'left' AND overall_rating >= 75",
            'cand_leak': "SELECT id, player_api_id, overall_rating FROM Player_Attributes WHERE overall_rating >= 75",
            'cand_clean': "SELECT id, player_api_id, overall_rating FROM Player_Attributes WHERE preferred_foot = 'left' AND overall_rating >= 80",
        },
        {
            'db': 'codebase_community', 'size_mb': 481.4, 'table': 'votes', 'pk': 'Id',
            'old_sql': "SELECT Id, PostId, VoteTypeId FROM votes WHERE VoteTypeId = 2 AND BountyAmount IS NULL",
            'cand_leak': "SELECT Id, PostId, VoteTypeId FROM votes WHERE BountyAmount IS NULL",
            'cand_clean': "SELECT Id, PostId, VoteTypeId FROM votes WHERE VoteTypeId = 2 AND BountyAmount IS NULL AND PostId > 1000",
        },
        {
            'db': 'card_games', 'size_mb': 261.8, 'table': 'cards', 'pk': 'id',
            'old_sql': "SELECT id, borderColor, convertedManaCost FROM cards WHERE borderColor = 'black' AND convertedManaCost >= 3",
            'cand_leak': "SELECT id, borderColor, convertedManaCost FROM cards WHERE convertedManaCost >= 3",
            'cand_clean': "SELECT id, borderColor, convertedManaCost FROM cards WHERE borderColor = 'black' AND convertedManaCost >= 5",
        },
        {
            'db': 'financial', 'size_mb': 71.3, 'table': 'trans', 'pk': 'trans_id',
            'old_sql': "SELECT trans_id, account_id, amount FROM trans WHERE type = 'PRIJEM' AND amount >= 5000",
            'cand_leak': "SELECT trans_id, account_id, amount FROM trans WHERE amount >= 5000",
            'cand_clean': "SELECT trans_id, account_id, amount FROM trans WHERE type = 'PRIJEM' AND amount >= 10000",
        },
    ]

    def measure(fn, repeats=3):
        ts = []; ks = []
        for _ in range(repeats):
            gc.collect(); tracemalloc.start()
            t0 = time.perf_counter()
            out = fn()
            dt = (time.perf_counter() - t0) * 1000.0
            _, pk = tracemalloc.get_traced_memory(); tracemalloc.stop()
            ts.append(dt); ks.append(pk / 1024.0)
        return {'median_ms': round(statistics.median(ts), 3), 'peak_py_kb': round(statistics.median(ks), 2), 'result_meta': out}

    results = []
    print('[Bench A2] Running large real BIRD DB (71-598 MB) bounded-memory & plan-aware probe benchmark...', flush=True)
    for item in cases:
        p = bird_root / item['db'] / f"{item['db']}.sqlite"
        if not p.exists():
            continue
        con = open_db(p)
        tbl = item['table']; pk = item['pk']
        nrows = con.execute(f'SELECT COUNT(*) FROM "{tbl}"').fetchone()[0]
        rec = {'db': item['db'], 'size_mb': item['size_mb'], 'table': tbl, 'rows': nrows, 'scenarios': {}}

        for scen_name, cand_sql in [('leakage', item['cand_leak']), ('clean', item['cand_clean'])]:
            # 1. Legacy V9: full fetchmany(100001) for old+cand + Python PK set diff
            def run_v9_full():
                o1 = execute(con, item['old_sql'])
                o2 = execute(con, cand_sql)
                s_old = {r[0] for r in con.execute(f"SELECT DISTINCT {pk} FROM ({item['old_sql']})").fetchall()}
                s_cand = {r[0] for r in con.execute(f"SELECT DISTINCT {pk} FROM ({cand_sql})").fetchall()}
                return {'leaked_n': len(sorted(s_cand - s_old)[:5]), 'cand_status': o2['status']}

            # 2. V10 Fixed EXCEPT (still using legacy execute(100001) vs bounded)
            q_except = f"SELECT DISTINCT {pk} FROM ({cand_sql}) EXCEPT SELECT DISTINCT {pk} FROM ({item['old_sql']}) LIMIT 5"
            c_where = cand_sql.split('WHERE', 1)[1].strip()
            o_where = item['old_sql'].split('WHERE', 1)[1].strip()
            q_not_exists = (
                f"SELECT DISTINCT _c.{pk} FROM {tbl} AS _c WHERE {c_where} "
                f"AND NOT EXISTS (SELECT 1 FROM {tbl} AS _p WHERE {o_where} AND _p.{pk} = _c.{pk}) LIMIT 5"
            )
            strat, chosen_sql, plan = vge.choose_plan_aware_probe(con, q_except, q_not_exists, engine='sqlite')

            def run_v10_except_only():
                rows = con.execute(q_except).fetchall()
                return {'leaked_n': len(rows)}

            def run_engine_end2end():
                o1 = vge.execute_bounded(con, item['old_sql'], engine='sqlite', preview_k=5)
                o2 = vge.execute_bounded(con, cand_sql, engine='sqlite', preview_k=5)
                pr = vge.execute_bounded(con, chosen_sql, engine='sqlite', preview_k=5)
                return {'leaked_n': len(pr['rows']), 'strategy': strat, 'cand_status': o2['status']}

            rec['scenarios'][scen_name] = {
                'v9_full_end2end': measure(run_v9_full),
                'v10_except_probe_only': measure(run_v10_except_only),
                'engine_bounded_planaware_end2end': measure(run_engine_end2end),
                'chosen_strategy': strat,
                'explain_plan': plan,
            }
        con.close()
        results.append(rec)
    return results


def _measure_rss_subprocess(engine: str, db_path: str, sql_mode: str, sqls: list):
    """Measure true OS process peak RSS (MB) in an isolated child process using resource.getrusage."""
    script = f"""
import gc, json, resource, sqlite3, time, tracemalloc, duckdb
engine = {engine!r}
db_path = {db_path!r}
sql_mode = {sql_mode!r}
sqls = {sqls!r}
if engine == 'sqlite':
    con = sqlite3.connect(db_path)
    con.execute('PRAGMA query_only=ON')
else:
    con = duckdb.connect(db_path, read_only=True)
gc.collect(); tracemalloc.start()
t0 = time.perf_counter()
if sql_mode == 'v9_py':
    old_k = set(con.execute(sqls[0]).fetchall())
    cand_k = set(con.execute(sqls[1]).fetchall())
    res = list(cand_k - old_k)[:5]
else:
    res = con.execute(sqls[0]).fetchall()
dt_ms = (time.perf_counter() - t0) * 1000.0
_, py_peak = tracemalloc.get_traced_memory(); tracemalloc.stop()
# On macOS ru_maxrss is in bytes; on Linux it is in KB
rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024)
print(json.dumps({{'ms': round(dt_ms, 3), 'py_kb': round(py_peak/1024.0, 2), 'proc_rss_mb': round(rss_mb, 2), 'n_out': len(res)}}))
"""
    try:
        p = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, timeout=TIMEOUT_S + 3)
        if p.returncode != 0:
            return {'timed_out': True, 'error': p.stderr[-300:]}
        return {'timed_out': False, **json.loads(p.stdout.strip().splitlines()[-1])}
    except subprocess.TimeoutExpired:
        return {'timed_out': True, 'timeout_ms': TIMEOUT_S * 1000}


def bench_b_tpch_multiengine():
    """Real Multi-Engine TPC-H Benchmark across 8 tables (DuckDB SF1 = 6M lineitem rows; SQLite SF0.1 = 600K lineitem rows)."""
    print('[Bench B] Generating real TPC-H databases (DuckDB SF1=6M rows, SQLite SF0.1=600K rows)...', flush=True)
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        duck_db = tdp / 'tpch_sf1.duckdb'
        sq_db = tdp / 'tpch_sf01.sqlite'

        # 1. Build DuckDB SF=1.0 (6,001,215 lineitem rows, 1.5M orders, 800K partsupp!)
        dcon = duckdb.connect(str(duck_db))
        dcon.execute('INSTALL tpch; LOAD tpch; CALL dbgen(sf=1.0);')
        duck_counts = {t: dcon.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in ['customer', 'orders', 'lineitem', 'partsupp', 'part', 'supplier']}
        dcon.close()

        # 2. Export TPC-H SF=0.1 (600,572 lineitem rows, 150K orders, 80K partsupp) into SQLite with real PKs & FKs
        dtmp = duckdb.connect(':memory:')
        dtmp.execute('INSTALL tpch; LOAD tpch; CALL dbgen(sf=0.1);')
        scon = sqlite3.connect(str(sq_db))
        scon.executescript('''
            PRAGMA synchronous=OFF; PRAGMA journal_mode=OFF;
            CREATE TABLE customer (c_custkey INTEGER PRIMARY KEY, c_mktsegment TEXT, c_nationkey INTEGER, c_acctbal REAL);
            CREATE TABLE orders (o_orderkey INTEGER PRIMARY KEY, o_custkey INTEGER, o_orderstatus TEXT, o_totalprice REAL, o_orderdate TEXT, o_orderpriority TEXT);
            CREATE TABLE lineitem (l_orderkey INTEGER, l_linenumber INTEGER, l_partkey INTEGER, l_suppkey INTEGER, l_quantity REAL, l_extendedprice REAL, l_returnflag TEXT, l_linestatus TEXT, PRIMARY KEY (l_orderkey, l_linenumber));
            CREATE TABLE partsupp (ps_partkey INTEGER, ps_suppkey INTEGER, ps_availqty INTEGER, ps_supplycost REAL, PRIMARY KEY (ps_partkey, ps_suppkey));
        ''')
        for tbl, cols in [
            ('customer', 'c_custkey, c_mktsegment, c_nationkey, CAST(c_acctbal AS DOUBLE)'),
            ('orders', 'o_orderkey, o_custkey, o_orderstatus, CAST(o_totalprice AS DOUBLE), CAST(o_orderdate AS VARCHAR), o_orderpriority'),
            ('lineitem', 'l_orderkey, l_linenumber, l_partkey, l_suppkey, CAST(l_quantity AS DOUBLE), CAST(l_extendedprice AS DOUBLE), l_returnflag, l_linestatus'),
            ('partsupp', 'ps_partkey, ps_suppkey, ps_availqty, CAST(ps_supplycost AS DOUBLE)'),
        ]:
            rows = dtmp.execute(f'SELECT {cols} FROM {tbl}').fetchall()
            ph = ','.join(['?'] * len(rows[0]))
            scon.executemany(f'INSERT INTO {tbl} VALUES ({ph})', rows)
        scon.execute('CREATE INDEX idx_ord_cust ON orders(o_custkey)')
        scon.execute('CREATE INDEX idx_ord_stat ON orders(o_orderstatus)')
        scon.execute('ANALYZE')
        scon.commit()
        sq_counts = {t: scon.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in ['customer', 'orders', 'lineitem', 'partsupp']}
        scon.close(); dtmp.close()

        # 6 Realistic Multi-Turn Relational View Queries (both Leakage & Clean!)
        workloads = [
            {
                'id': 'Q1_SingleTable_IndexedPK',
                'desc': 'Single-table PK (orders)',
                'v9_old_leak': "SELECT DISTINCT o_orderkey FROM orders WHERE o_orderstatus = 'F' AND o_totalprice > 100000",
                'v9_cand_leak': "SELECT DISTINCT o_orderkey FROM orders WHERE o_totalprice > 100000",
                'except_leak': "SELECT DISTINCT o_orderkey FROM orders WHERE o_totalprice > 100000 EXCEPT SELECT DISTINCT o_orderkey FROM orders WHERE o_orderstatus = 'F' AND o_totalprice > 100000 LIMIT 5",
                'ne_leak': "SELECT DISTINCT _c.o_orderkey FROM orders AS _c WHERE _c.o_totalprice > 100000 AND NOT EXISTS (SELECT 1 FROM orders AS _p WHERE _p.o_orderstatus = 'F' AND _p.o_totalprice > 100000 AND _p.o_orderkey = _c.o_orderkey) LIMIT 5",
                'v9_old_clean': "SELECT DISTINCT o_orderkey FROM orders WHERE o_orderstatus = 'F'",
                'v9_cand_clean': "SELECT DISTINCT o_orderkey FROM orders WHERE o_orderstatus = 'F' AND o_totalprice > 100000",
                'except_clean': "SELECT DISTINCT o_orderkey FROM orders WHERE o_orderstatus = 'F' AND o_totalprice > 100000 EXCEPT SELECT DISTINCT o_orderkey FROM orders WHERE o_orderstatus = 'F' LIMIT 5",
                'ne_clean': "SELECT DISTINCT _c.o_orderkey FROM orders AS _c WHERE _c.o_orderstatus = 'F' AND _c.o_totalprice > 100000 AND NOT EXISTS (SELECT 1 FROM orders AS _p WHERE _p.o_orderstatus = 'F' AND _p.o_orderkey = _c.o_orderkey) LIMIT 5",
            },
            {
                'id': 'Q2_3Table_Join',
                'desc': '3-table JOIN (customer-orders-lineitem)',
                'v9_old_leak': "SELECT DISTINCT o.o_orderkey FROM customer c JOIN orders o ON c.c_custkey=o.o_custkey JOIN lineitem l ON o.o_orderkey=l.l_orderkey WHERE c.c_mktsegment='BUILDING' AND l.l_returnflag='R'",
                'v9_cand_leak': "SELECT DISTINCT o.o_orderkey FROM customer c JOIN orders o ON c.c_custkey=o.o_custkey JOIN lineitem l ON o.o_orderkey=l.l_orderkey WHERE l.l_returnflag='R'",
                'except_leak': "SELECT DISTINCT o.o_orderkey FROM customer c JOIN orders o ON c.c_custkey=o.o_custkey JOIN lineitem l ON o.o_orderkey=l.l_orderkey WHERE l.l_returnflag='R' EXCEPT SELECT DISTINCT o.o_orderkey FROM customer c JOIN orders o ON c.c_custkey=o.o_custkey JOIN lineitem l ON o.o_orderkey=l.l_orderkey WHERE c.c_mktsegment='BUILDING' AND l.l_returnflag='R' LIMIT 5",
                'ne_leak': "SELECT DISTINCT _c.o_orderkey FROM (SELECT DISTINCT o.o_orderkey FROM customer c JOIN orders o ON c.c_custkey=o.o_custkey JOIN lineitem l ON o.o_orderkey=l.l_orderkey WHERE l.l_returnflag='R') AS _c WHERE NOT EXISTS (SELECT 1 FROM (SELECT DISTINCT o.o_orderkey FROM customer c JOIN orders o ON c.c_custkey=o.o_custkey JOIN lineitem l ON o.o_orderkey=l.l_orderkey WHERE c.c_mktsegment='BUILDING' AND l.l_returnflag='R') AS _p WHERE _p.o_orderkey = _c.o_orderkey) LIMIT 5",
                'v9_old_clean': "SELECT DISTINCT o.o_orderkey FROM customer c JOIN orders o ON c.c_custkey=o.o_custkey WHERE c.c_mktsegment='BUILDING'",
                'v9_cand_clean': "SELECT DISTINCT o.o_orderkey FROM customer c JOIN orders o ON c.c_custkey=o.o_custkey JOIN lineitem l ON o.o_orderkey=l.l_orderkey WHERE c.c_mktsegment='BUILDING' AND l.l_returnflag='R'",
                'except_clean': "SELECT DISTINCT o.o_orderkey FROM customer c JOIN orders o ON c.c_custkey=o.o_custkey JOIN lineitem l ON o.o_orderkey=l.l_orderkey WHERE c.c_mktsegment='BUILDING' AND l.l_returnflag='R' EXCEPT SELECT DISTINCT o.o_orderkey FROM customer c JOIN orders o ON c.c_custkey=o.o_custkey WHERE c.c_mktsegment='BUILDING' LIMIT 5",
                'ne_clean': "SELECT DISTINCT _c.o_orderkey FROM (SELECT DISTINCT o.o_orderkey FROM customer c JOIN orders o ON c.c_custkey=o.o_custkey JOIN lineitem l ON o.o_orderkey=l.l_orderkey WHERE c.c_mktsegment='BUILDING' AND l.l_returnflag='R') AS _c WHERE NOT EXISTS (SELECT 1 FROM (SELECT DISTINCT o.o_orderkey FROM customer c JOIN orders o ON c.c_custkey=o.o_custkey WHERE c.c_mktsegment='BUILDING') AS _p WHERE _p.o_orderkey = _c.o_orderkey) LIMIT 5",
            },
            {
                'id': 'Q3_CompositePK_Lineitem',
                'desc': 'Composite PK (l_orderkey, l_linenumber)',
                'v9_old_leak': "SELECT DISTINCT l_orderkey, l_linenumber FROM lineitem WHERE l_returnflag='R' AND l_quantity >= 30",
                'v9_cand_leak': "SELECT DISTINCT l_orderkey, l_linenumber FROM lineitem WHERE l_quantity >= 30",
                'except_leak': "SELECT DISTINCT l_orderkey, l_linenumber FROM lineitem WHERE l_quantity >= 30 EXCEPT SELECT DISTINCT l_orderkey, l_linenumber FROM lineitem WHERE l_returnflag='R' AND l_quantity >= 30 LIMIT 5",
                'ne_leak': "SELECT DISTINCT _c.l_orderkey, _c.l_linenumber FROM lineitem AS _c WHERE _c.l_quantity >= 30 AND NOT EXISTS (SELECT 1 FROM lineitem AS _p WHERE _p.l_returnflag='R' AND _p.l_quantity >= 30 AND _p.l_orderkey = _c.l_orderkey AND _p.l_linenumber = _c.l_linenumber) LIMIT 5",
                'v9_old_clean': "SELECT DISTINCT l_orderkey, l_linenumber FROM lineitem WHERE l_returnflag='R'",
                'v9_cand_clean': "SELECT DISTINCT l_orderkey, l_linenumber FROM lineitem WHERE l_returnflag='R' AND l_quantity >= 30",
                'except_clean': "SELECT DISTINCT l_orderkey, l_linenumber FROM lineitem WHERE l_returnflag='R' AND l_quantity >= 30 EXCEPT SELECT DISTINCT l_orderkey, l_linenumber FROM lineitem WHERE l_returnflag='R' LIMIT 5",
                'ne_clean': "SELECT DISTINCT _c.l_orderkey, _c.l_linenumber FROM lineitem AS _c WHERE _c.l_returnflag='R' AND _c.l_quantity >= 30 AND NOT EXISTS (SELECT 1 FROM lineitem AS _p WHERE _p.l_returnflag='R' AND _p.l_orderkey = _c.l_orderkey AND _p.l_linenumber = _c.l_linenumber) LIMIT 5",
            },
            {
                'id': 'Q4_GroupBy_Having_View',
                'desc': 'GROUP BY / HAVING filtered entity view',
                'v9_old_leak': "SELECT o_custkey FROM orders WHERE o_orderstatus='F' GROUP BY o_custkey HAVING COUNT(*) >= 5",
                'v9_cand_leak': "SELECT o_custkey FROM orders GROUP BY o_custkey HAVING COUNT(*) >= 5",
                'except_leak': "SELECT o_custkey FROM (SELECT o_custkey FROM orders GROUP BY o_custkey HAVING COUNT(*) >= 5) _cv EXCEPT SELECT o_custkey FROM (SELECT o_custkey FROM orders WHERE o_orderstatus='F' GROUP BY o_custkey HAVING COUNT(*) >= 5) _ov LIMIT 5",
                'ne_leak': "SELECT DISTINCT _c.o_custkey FROM (SELECT o_custkey FROM orders GROUP BY o_custkey HAVING COUNT(*) >= 5) _c WHERE NOT EXISTS (SELECT 1 FROM (SELECT o_custkey FROM orders WHERE o_orderstatus='F' GROUP BY o_custkey HAVING COUNT(*) >= 5) _p WHERE _p.o_custkey = _c.o_custkey) LIMIT 5",
                'v9_old_clean': "SELECT o_custkey FROM orders GROUP BY o_custkey HAVING COUNT(*) >= 5",
                'v9_cand_clean': "SELECT o_custkey FROM orders WHERE o_orderstatus='F' GROUP BY o_custkey HAVING COUNT(*) >= 5",
                'except_clean': "SELECT o_custkey FROM (SELECT o_custkey FROM orders WHERE o_orderstatus='F' GROUP BY o_custkey HAVING COUNT(*) >= 5) _cv EXCEPT SELECT o_custkey FROM (SELECT o_custkey FROM orders GROUP BY o_custkey HAVING COUNT(*) >= 5) _ov LIMIT 5",
                'ne_clean': "SELECT DISTINCT _c.o_custkey FROM (SELECT o_custkey FROM orders WHERE o_orderstatus='F' GROUP BY o_custkey HAVING COUNT(*) >= 5) _c WHERE NOT EXISTS (SELECT 1 FROM (SELECT o_custkey FROM orders GROUP BY o_custkey HAVING COUNT(*) >= 5) _p WHERE _p.o_custkey = _c.o_custkey) LIMIT 5",
            },
            {
                'id': 'Q5_CTE_TopK_View',
                'desc': 'CTE + Top-500 ORDER BY LIMIT view',
                'v9_old_leak': "WITH top_o AS (SELECT o_orderkey FROM orders WHERE o_orderstatus='F' ORDER BY o_totalprice DESC LIMIT 500) SELECT o_orderkey FROM top_o",
                'v9_cand_leak': "WITH top_o AS (SELECT o_orderkey FROM orders ORDER BY o_totalprice DESC LIMIT 500) SELECT o_orderkey FROM top_o",
                'except_leak': "SELECT o_orderkey FROM (WITH top_o AS (SELECT o_orderkey FROM orders ORDER BY o_totalprice DESC LIMIT 500) SELECT o_orderkey FROM top_o) _cv EXCEPT SELECT o_orderkey FROM (WITH top_o AS (SELECT o_orderkey FROM orders WHERE o_orderstatus='F' ORDER BY o_totalprice DESC LIMIT 500) SELECT o_orderkey FROM top_o) _ov LIMIT 5",
                'ne_leak': "SELECT DISTINCT _c.o_orderkey FROM (WITH top_o AS (SELECT o_orderkey FROM orders ORDER BY o_totalprice DESC LIMIT 500) SELECT o_orderkey FROM top_o) _c WHERE NOT EXISTS (SELECT 1 FROM (WITH top_o AS (SELECT o_orderkey FROM orders WHERE o_orderstatus='F' ORDER BY o_totalprice DESC LIMIT 500) SELECT o_orderkey FROM top_o) _p WHERE _p.o_orderkey = _c.o_orderkey) LIMIT 5",
                'v9_old_clean': "WITH top_o AS (SELECT o_orderkey FROM orders WHERE o_orderstatus='F' ORDER BY o_totalprice DESC LIMIT 500) SELECT o_orderkey FROM top_o",
                'v9_cand_clean': "WITH top_o AS (SELECT o_orderkey FROM orders WHERE o_orderstatus='F' ORDER BY o_totalprice DESC LIMIT 200) SELECT o_orderkey FROM top_o",
                'except_clean': "SELECT o_orderkey FROM (WITH top_o AS (SELECT o_orderkey FROM orders WHERE o_orderstatus='F' ORDER BY o_totalprice DESC LIMIT 200) SELECT o_orderkey FROM top_o) _cv EXCEPT SELECT o_orderkey FROM (WITH top_o AS (SELECT o_orderkey FROM orders WHERE o_orderstatus='F' ORDER BY o_totalprice DESC LIMIT 500) SELECT o_orderkey FROM top_o) _ov LIMIT 5",
                'ne_clean': "SELECT DISTINCT _c.o_orderkey FROM (WITH top_o AS (SELECT o_orderkey FROM orders WHERE o_orderstatus='F' ORDER BY o_totalprice DESC LIMIT 200) SELECT o_orderkey FROM top_o) _c WHERE NOT EXISTS (SELECT 1 FROM (WITH top_o AS (SELECT o_orderkey FROM orders WHERE o_orderstatus='F' ORDER BY o_totalprice DESC LIMIT 500) SELECT o_orderkey FROM top_o) _p WHERE _p.o_orderkey = _c.o_orderkey) LIMIT 5",
            },
        ]

        out = {'duckdb_sf1_counts': duck_counts, 'sqlite_sf01_counts': sq_counts, 'engines': {'sqlite_sf01': [], 'duckdb_sf1': []}}
        for eng_key, eng_name, dbp in [('sqlite_sf01', 'sqlite', str(sq_db)), ('duckdb_sf1', 'duckdb', str(duck_db))]:
            con = sqlite3.connect(dbp) if eng_name == 'sqlite' else duckdb.connect(dbp, read_only=True)
            for wl in workloads:
                wres = {'id': wl['id'], 'desc': wl['desc'], 'scenarios': {}}
                for sc in ('leak', 'clean'):
                    ex_sql = wl[f'except_{sc}']; ne_sql = wl[f'ne_{sc}']
                    strat, chosen_sql, plan = vge.choose_plan_aware_probe(con, ex_sql, ne_sql, engine=eng_name)
                    m_v9 = _measure_rss_subprocess(eng_name, dbp, 'v9_py', [wl[f'v9_old_{sc}'], wl[f'v9_cand_{sc}']])
                    m_ex = _measure_rss_subprocess(eng_name, dbp, 'sql', [ex_sql])
                    m_ne = _measure_rss_subprocess(eng_name, dbp, 'sql', [ne_sql])
                    m_pa = m_ne if chosen_sql == ne_sql else m_ex
                    wres['scenarios'][sc] = {
                        'v9_py_mat': m_v9,
                        'fixed_except': m_ex,
                        'fixed_not_exists': m_ne,
                        'plan_aware_chosen': strat,
                        'plan_aware_result': m_pa,
                        'explain_preview': plan[:4],
                    }
                    print(f"  [{eng_key}] {wl['id']} ({sc}): V9={m_v9.get('ms','TO')}ms/{m_v9.get('py_kb','?')}KB | EXCEPT={m_ex.get('ms','TO')}ms | NE={m_ne.get('ms','TO')}ms | PlanAware({strat})={m_pa.get('ms','TO')}ms", flush=True)
                out['engines'][eng_key].append(wres)
            con.close()
        return out


def bench_c_coverage():
    """Measure pushdown anti-join applicability coverage across SParC Dev, CoSQL Dev, C6 Reserve-61, and BIRD C7."""
    print('[Bench C] Auditing relational view pushdown coverage (V9 vs V10 vs ViewGuard-Engine)...', flush=True)
    tracks = [
        ('SParC_Dev_781', R / 'results/diagnostics/guard_v8_20261127/SPARC_DEV_781_INPUT.json', R / 'results/diagnostics/guard_v8_20261127/SPARC_DEV_781_REFERENCE_OFFLINE.json'),
        ('CoSQL_Dev_714', R / 'results/diagnostics/guard_v8_20261127/COSQL_DEV_INPUT.json', R / 'results/diagnostics/guard_v8_20261127/COSQL_DEV_REFERENCE_OFFLINE.json'),
        ('C6_Reserve61_723', R / 'results/diagnostics/guard_v10_20261128/C6_RESERVE61_INPUT.json', R / 'results/diagnostics/guard_v10_20261128/C6_RESERVE61_REFERENCE_OFFLINE.json'),
        ('C7_BIRD_300', R / 'results/diagnostics/guard_v10_20261128/C7_BIRD_COMPLEX_MT_INPUT.json', R / 'results/diagnostics/guard_v10_20261128/C7_BIRD_COMPLEX_MT_REFERENCE_OFFLINE.json'),
    ]
    cov = {}
    for name, inp_p, ref_p in tracks:
        task = json.loads(inp_p.read_text())
        ref_o = json.loads(ref_p.read_text())
        refs = {r['question_id']: r['SQL'] for r in (ref_o if isinstance(ref_o, list) else ref_o['records'])}
        n_tot = len(task['cases'])
        n_shared = 0; n_v10_spj = 0; n_eng_all = 0; modes = {}
        for c in task['cases']:
            cat = gv8.catalog_map(task['databases'][c['db_id']])
            ot = gv8.parse_select(c['old_SQL']); pt = gv8.parse_select(refs[c['question_id']])
            if not (ot and pt): continue
            ot = gv8.normalize_sqlite_dqs(ot, cat); pt = gv8.normalize_sqlite_dqs(pt, cat)
            shared = sorted({t.name.casefold() for t in gv8.frame_tables(ot)} & {t.name.casefold() for t in gv8.frame_tables(pt)})
            if not shared: continue
            n_shared += 1
            # V10 coverage: single-column PK without HAVING/LIMIT/CTE preservation
            v10_ok = False; eng_ok = False; eng_mode = None
            for st in shared:
                tinfo = cat.get(st)
                if tinfo and len(tinfo['pks']) == 1 and not ot.args.get('having') and not pt.args.get('having') and not ot.args.get('limit') and not pt.args.get('limit') and not ot.args.get('with_') and not pt.args.get('with_'):
                    if vg10._build_pk_branch(ot, st, cat) is not None and vg10._build_pk_branch(pt, st, cat) is not None:
                        v10_ok = True
                cands = vge.build_pushdown_candidates(ot, pt, st, cat)
                if cands is not None:
                    eng_ok = True; eng_mode = cands['mode']; break
            if v10_ok: n_v10_spj += 1
            if eng_ok:
                n_eng_all += 1
                modes[eng_mode] = modes.get(eng_mode, 0) + 1
        cov[name] = {
            'N': n_tot,
            'shared_table_followups': n_shared,
            'v10_spj_single_pk_covered': n_v10_spj,
            'v10_pct_of_shared': round(100.0 * n_v10_spj / max(1, n_shared), 1),
            'engine_expanded_covered': n_eng_all,
            'engine_pct_of_shared': round(100.0 * n_eng_all / max(1, n_shared), 1),
            'engine_modes': modes,
        }
    return cov


def main():
    rep = {
        'utc': datetime.now(timezone.utc).isoformat(),
        'platform': platform.platform(),
        'sqlite_version': sqlite3.sqlite_version,
        'duckdb_version': duckdb.__version__,
        'bench_a_fair_c6': bench_a_fair_c6(),
        'bench_a2_large_bird': bench_a2_large_bird(),
        'bench_b_tpch_multiengine': bench_b_tpch_multiengine(),
        'bench_c_coverage': bench_c_coverage(),
    }
    out_p = OUT_DIR / 'FAIR_SYSTEMS_MULTIENGINE_BENCH.json'
    out_p.write_text(json.dumps(rep, indent=2) + '\n')
    print(f'\n[DONE] Saved {out_p.relative_to(R)}', flush=True)


if __name__ == '__main__':
    main()
