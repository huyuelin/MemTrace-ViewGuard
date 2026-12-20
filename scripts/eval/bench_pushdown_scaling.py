"""P1-4 DBMS Scalability Microbenchmark: Python Full-PK Set Materialization (V9) vs
Native SQL Pushdown Anti-Join Witness Probes (V10: EXCEPT ... LIMIT 5 and NOT EXISTS ... LIMIT 5).

Benchmarks BOTH SQLite (3.50.x) and DuckDB (2.0.x) across table sizes:
  N in {1_000, 10_000, 100_000, 1_000_000} rows,
under BOTH:
  - indexed_pk (PRIMARY KEY + composite index on predicate columns)
  - unindexed  (heap scan without PK/predicate index)
and BOTH:
  - leakage_present (candidate dropped a prior WHERE conjunct -> anti-join early-stops at LIMIT 5!)
  - clean_contained (candidate preserved prior WHERE conjunct -> 0 leaked rows!)

Includes 5-second timeout protection (crucially documenting SQLite's O(N^2) nested-loop trap for
unindexed correlated NOT EXISTS vs O(N log N) EXCEPT ... LIMIT 5!) and captures EXPLAIN QUERY PLAN.
"""
from pathlib import Path
from datetime import datetime, timezone
import gc, json, platform, sqlite3, statistics, tempfile, time, tracemalloc
import duckdb

R = Path(__file__).resolve().parents[2]
OUT = R / 'results/diagnostics/guard_v10_20261128/SCALABILITY_BENCH.json'
OUT.parent.mkdir(parents=True, exist_ok=True)

SIZES = [1_000, 10_000, 100_000, 1_000_000]
REPEATS = 5
TIMEOUT_S = 5.0


def time_and_mem(fn, repeats=REPEATS):
    try:
        res_check = fn()
    except Exception as e:
        return {'timed_out': True, 'error': f'{type(e).__name__}: {e}', 'timeout_ms': TIMEOUT_S * 1000}
    times_ms = []
    peaks_kb = []
    for _ in range(repeats):
        gc.collect()
        tracemalloc.start()
        t0 = time.perf_counter()
        try:
            res = fn()
        except Exception as e:
            tracemalloc.stop()
            return {'timed_out': True, 'error': f'{type(e).__name__}: {e}', 'timeout_ms': TIMEOUT_S * 1000}
        dt_ms = (time.perf_counter() - t0) * 1000.0
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        times_ms.append(dt_ms)
        peaks_kb.append(peak / 1024.0)
    times_ms.sort()
    p95_idx = min(len(times_ms) - 1, int(0.95 * len(times_ms)))
    return {
        'timed_out': False,
        'median_ms': round(statistics.median(times_ms), 3),
        'p95_ms': round(times_ms[p95_idx], 3),
        'min_ms': round(times_ms[0], 3),
        'peak_python_kb': round(statistics.median(peaks_kb), 2),
        'witness_count': len(res_check),
    }


def sqlite_exec_to(con, sql):
    deadline = time.perf_counter() + TIMEOUT_S
    con.set_progress_handler(lambda: 1 if time.perf_counter() > deadline else 0, 50000)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.set_progress_handler(None, 0)


def bench_sqlite(n: int, indexed: bool, tmpdir: Path):
    db_path = tmpdir / f'bench_{n}_{"idx" if indexed else "noidx"}.sqlite'
    con = sqlite3.connect(str(db_path))
    con.executescript('PRAGMA synchronous=OFF; PRAGMA journal_mode=OFF; PRAGMA temp_store=MEMORY;')
    if indexed:
        con.execute('CREATE TABLE orders (order_id INTEGER PRIMARY KEY, region INTEGER, status INTEGER, amount REAL)')
    else:
        con.execute('CREATE TABLE orders (order_id INTEGER, region INTEGER, status INTEGER, amount REAL)')
    con.execute(f'''
        WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt WHERE x < {n})
        INSERT INTO orders(order_id, region, status, amount)
        SELECT x, (x % 10), (x % 5), (x % 1000) * 1.5 FROM cnt
    ''')
    if indexed:
        con.execute('CREATE INDEX idx_reg_stat ON orders(region, status)')
        con.execute('CREATE INDEX idx_stat ON orders(status)')
        con.execute('ANALYZE')
    con.commit()
    con.close()

    ro = sqlite3.connect(db_path.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)
    ro.execute('PRAGMA query_only=ON')

    q_except_leak = (
        'SELECT DISTINCT order_id FROM orders WHERE status = 1 '
        'EXCEPT SELECT DISTINCT order_id FROM orders WHERE region = 1 AND status = 1 LIMIT 5'
    )
    q_not_exists_leak = (
        'SELECT DISTINCT c.order_id FROM orders AS c WHERE c.status = 1 '
        'AND NOT EXISTS (SELECT 1 FROM orders AS p WHERE p.region = 1 AND p.status = 1 AND p.order_id = c.order_id) '
        'LIMIT 5'
    )
    q_except_clean = (
        'SELECT DISTINCT order_id FROM orders WHERE region = 1 AND status = 1 '
        'EXCEPT SELECT DISTINCT order_id FROM orders WHERE region = 1 LIMIT 5'
    )
    q_not_exists_clean = (
        'SELECT DISTINCT c.order_id FROM orders AS c WHERE c.region = 1 AND c.status = 1 '
        'AND NOT EXISTS (SELECT 1 FROM orders AS p WHERE p.region = 1 AND p.order_id = c.order_id) '
        'LIMIT 5'
    )

    def v9_python_leak():
        old_k = {r[0] for r in sqlite_exec_to(ro, 'SELECT DISTINCT order_id FROM orders WHERE region = 1 AND status = 1')}
        cand_k = {r[0] for r in sqlite_exec_to(ro, 'SELECT DISTINCT order_id FROM orders WHERE status = 1')}
        return sorted(cand_k - old_k)[:5]

    def v10_except_leak():
        return [r[0] for r in sqlite_exec_to(ro, q_except_leak)]

    def v10_not_exists_leak():
        return [r[0] for r in sqlite_exec_to(ro, q_not_exists_leak)]

    def v9_python_clean():
        old_k = {r[0] for r in sqlite_exec_to(ro, 'SELECT DISTINCT order_id FROM orders WHERE region = 1')}
        cand_k = {r[0] for r in sqlite_exec_to(ro, 'SELECT DISTINCT order_id FROM orders WHERE region = 1 AND status = 1')}
        return sorted(cand_k - old_k)[:5]

    def v10_except_clean():
        return [r[0] for r in sqlite_exec_to(ro, q_except_clean)]

    def v10_not_exists_clean():
        return [r[0] for r in sqlite_exec_to(ro, q_not_exists_clean)]

    plans = {}
    if n == 1_000_000:
        for nm, q in [('except_leak', q_except_leak), ('not_exists_leak', q_not_exists_leak), ('except_clean', q_except_clean), ('not_exists_clean', q_not_exists_clean)]:
            plans[nm] = [r[3] for r in ro.execute('EXPLAIN QUERY PLAN ' + q).fetchall()]

    res = {
        'leakage_present': {
            'v9_python_materialization': time_and_mem(v9_python_leak),
            'v10_pushdown_except_limit5': time_and_mem(v10_except_leak),
            'v10_pushdown_not_exists_limit5': time_and_mem(v10_not_exists_leak),
        },
        'clean_contained': {
            'v9_python_materialization': time_and_mem(v9_python_clean),
            'v10_pushdown_except_limit5': time_and_mem(v10_except_clean),
            'v10_pushdown_not_exists_limit5': time_and_mem(v10_not_exists_clean),
        },
    }
    if plans:
        res['explain_query_plan_1M'] = plans
    ro.close()
    db_path.unlink(missing_ok=True)
    return res


def bench_duckdb(n: int, indexed: bool):
    con = duckdb.connect(':memory:')
    if indexed:
        con.execute('CREATE TABLE orders (order_id BIGINT PRIMARY KEY, region INTEGER, status INTEGER, amount DOUBLE)')
    else:
        con.execute('CREATE TABLE orders (order_id BIGINT, region INTEGER, status INTEGER, amount DOUBLE)')
    con.execute(f'''
        INSERT INTO orders
        SELECT i AS order_id, (i % 10)::INT AS region, (i % 5)::INT AS status, (i % 1000) * 1.5 AS amount
        FROM range(1, {n + 1}) t(i)
    ''')
    if indexed:
        con.execute('CREATE INDEX idx_reg_stat ON orders(region, status)')

    def v9_python_leak():
        old_k = {r[0] for r in con.execute('SELECT DISTINCT order_id FROM orders WHERE region = 1 AND status = 1').fetchall()}
        cand_k = {r[0] for r in con.execute('SELECT DISTINCT order_id FROM orders WHERE status = 1').fetchall()}
        return sorted(cand_k - old_k)[:5]

    def v10_except_leak():
        return [r[0] for r in con.execute(
            'SELECT DISTINCT order_id FROM orders WHERE status = 1 '
            'EXCEPT SELECT DISTINCT order_id FROM orders WHERE region = 1 AND status = 1 LIMIT 5'
        ).fetchall()]

    def v10_not_exists_leak():
        return [r[0] for r in con.execute(
            'SELECT DISTINCT c.order_id FROM orders AS c WHERE c.status = 1 '
            'AND NOT EXISTS (SELECT 1 FROM orders AS p WHERE p.region = 1 AND p.status = 1 AND p.order_id = c.order_id) '
            'LIMIT 5'
        ).fetchall()]

    def v9_python_clean():
        old_k = {r[0] for r in con.execute('SELECT DISTINCT order_id FROM orders WHERE region = 1').fetchall()}
        cand_k = {r[0] for r in con.execute('SELECT DISTINCT order_id FROM orders WHERE region = 1 AND status = 1').fetchall()}
        return sorted(cand_k - old_k)[:5]

    def v10_except_clean():
        return [r[0] for r in con.execute(
            'SELECT DISTINCT order_id FROM orders WHERE region = 1 AND status = 1 '
            'EXCEPT SELECT DISTINCT order_id FROM orders WHERE region = 1 LIMIT 5'
        ).fetchall()]

    def v10_not_exists_clean():
        return [r[0] for r in con.execute(
            'SELECT DISTINCT c.order_id FROM orders AS c WHERE c.region = 1 AND c.status = 1 '
            'AND NOT EXISTS (SELECT 1 FROM orders AS p WHERE p.region = 1 AND p.order_id = c.order_id) '
            'LIMIT 5'
        ).fetchall()]

    res = {
        'leakage_present': {
            'v9_python_materialization': time_and_mem(v9_python_leak),
            'v10_pushdown_except_limit5': time_and_mem(v10_except_leak),
            'v10_pushdown_not_exists_limit5': time_and_mem(v10_not_exists_leak),
        },
        'clean_contained': {
            'v9_python_materialization': time_and_mem(v9_python_clean),
            'v10_pushdown_except_limit5': time_and_mem(v10_except_clean),
            'v10_pushdown_not_exists_limit5': time_and_mem(v10_not_exists_clean),
        },
    }
    con.close()
    return res


def main():
    report = {
        'utc': datetime.now(timezone.utc).isoformat(),
        'platform': platform.platform(),
        'sqlite_version': sqlite3.sqlite_version,
        'duckdb_version': duckdb.__version__,
        'sizes': SIZES,
        'repeats': REPEATS,
        'timeout_seconds': TIMEOUT_S,
        'sqlite': {'indexed_pk': {}, 'unindexed': {}},
        'duckdb': {'indexed_pk': {}, 'unindexed': {}},
    }
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        for n in SIZES:
            print(f'Benchmarking N={n:,}...', flush=True)
            report['sqlite']['indexed_pk'][str(n)] = bench_sqlite(n, True, tdp)
            report['sqlite']['unindexed'][str(n)] = bench_sqlite(n, False, tdp)
            report['duckdb']['indexed_pk'][str(n)] = bench_duckdb(n, True)
            report['duckdb']['unindexed'][str(n)] = bench_duckdb(n, False)

    OUT.write_text(json.dumps(report, indent=2) + '\n')
    for mode in ('indexed_pk', 'unindexed'):
        for scen in ('leakage_present', 'clean_contained'):
            print(f'\n=== N=1,000,000 ({mode}, {scen}) ===')
            for eng in ('sqlite', 'duckdb'):
                d = report[eng][mode]['1000000'][scen]
                print(' ', eng, {k: ('TIMEOUT' if v['timed_out'] else f"{v['median_ms']}ms / {v['peak_python_kb']}KB") for k, v in d.items()})


if __name__ == '__main__':
    main()
