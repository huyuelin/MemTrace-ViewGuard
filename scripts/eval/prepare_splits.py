"""Deterministic zero-leakage partition & V8 clean dev-pool builder.

Strictly separates:
  1) dev_pool_30dbs (30 strictly unseen clean SParC-train DBs -> 360 dev follow-ups)
  2) heldout_clean_30dbs (30 strictly disjoint clean SParC-train DBs -> SEALED, NEVER inspected here)
  3) sparc_dev (official 20 DBs / 781 follow-ups -> SEALED, NEVER inspected here)

Only dev_pool_30dbs SQLite DBs are extracted for V8 mechanism development.
Reference SQL is stored ONLY in *_REFERENCE_OFFLINE.json and never transferred to GPU workers.
"""
from pathlib import Path, PurePosixPath
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib, json, re, sqlite3, zipfile
from sqlglot import exp, parse

R = Path(__file__).resolve().parents[2]
M = R / 'results/diagnostics/guard_v8_20261127'
D = R / 'downloads/guard_v8_dev_pool_20261127'
SALT = 'MemTraceV8Partition20261127'
ARCHIVE = R / 'downloads/guard_v4_confirmation_20261125/sparc_public.zip'
EXPECTED_ARCHIVE_SHA = '016f56bf64848301b32265f7c40fe1051dc7c70135f28e31cd9c5f544dbd995b'


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def norm(s: str) -> str:
    return re.sub('[^a-z0-9]', '', s.casefold())


def hkey(s: str) -> str:
    return sha((SALT + '|' + s).encode())


def canon(sql):
    try:
        ts = [t for t in parse(sql, read='sqlite') if t is not None]
        if len(ts) != 1 or not isinstance(ts[0], (exp.Select, exp.Union, exp.Intersect, exp.Except)):
            return None
        return sha(ts[0].sql(dialect='sqlite', normalize=True).encode())
    except Exception:
        return None


def build_excluded_db_norms():
    old = json.loads((R / 'results/diagnostics/guard_dependency_v7_20261127/DEVELOPMENT_INPUT.json').read_text())
    ex = (
        set(json.loads((R / 'results/diagnostics/guard_v4_confirmation_20261125/DEVELOPMENT_DB_EXCLUSION.json').read_text())['database_names'])
        | set(old['databases'])
        | {'car_1', 'college_1', 'college_2', 'department_store'}
    )
    ex_norm = {norm(s) for s in ex}
    pat = re.compile(rb'"(?:db_id|database|database_name|snapshot_id|db_name|database_id)"\s*:\s*"([^"\n]{1,150})"', re.I)
    for d in [R / 'results/raw/benchmark', R / 'results/raw/manifests']:
        if d.exists():
            for p in d.rglob('*'):
                if p.is_file() and not p.is_symlink():
                    for b in pat.findall(p.read_bytes()):
                        try:
                            ex_norm.add(norm(b.decode('utf8')))
                        except UnicodeDecodeError:
                            pass
    for p in (R / 'results/diagnostics').glob('*/INPUT.json'):
        for b in pat.findall(p.read_bytes()):
            try:
                ex_norm.add(norm(b.decode('utf8')))
            except UnicodeDecodeError:
                pass
    return ex_norm, old


def extract_db_meta(z: zipfile.ZipFile, db: str, dest_dir: Path):
    member = f'sparc/database/{db}/{db}.sqlite'
    if member not in z.namelist():
        return None
    inf = z.getinfo(member)
    pp = PurePosixPath(member)
    assert inf.file_size <= 128 * 1024**2 and not pp.is_absolute() and '..' not in pp.parts
    b = z.read(member)
    assert b.startswith(b'SQLite format 3\x00')
    p = dest_dir / f'{db}.sqlite'
    if p.exists():
        assert p.read_bytes() == b, db
    else:
        p.write_bytes(b)
    con = sqlite3.connect(p.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)
    con.execute('PRAGMA query_only=ON')
    ts = con.execute("SELECT name,sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
    cat = {}
    for table, _ in ts:
        qt = '"' + table.replace('"', '""') + '"'
        cs = con.execute('PRAGMA table_info(' + qt + ')').fetchall()
        cat[table] = {
            'columns': {c[1]: {'type': c[2], 'notnull': bool(c[3]), 'pk': c[5]} for c in cs},
            'foreign_keys': con.execute('PRAGMA foreign_key_list(' + qt + ')').fetchall(),
        }
    con.close()
    return {
        'relative_path': str(p.relative_to(R)),
        'sha256': sha(b),
        'bytes': len(b),
        'catalog': cat,
        'schema_SQL': '\n'.join(s or '' for _, s in ts),
    }


def main():
    M.mkdir(parents=True, exist_ok=True)
    D.mkdir(parents=True, exist_ok=True)
    assert sha(ARCHIVE.read_bytes()) == EXPECTED_ARCHIVE_SHA
    ex_norm, old = build_excluded_db_norms()

    with zipfile.ZipFile(ARCHIVE) as z:
        tr = json.loads(z.read('sparc/train.json'))
        dv = json.loads(z.read('sparc/dev.json'))

        clean_dbs = sorted({x['database_id'] for x in tr if norm(x['database_id']) not in ex_norm}, key=hkey)
        dev_pool_dbs = clean_dbs[:30]
        heldout_clean_dbs = clean_dbs[30:60]
        reserve_dbs = clean_dbs[60:]
        sparc_dev_dbs = sorted({x['database_id'] for x in dv})

        # Verify strict disjointness
        assert not (set(dev_pool_dbs) & set(heldout_clean_dbs))
        assert not (set(dev_pool_dbs) & set(sparc_dev_dbs))
        assert not (set(heldout_clean_dbs) & set(sparc_dev_dbs))

        partition = {
            'utc': datetime.now(timezone.utc).isoformat(),
            'salt': SALT,
            'archive_sha256': EXPECTED_ARCHIVE_SHA,
            'excluded_db_norms_count': len(ex_norm),
            'dev_pool_30dbs': dev_pool_dbs,
            'heldout_clean_30dbs': heldout_clean_dbs,
            'reserve_61dbs': reserve_dbs,
            'official_sparc_dev_20dbs': sparc_dev_dbs,
            'heldout_opened': False,
            'official_sparc_dev_opened': False,
        }
        (M / 'PARTITION_LOCK.json').write_text(json.dumps(partition, indent=2) + '\n')

        # Build DEV_POOL_360 from dev_pool_30dbs ONLY (up to 12 follow-ups per DB, diverse conversations & turns)
        old_hashes = {m['sha256'] for m in old['databases'].values()}
        dev_dbmeta = {}
        total_bytes = 0
        for db in dev_pool_dbs:
            meta = extract_db_meta(z, db, D)
            if meta is None or meta['sha256'] in old_hashes:
                continue
            total_bytes += meta['bytes']
            assert total_bytes <= 512 * 1024**2
            dev_dbmeta[db] = meta

        by_db = defaultdict(list)
        for ix, item in enumerate(tr):
            db = item['database_id']
            if db not in dev_dbmeta:
                continue
            turns = item.get('interaction', [])
            for ti in range(1, len(turns)):
                prev, cur = turns[ti - 1], turns[ti]
                og, ng = canon(prev.get('query')), canon(cur.get('query'))
                if og is None or ng is None:
                    continue
                ev = 'Previous user requests in chronological order (the current request is in question):\n' + '\n'.join(
                    f'{j + 1}. {v["utterance"]}' for j, v in enumerate(turns[:ti])
                )
                by_db[db].append({
                    'db_id': db,
                    'conversation_id': f'train_{ix}',
                    'source_interaction_index': ix,
                    'source_turn_index': ti,
                    'question': cur['utterance'],
                    'evidence': ev,
                    'old_SQL': prev['query'],
                    'reference_SQL': cur['query'],
                    'target_SQL_group': ng,
                    'rank': hkey(f'devpool|{ix}|{ti}|{db}'),
                })

        cases = []
        refs = []
        for db in dev_pool_dbs:
            if db not in dev_dbmeta:
                continue
            # Prefer distinct conversations first, then distinct target SQL groups, up to 12 per DB
            rows = sorted(by_db[db], key=lambda r: r['rank'])
            chosen = []
            seen_conv = set()
            seen_group = set()
            # Pass 1: unique conversation & unique target SQL
            for r in rows:
                if r['conversation_id'] in seen_conv or r['target_SQL_group'] in seen_group:
                    continue
                seen_conv.add(r['conversation_id'])
                seen_group.add(r['target_SQL_group'])
                chosen.append(r)
                if len(chosen) == 12:
                    break
            # Pass 2: if DB has < 12 unique convs, allow additional turns from distinct target SQL groups
            if len(chosen) < 12:
                for r in rows:
                    if r['target_SQL_group'] in seen_group:
                        continue
                    seen_group.add(r['target_SQL_group'])
                    chosen.append(r)
                    if len(chosen) == 12:
                        break
            for r in chosen:
                qid = f'v8dev_{len(cases):03d}'
                c = {k: v for k, v in r.items() if k not in ('reference_SQL', 'rank')}
                c.update(question_id=qid, cohort='sparc_clean_dev_pool_30dbs')
                cases.append(c)
                refs.append({
                    'question_id': qid,
                    'db_id': db,
                    'SQL': r['reference_SQL'],
                    'source': 'official public SParC train clean dev pool; offline only',
                })

    dev_task = {
        'role': 'V8 clean development pool (30 strictly disjoint SParC train DBs; NOT independent confirmation)',
        'utc': datetime.now(timezone.utc).isoformat(),
        'selected_N': len(cases),
        'DBs': len(dev_dbmeta),
        'cases': cases,
        'databases': dev_dbmeta,
        'execution_date_UTC': '2026-11-27',
    }
    (M / 'DEV_POOL_360_INPUT.json').write_text(json.dumps(dev_task, ensure_ascii=False, indent=2) + '\n')
    (M / 'DEV_POOL_360_REFERENCE_OFFLINE.json').write_text(json.dumps({'records': refs}, ensure_ascii=False, indent=2) + '\n')

    # Also copy V7's 185 public inference input (immutable reference) for our causal no-ledger diagnostic
    v7_in = R / 'results/diagnostics/guard_dependency_v7_20261127/DEVELOPMENT_KAP_INFERENCE_INPUT.json'
    (M / 'CAUSAL185_INPUT.json').write_text(v7_in.read_text())

    print(json.dumps({
        'dev_pool_N': len(cases),
        'dev_pool_DBs': len(dev_dbmeta),
        'dev_pool_bytes': total_bytes,
        'unique_convs': len({c['conversation_id'] for c in cases}),
        'heldout_clean_DBs_sealed': len(heldout_clean_dbs),
        'official_sparc_dev_DBs_sealed': len(sparc_dev_dbs),
    }, indent=2))


if __name__ == '__main__':
    main()
