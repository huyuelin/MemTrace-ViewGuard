"""Engineering & Safety Unit Tests for ViewGuard V10.

Verifies:
  1. Strict inertness on OLD_185 non-dialogue tasks (0/121 Stage-1 edits AND 0/121 Stage-2 witnesses).
  2. Native SQL pushdown anti-join (`EXCEPT ... LIMIT 5`) detects partial WHERE-conjunct drops with <=5 leaked PKs.
  3. Intent Drift / Retraction / Same-column Value Replacement NEVER falsely triggers `PUSHDOWN_VIEW_LEAKAGE` or Stage 1.
  4. CoSQL intra-sentence "show X and also Y" does NOT false-trigger Stage-1 AddProj.
  5. CoSQL topic-switch without pronouns does NOT false-trigger `DISJOINT_BASE_TABLES`.
"""
from pathlib import Path
import json, sqlite3, sys

R = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(R / 'research/guard_v10_20261128'))
sys.path.insert(0, str(R / 'research/guard_v4_confirmation_20261125'))
import viewguard_v10 as vg10
from runtime import open_db

META = {
    'catalog': {
        'student': {
            'columns': {
                'stuid': {'type': 'INTEGER', 'pk': 1},
                'name': {'type': 'TEXT', 'pk': 0},
                'major': {'type': 'TEXT', 'pk': 0},
                'age': {'type': 'INTEGER', 'pk': 0},
                'gpa': {'type': 'REAL', 'pk': 0},
            },
            'foreign_keys': [],
        },
        'club': {
            'columns': {
                'clubid': {'type': 'INTEGER', 'pk': 1},
                'clubname': {'type': 'TEXT', 'pk': 0},
            },
            'foreign_keys': [],
        },
    }
}


def make_test_db():
    con = sqlite3.connect(':memory:')
    con.execute('CREATE TABLE student (stuid INTEGER PRIMARY KEY, name TEXT, major TEXT, age INTEGER, gpa REAL)')
    con.execute('CREATE TABLE club (clubid INTEGER PRIMARY KEY, clubname TEXT)')
    con.executemany('INSERT INTO student VALUES (?,?,?,?,?)', [
        (1, 'Alice', 'CS', 21, 3.9),
        (2, 'Bob', 'CS', 19, 3.6),
        (3, 'Carol', 'Math', 22, 3.8),
        (4, 'Dave', 'Math', 20, 3.2),
        (5, 'Eve', 'Physics', 23, 3.9),
    ])
    con.executemany('INSERT INTO club VALUES (?,?)', [(10, 'Chess'), (20, 'Robotics')])
    return con


def main():
    con = make_test_db()
    ev = 'Previous user requests in chronological order (the current request is in question):\n1. List CS students.'

    # Test 1: Partial WHERE drop under continuation -> MUST fire PUSHDOWN_VIEW_LEAKAGE with concrete leaked PKs!
    case_leak = {'question': 'Which of them have age > 20?', 'evidence': ev, 'old_SQL': "SELECT name FROM student WHERE major = 'CS'"}
    cand_leak = "SELECT name FROM student WHERE age > 20"  # Dropped major='CS' while adding age>20!
    w, _, _ = vg10.probe_live_witnesses_v10(case_leak, cand_leak, META, con)
    assert any(x['code'] == 'PUSHDOWN_VIEW_LEAKAGE' for x in w), f'Expected PUSHDOWN_VIEW_LEAKAGE, got {w}'
    w_leak = [x for x in w if x['code'] == 'PUSHDOWN_VIEW_LEAKAGE'][0]
    assert set(w_leak['leaked_pks_limit5']) == {3, 5}, f'Unexpected leaked PKs: {w_leak}'
    assert "major = 'CS'" in ' '.join(w_leak['dropped_prior_predicates']), w_leak

    # Test 2: Properly contained continuation -> MUST NOT fire PUSHDOWN_VIEW_LEAKAGE!
    cand_ok = "SELECT name FROM student WHERE major = 'CS' AND age > 20"
    w2, _, _ = vg10.probe_live_witnesses_v10(case_leak, cand_ok, META, con)
    assert not any(x['code'] == 'PUSHDOWN_VIEW_LEAKAGE' for x in w2), f'False alarm on contained query: {w2}'

    # Test 3: Same-column Value Replacement / Intent Drift ("What about Math students?" or "Actually show Math instead") -> MUST NOT fire!
    for q_drift in ['Actually show Math students instead.', 'What about Math students?', 'Switch to Math major.', 'No longer filter by CS; show age > 20.']:
        c_d = {'question': q_drift, 'evidence': ev, 'old_SQL': "SELECT name FROM student WHERE major = 'CS'"}
        w_d, _, _ = vg10.probe_live_witnesses_v10(c_d, "SELECT name FROM student WHERE major = 'Math'", META, con)
        assert not any(x['code'] == 'PUSHDOWN_VIEW_LEAKAGE' for x in w_d), f'False alarm on drift "{q_drift}": {w_d}'
        s1_d = vg10.apply_symbolic_fast_path_v10(c_d, "SELECT name FROM student WHERE major = 'Math'", META)
        assert not s1_d['changed'], f'Stage-1 false edit on drift "{q_drift}": {s1_d}'

    # Test 4: CoSQL intra-sentence "show X and also Y" -> Stage-1 AddProj MUST NOT fire!
    c_cosql = {'question': 'Show the student name and also their gpa.', 'evidence': ev, 'old_SQL': "SELECT stuid FROM student WHERE major = 'CS'"}
    s1_co = vg10.apply_symbolic_fast_path_v10(c_cosql, "SELECT name, gpa FROM student WHERE major = 'CS'", META)
    assert not s1_co['changed'], f'Stage-1 intra-sentence false edit: {s1_co}'

    # Test 5: CoSQL fresh topic switch to disjoint table without pronouns -> DISJOINT_BASE_TABLES MUST NOT fire!
    c_topic = {'question': 'Show all club names.', 'evidence': ev, 'old_SQL': "SELECT name FROM student WHERE major = 'CS'"}
    w_t, _, _ = vg10.probe_live_witnesses_v10(c_topic, "SELECT clubname FROM club", META, con)
    assert not any(x['code'] == 'DISJOINT_BASE_TABLES' for x in w_t), f'False DISJOINT on topic switch: {w_t}'

    # Test 6: Real disjoint pronoun error ("What are their names?" jumping to club) -> MUST fire DISJOINT_BASE_TABLES!
    c_pron = {'question': 'What are their names?', 'evidence': ev, 'old_SQL': "SELECT stuid FROM student WHERE major = 'CS'"}
    w_p, _, _ = vg10.probe_live_witnesses_v10(c_pron, "SELECT clubname FROM club", META, con)
    assert any(x['code'] == 'DISJOINT_BASE_TABLES' for x in w_p), f'Missed DISJOINT on pronoun: {w_p}'
    con.close()

    # Test 7: Strict inertness on OLD_185 (all 121 non-dialogue cases = 0 Stage-1 edits, 0 Stage-2 witnesses!)
    old185 = json.loads((R / 'results/diagnostics/guard_v8_20261127/CAUSAL185_INPUT.json').read_text())
    conns = {db: open_db(R / m['relative_path']) for db, m in old185['databases'].items()}
    nondial = 0; s1_hits = 0; w_hits = 0
    for c in old185['cases']:
        if not (c.get('evidence') or '').startswith('Previous user requests in chronological order'):
            nondial += 1
            meta = old185['databases'][c['db_id']]
            s1 = vg10.apply_symbolic_fast_path_v10(c, c['draft_SQL'], meta)
            if s1['changed']: s1_hits += 1
            w, _, _ = vg10.probe_live_witnesses_v10(c, c['draft_SQL'], meta, conns[c['db_id']])
            if w: w_hits += 1
    for cx in conns.values(): cx.close()
    assert nondial == 121 and s1_hits == 0 and w_hits == 0, (nondial, s1_hits, w_hits)
    out = {'all_unit_tests_passed': True, 'old185_nondialogue_N': nondial, 'old185_stage1_edits': s1_hits, 'old185_witnesses': w_hits}
    (R / 'results/diagnostics/guard_v10_20261128/V10_UNIT_AND_INERTNESS_TESTS.json').write_text(json.dumps(out, indent=2) + '\n')
    print(json.dumps(out, indent=2))


if __name__ == '__main__':
    main()
