"""Synthetic adversarial & formal property test suite for RelGuard V8 (engineering checks; NOT real held-out tasks).

Covers:
  - Proposition 1 (Inertness): non-dialogue queries, already-satisfied queries, CTE/window/self-join abstention
  - Proposition 2 (Locality & Withdrawal/Override Release): explicit withdrawal, subject switch, pivot ("what about"), TIDE-style negation/replacement
  - Proposition 3 (FK->PK Lossless Extension & GROUP BY Equivalence): AddProj across FK->PK lookup join, fanout>1 rejection
  - Proposition 4 (Row-Unsatisfiability & Scope Leakage): INTERSECT on conflicting values/bounds, UNION/OR on additive inclusion, EXCEPT on M:N junction vs 1:1 subtype abstention, outer-scope > MAX leakage removal, top-1 anti-hardcoding
  - Multi-FK Join Edge Preservation, Per-Entity FK-Grouped Aggregation, 1-to-N DISTINCT preservation, Secondary Policies
"""
import json, sys
from pathlib import Path
from sqlglot import exp, parse_one

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guard_v8 as gv8

SCHEMA = {
    'catalog': {
        'company': {
            'columns': {
                'cid': {'type': 'INT', 'notnull': True, 'pk': 1},
                'name': {'type': 'TEXT', 'notnull': True, 'pk': 0},
                'city': {'type': 'TEXT', 'notnull': False, 'pk': 0},
                'revenue': {'type': 'REAL', 'notnull': False, 'pk': 0},
            },
            'foreign_keys': [],
        },
        'product': {
            'columns': {
                'pid': {'type': 'INT', 'notnull': True, 'pk': 1},
                'pname': {'type': 'TEXT', 'notnull': True, 'pk': 0},
                'price': {'type': 'REAL', 'notnull': False, 'pk': 0},
                'cid': {'type': 'INT', 'notnull': False, 'pk': 0},
            },
            'foreign_keys': [[0, 0, 'company', 'cid', 'cid', 'NO ACTION', 'NO ACTION', 'NONE']],
        },
        'channel': {
            'columns': {
                'ch_id': {'type': 'INT', 'notnull': True, 'pk': 1},
                'name': {'type': 'TEXT', 'notnull': True, 'pk': 0},
            },
            'foreign_keys': [],
        },
        'program': {
            'columns': {
                'pr_id': {'type': 'INT', 'notnull': True, 'pk': 1},
                'title': {'type': 'TEXT', 'notnull': True, 'pk': 0},
            },
            'foreign_keys': [],
        },
        'broadcast': {
            'columns': {
                'ch_id': {'type': 'INT', 'notnull': True, 'pk': 1},
                'pr_id': {'type': 'INT', 'notnull': True, 'pk': 2},
                'slot': {'type': 'TEXT', 'notnull': True, 'pk': 3},
            },
            'foreign_keys': [
                [0, 0, 'channel', 'ch_id', 'ch_id', 'NO ACTION', 'NO ACTION', 'NONE'],
                [1, 0, 'program', 'pr_id', 'pr_id', 'NO ACTION', 'NO ACTION', 'NONE'],
            ],
        },
        'person': {
            'columns': {
                'pid': {'type': 'INT', 'notnull': True, 'pk': 1},
                'name': {'type': 'TEXT', 'notnull': True, 'pk': 0},
            },
            'foreign_keys': [],
        },
        'suspect': {
            'columns': {
                'sid': {'type': 'INT', 'notnull': True, 'pk': 1},
                'pid': {'type': 'INT', 'notnull': True, 'pk': 0},
                'country': {'type': 'TEXT', 'notnull': False, 'pk': 0},
            },
            'foreign_keys': [[0, 0, 'person', 'pid', 'pid', 'NO ACTION', 'NO ACTION', 'NONE']],
        },
        'vote': {
            'columns': {
                'vid': {'type': 'INT', 'notnull': True, 'pk': 1},
                'voter_pid': {'type': 'INT', 'notnull': True, 'pk': 0},
                'winner_pid': {'type': 'INT', 'notnull': True, 'pk': 0},
                'cycle': {'type': 'TEXT', 'notnull': False, 'pk': 0},
            },
            'foreign_keys': [
                [0, 0, 'person', 'voter_pid', 'pid', 'NO ACTION', 'NO ACTION', 'NONE'],
                [1, 0, 'person', 'winner_pid', 'pid', 'NO ACTION', 'NO ACTION', 'NONE'],
            ],
        },
    }
}


def ev(*turns):
    return gv8.HISTORY_PREFIX + '\n' + '\n'.join(f'{i+1}. {t}' for i, t in enumerate(turns))


def run_tests():
    tests = []
    def check(name, cond, detail=''):
        tests.append((name, bool(cond), detail))
        if not cond:
            print(f'FAIL [{name}]: {detail}')

    # 1. Inertness: non-dialogue query untouched
    r = gv8.apply_v8({'question': 'Count companies', 'evidence': '', 'old_SQL': 'SELECT * FROM company'}, 'SELECT COUNT(*) FROM company', SCHEMA)
    check('inert_no_history', not r['changed'] and r['status'] == 'unknown')

    # 2. Inertness: CTE / self-join untouched
    r = gv8.apply_v8({'question': 'Also show city', 'evidence': ev('List company names'), 'old_SQL': 'WITH c AS (SELECT name FROM company) SELECT name FROM c'}, 'SELECT city FROM company', SCHEMA)
    check('inert_cte', not r['changed'])
    r = gv8.apply_v8({'question': 'Also show city', 'evidence': ev('Self join'), 'old_SQL': 'SELECT a.name FROM company a JOIN company b ON a.city = b.city'}, 'SELECT city FROM company', SCHEMA)
    check('inert_self_join', not r['changed'])

    # 3. Subject switch release (TIDE negative)
    r = gv8.apply_v8({'question': 'Instead list all products', 'evidence': ev('List companies in Austin'), 'old_SQL': "SELECT name FROM company WHERE city = 'Austin'"}, 'SELECT pname FROM product', SCHEMA)
    check('release_subject_switch', not r['changed'] and r['status'] == 'release', str(r))

    # 4. Pivot release ("What about...") must not force old WHERE
    r = gv8.apply_v8({'question': 'What about Boston?', 'evidence': ev('List companies in Austin'), 'old_SQL': "SELECT name FROM company WHERE city = 'Austin'"}, "SELECT name FROM company WHERE city = 'Boston'", SCHEMA)
    check('release_pivot_what_about', not r['changed'], str(r))

    # 5. Explicit withdrawal drops named filter, preserves unaffected filter
    r = gv8.apply_v8({'question': 'Remove the city filter', 'evidence': ev('Companies in Austin with revenue > 100'), 'old_SQL': "SELECT name FROM company WHERE city = 'Austin' AND revenue > 100"}, 'SELECT name FROM company', SCHEMA)
    check('explicit_withdrawal_keep_unaffected', r['changed'] and 'revenue > 100' in r['SQL'] and 'Austin' not in r['SQL'], r['SQL'])

    # 6. Turn reset drops later-turn filter, keeps turn-1 filter
    r = gv8.apply_v8({'question': 'Count companies in the first query', 'evidence': ev('Companies with revenue > 100', "Which of those have city 'Austin'?"), 'old_SQL': "SELECT name FROM company WHERE revenue > 100 AND city = 'Austin'"}, "SELECT COUNT(*) FROM company WHERE revenue > 100 AND city = 'Austin'", SCHEMA)
    check('turn_reset_drops_turn2', r['changed'] and 'revenue > 100' in r['SQL'] and 'Austin' not in r['SQL'], r['SQL'])

    # 7. SubScope: inner under-inheritance fixed
    r = gv8.apply_v8({'question': 'Find companies with revenue higher than the largest revenue of those companies', 'evidence': ev('Companies in Austin'), 'old_SQL': "SELECT name FROM company WHERE city = 'Austin'"}, 'SELECT name FROM company WHERE revenue > (SELECT MAX(revenue) FROM company)', SCHEMA)
    check('subscope_inner_restore', r['changed'] and "city = 'Austin'" in r['SQL'] and r['SQL'].count('Austin') == 1, r['SQL'])

    # 8. SubScope: outer-scope leakage (unsatisfiable > MAX) removed!
    r = gv8.apply_v8({'question': 'Find companies with revenue higher than the largest revenue of those companies', 'evidence': ev('Companies in Austin'), 'old_SQL': "SELECT name FROM company WHERE city = 'Austin'"}, "SELECT name FROM company WHERE city = 'Austin' AND revenue > (SELECT MAX(revenue) FROM company WHERE city = 'Austin')", SCHEMA)
    check('subscope_outer_leak_removed', r['changed'] and r['SQL'].count('Austin') == 1, r['SQL'])

    # 9. SetComp: row-unsatisfiable equality refinement -> INTERSECT
    r = gv8.apply_v8({'question': 'Out of those channels, which ones also broadcast at night?', 'evidence': ev('Channels that broadcast in morning'), 'old_SQL': "SELECT c.name FROM channel c JOIN broadcast b ON c.ch_id = b.ch_id WHERE b.slot = 'Morning'"}, "SELECT c.name FROM channel c JOIN broadcast b ON c.ch_id = b.ch_id WHERE b.slot = 'Night'", SCHEMA)
    check('setcomp_intersect_eq', r['changed'] and 'INTERSECT' in r['SQL'] and 'Morning' in r['SQL'] and 'Night' in r['SQL'], r['SQL'])

    # 10. SetComp: row-unsatisfiable numeric interval -> INTERSECT
    r = gv8.apply_v8({'question': 'Among them, which have price less than 100?', 'evidence': ev('Companies with product price > 200'), 'old_SQL': 'SELECT cid FROM product WHERE price > 200'}, 'SELECT cid FROM product WHERE price < 100', SCHEMA)
    check('setcomp_intersect_interval', r['changed'] and 'INTERSECT' in r['SQL'], r['SQL'])

    # 11. SetComp: satisfiable interval refinement (price > 100 AND price < 200) must NOT become INTERSECT!
    r = gv8.apply_v8({'question': 'Among them, which have price less than 200?', 'evidence': ev('Companies with product price > 100'), 'old_SQL': 'SELECT cid FROM product WHERE price > 100'}, 'SELECT cid FROM product WHERE price > 100 AND price < 200', SCHEMA)
    check('setcomp_sat_no_false_intersect', not r['changed'], r['SQL'])

    # 12. SetComp: "both < 100 and > 200" miscompiled as OR -> INTERSECT
    r = gv8.apply_v8({'question': 'Which companies have products both price less than 100 and price more than 200?', 'evidence': ev('List companies'), 'old_SQL': 'SELECT cid FROM product'}, 'SELECT cid FROM product WHERE price < 100 OR price > 200', SCHEMA)
    check('setcomp_both_or_to_intersect', r['changed'] and 'INTERSECT' in r['SQL'], r['SQL'])

    # 13. SetComp: additive row inclusion -> OR / UNION
    r = gv8.apply_v8({'question': 'Also show the companies that have revenue greater than 500', 'evidence': ev('Companies in Austin'), 'old_SQL': "SELECT name FROM company WHERE city = 'Austin'"}, "SELECT name FROM company WHERE city = 'Austin' AND revenue > 500", SCHEMA)
    check('setcomp_additive_or', r['changed'] and ' OR ' in r['SQL'], r['SQL'])

    # 14. SetComp: M:N junction negation -> EXCEPT
    r = gv8.apply_v8({'question': 'What about the programs that are not broadcasted in the morning?', 'evidence': ev('Programs broadcasted in morning'), 'old_SQL': "SELECT p.title FROM program p JOIN broadcast b ON p.pr_id = b.pr_id WHERE b.slot = 'Morning'"}, "SELECT p.title FROM program p JOIN broadcast b ON p.pr_id = b.pr_id WHERE b.slot != 'Morning'", SCHEMA)
    check('setcomp_junction_except', r['changed'] and 'EXCEPT' in r['SQL'], r['SQL'])

    # 15. SetComp: 1:1 subtype negation (suspect -> person) must NOT become EXCEPT!
    r = gv8.apply_v8({'question': 'How about those whose country is not China?', 'evidence': ev('Suspects in China'), 'old_SQL': "SELECT p.name FROM person p JOIN suspect s ON p.pid = s.pid WHERE s.country = 'China'"}, "SELECT p.name FROM person p JOIN suspect s ON p.pid = s.pid WHERE s.country != 'China'", SCHEMA)
    check('setcomp_subtype_no_except', not r['changed'], r['SQL'])

    # 16. AddProj: FK->PK lossless extension + GROUP BY functional dependency!
    r = gv8.apply_v8({'question': 'Also give the name for that company.', 'evidence': ev('Which company ids have at least 3 products?'), 'old_SQL': 'SELECT cid FROM product GROUP BY cid HAVING COUNT(*) >= 3'}, 'SELECT c.name FROM company c JOIN product p ON c.cid = p.cid GROUP BY c.cid HAVING COUNT(*) >= 3', SCHEMA)
    check('addproj_fk_pk_grouped', r['changed'] and 'c.cid' in r['SQL'] and 'c.name' in r['SQL'], r['SQL'])

    # 17. AddProj: additive aggregate (max + min as well)
    r = gv8.apply_v8({'question': 'Please show the minimum price as well.', 'evidence': ev('Max price of products'), 'old_SQL': 'SELECT MAX(price) FROM product'}, 'SELECT MIN(price) FROM product', SCHEMA)
    check('addproj_agg', r['changed'] and 'MAX(' in r['SQL'].upper() and 'MIN(' in r['SQL'].upper(), r['SQL'])

    # 18. ViewContain: per-entity FK-grouped aggregate
    r = gv8.apply_v8({'question': 'What are their average prices?', 'evidence': ev('List all companies'), 'old_SQL': 'SELECT name FROM company'}, 'SELECT AVG(price) FROM product', SCHEMA)
    check('per_entity_fk_agg', r['changed'] and 'JOIN' in r['SQL'] and 'GROUP BY' in r['SQL'], r['SQL'])

    # 19. ViewContain: multi-FK join edge preservation
    r = gv8.apply_v8({'question': 'What is their average age?', 'evidence': ev('People who received winner votes'), 'old_SQL': "SELECT p.name FROM person p JOIN vote v ON p.pid = v.winner_pid WHERE v.cycle = 'Spring'"}, "SELECT p.name FROM person p JOIN vote v ON p.pid = v.voter_pid WHERE v.cycle = 'Spring'", SCHEMA)
    check('multi_fk_join_edge', r['changed'] and 'winner_pid' in r['SQL'] and 'voter_pid' not in r['SQL'], r['SQL'])

    # 20. ViewContain: multi-table agg-to-detail view unfolding
    r = gv8.apply_v8({'question': 'What are the company names?', 'evidence': ev('How many companies have a product priced over 500?'), 'old_SQL': 'SELECT COUNT(*) FROM company c JOIN product p ON c.cid = p.cid WHERE p.price > 500'}, 'SELECT name FROM company', SCHEMA)
    check('agg_to_detail_multitable', r['changed'] and 'JOIN' in r['SQL'] and '500' in r['SQL'], r['SQL'])

    # 21. ViewContain: fresh "How many companies are there?" without anaphora must NOT restore old WHERE!
    r = gv8.apply_v8({'question': 'How many companies are there?', 'evidence': ev('Companies in Austin'), 'old_SQL': "SELECT name FROM company WHERE city = 'Austin'"}, 'SELECT COUNT(*) FROM company', SCHEMA)
    check('fresh_count_no_false_restore', not r['changed'], r['SQL'])

    # 22. SubScope: anti-hardcode top-1 with GROUP BY & column qualification!
    r = gv8.apply_v8({'question': 'Show its id and name.', 'evidence': ev('Company id with most products'), 'old_SQL': 'SELECT cid FROM product GROUP BY cid ORDER BY COUNT(*) DESC LIMIT 1'}, 'SELECT cid, name FROM company WHERE cid = 42', SCHEMA)
    check('anti_hardcode_top1', r['changed'] and '42' not in r['SQL'] and 'GROUP BY' in r['SQL'] and 'LIMIT 1' in r['SQL'] and 'company.cid' in r['SQL'], r['SQL'])

    # 23. GrainPres: 1-to-N DISTINCT preservation
    r = gv8.apply_v8({'question': 'What are their names?', 'evidence': ev('How many distinct companies have products?'), 'old_SQL': 'SELECT COUNT(DISTINCT c.cid) FROM company c JOIN product p ON c.cid = p.cid'}, 'SELECT c.name FROM company c JOIN product p ON c.cid = p.cid', SCHEMA)
    check('grain_1toN_distinct', r['changed'] and 'DISTINCT' in r['SQL'], r['SQL'])

    # 24. Secondary policy off by default, on when enabled
    r0 = gv8.apply_v8({'question': 'Show the company names for them', 'evidence': ev('Count products priced > 100'), 'old_SQL': 'SELECT COUNT(*) FROM product WHERE price > 100'}, 'SELECT DISTINCT c.name FROM product p JOIN company c ON p.cid = c.cid WHERE p.price > 100', SCHEMA, multiplicity_policy=False)
    r1 = gv8.apply_v8({'question': 'Show the company names for them', 'evidence': ev('Count products priced > 100'), 'old_SQL': 'SELECT COUNT(*) FROM product WHERE price > 100'}, 'SELECT DISTINCT c.name FROM product p JOIN company c ON p.cid = c.cid WHERE p.price > 100', SCHEMA, multiplicity_policy=True)
    check('secondary_policy_separated', (not r0['changed']) and r1['changed'] and 'DISTINCT' not in r1['SQL'], f'{r0["changed"]} / {r1["SQL"]}')

    passed = sum(1 for _, ok, _ in tests if ok)
    print(f'Engineering property tests: {passed}/{len(tests)} passed')
    assert passed == len(tests), f'Failed {len(tests) - passed} tests'


if __name__ == '__main__':
    run_tests()
