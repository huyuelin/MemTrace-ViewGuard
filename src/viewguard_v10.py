r"""ViewGuard V10: DBMS-Pushdown Anti-Join Relational Witness Verification & Hybrid Symbolic-Targeted Repair.

Built strictly in its own module (never modifies frozen guard_v8.py or viewguard_v9.py).
Key V10 Database Systems & Relational Algebra upgrades over V9:
  1. Native DBMS-Pushdown Anti-Join Witness Probes (O(1) Python memory, <=5 tuples transferred):
     Replaces V9's full-table Python PK set materialization (`_materialize_entity_keys`) with native SQL
     `EXCEPT ... LIMIT 5` (default; O(N log N) even without indexes, avoiding SQLite's O(N^2) unindexed
     correlated NOT EXISTS trap) pushed directly into SQLite / DuckDB.
  2. Activated Live-DB View Containment Witness (`PUSHDOWN_VIEW_LEAKAGE`: K_t(R) \ K_{t-1}(R) != empty):
     Relaxes V9's overly restrictive `not pt.where` gate to detect partial WHERE-conjunct or restricting-JOIN
     drops under non-override continuations, while strictly respecting explicit Intent Drift / Retraction /
     same-column value Replacement (if column c is re-constrained in q or WHERE_t, never flags replacement!).
  3. Hardened CoSQL / Conversational Boundaries:
     - Stage-1 `AddProj` suppresses intra-sentence multi-column coordination ("show X and also Y").
     - Stage-1 `agg_to_detail` suppresses fresh superlative / ORDER BY LIMIT ranking questions.
     - Stage-2 `DISJOINT_BASE_TABLES` uses zero-scan AST table sets gated on explicit cross-turn anaphora,
       eliminating WoZ topic-switch false alarms.
"""
from pathlib import Path
import re, sys
from sqlglot import exp

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'guard_v8_20261127'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'guard_v4_confirmation_20261125'))
import guard_v8 as gv8
from runtime import execute

VERSION = 'viewguard-v10'

# Comprehensive Intent Drift / Legitimate Retraction / Broadening / Topic-Pivot Gate
EXPLICIT_DRIFT_OR_RETRACT_RE = re.compile(
    r'\b(?:instead|rather|switch|change\s+to|replace|remove|drop|forget|cancel|ignore|'
    r'without|no\s+longer|regardless|actually|never\s*mind|scratch\s+that|start\s+over|'
    r'all\s+\w+|every\s+\w+|besides|other\s+than|different|else|another|'
    r'also\s+include|also\s+show\s+(?:the|those|all)|or|except|not|never|none)\b|'
    r'^\s*(?:what|how)\s+about\b|^\s*now\s+(?:show|list|give|find|what|tell)\b',
    re.I,
)

# Hard retraction / override gate for Stage-1 symbolic fast path (excluding turn_reset & explicit_withdrawal)
STAGE1_HARD_DRIFT_RE = re.compile(
    r'\b(?:instead|rather|switch|replace|forget|cancel|actually|never\s*mind|scratch\s+that|start\s+over)\b',
    re.I,
)

SUPERLATIVE_OR_RANK_RE = re.compile(
    r'\b(?:most|least|highest|lowest|largest|smallest|oldest|youngest|top|first|last|best|worst|maximum|minimum|max|min)\b',
    re.I,
)

EXPLICIT_ANAPHORA_RE = re.compile(
    r'\b(?:of\s+(?:them|those|these)|among\s+(?:them|those|these)|out\s+of\s+(?:them|those|these)|'
    r'them|those|these|their|its|they|his|her|the\s+same|ones?|for\s+it|from\s+it|of\s+that|of\s+this)\b',
    re.I,
)

ELLIPTICAL_CONT_OPENER_RE = re.compile(
    r'^\s*(?:and\s+|also\s+|only\s+|just\s+|which\s+|who\s+|whose\s+|where\s+|with\s+|in\s+|from\s+|'
    r'sort|order|list\s+the|show\s+the|give\s+the|what\s+(?:is|are)\s+the)\b',
    re.I,
)


def apply_symbolic_fast_path_v10(case, incoming_sql, meta):
    """Stage 1 (V10): High-precision algebraic contracts with hardened CoSQL & intent-drift boundaries."""
    q = (case.get('question') or '').strip()
    ct = gv8.compile_contract(case, meta)
    safe_modes = [
        m for m in ct.get('modes', [])
        if m not in ('frame_and_edge_preserve', 'grain_distinct_preserve', 'secondary_multiplicity')
    ]

    # Gate against hard intent drift (unless explicitly compiling turn_reset / explicit_withdrawal!)
    if STAGE1_HARD_DRIFT_RE.search(q) and not any(m in ('turn_reset', 'explicit_withdrawal') for m in safe_modes):
        safe_modes = []

    if safe_modes:
        cat = gv8.catalog_map(meta)
        old_t = gv8.parse_select(case.get('old_SQL') or '')
        cur_t = gv8.parse_select(incoming_sql)
        if old_t: old_t = gv8.normalize_sqlite_dqs(old_t, cat)
        if cur_t: cur_t = gv8.normalize_sqlite_dqs(cur_t, cat)

        # Fix 1a: Suppress AddProj on intra-sentence multi-column coordination ("show X and also Y")
        # or when candidate intentionally dropped prior WHERE without anaphora.
        if 'additive_projection' in safe_modes and cur_t is not None:
            intra_coord = bool(
                re.search(r'\b(?:show|give|list|find|return|what\s+(?:is|are)|tell\s+me)\b.+\band\s+also\b', q, re.I)
                and not re.search(r'\b(?:as\s+well|too)\s*[?.!]*\s*$', q, re.I)
            )
            multi_proj = len(cur_t.expressions) >= 2
            dropped_where_no_anaph = bool(
                old_t and old_t.args.get('where') and not cur_t.args.get('where')
                and not EXPLICIT_ANAPHORA_RE.search(q)
            )
            if (intra_coord and multi_proj) or dropped_where_no_anaph:
                safe_modes = [m for m in safe_modes if m != 'additive_projection']

        # Fix 1b: Suppress agg_to_detail when candidate is a fresh ranking/superlative query
        if 'agg_to_detail' in safe_modes and cur_t is not None:
            if cur_t.args.get('order') or cur_t.args.get('limit') or SUPERLATIVE_OR_RANK_RE.search(q):
                safe_modes = [m for m in safe_modes if m != 'agg_to_detail']

    ct_safe = {**ct, 'modes': safe_modes}
    if not safe_modes:
        ct_safe['status'] = 'unknown' if ct['status'] == 'explicit' else ct['status']
    return gv8.apply_v8(case, incoming_sql, meta, multiplicity_policy=False, contract=ct_safe)


def _build_pk_branch(tree, table_cf, cat):
    """Build `SELECT DISTINCT alias.pk FROM ... [WHERE ...]` branch for pushdown anti-join."""
    ts = gv8.frame_tables(tree)
    target = None
    for tb in ts:
        if tb.name.casefold() == table_cf:
            target = tb
            break
    if target is None:
        return None
    tinfo = cat.get(table_cf)
    if not tinfo or len(tinfo['pks']) != 1:
        return None
    pk_cf = tinfo['pks'][0]
    pk_real = tinfo['columns'][pk_cf][0]
    branch = tree.copy()
    branch.set('expressions', [exp.column(pk_real, table=target.alias_or_name)])
    branch.set('distinct', exp.Distinct())
    branch.set('group', None)
    branch.set('having', None)
    branch.set('order', None)
    branch.set('limit', None)
    branch.set('offset', None)
    return branch


def pushdown_antijoin_leakage(old_t, cand_t, table_cf, cat, con, limit=5):
    """Execute native DBMS pushdown `EXCEPT ... LIMIT k` anti-join probe on live DB D.

    Returns (leaked_keys_list, probe_sql) with O(1) Python memory (at most `limit` tuples returned).
    """
    cand_b = _build_pk_branch(cand_t, table_cf, cat)
    old_b = _build_pk_branch(old_t, table_cf, cat)
    if cand_b is None or old_b is None:
        return [], None
    probe_sql = f"{cand_b.sql(dialect='sqlite')} EXCEPT {old_b.sql(dialect='sqlite')} LIMIT {int(limit)}"
    obs = execute(con, probe_sql)
    if not obs.get('submitted_answer'):
        return [], probe_sql
    leaked = [r[0] for r in obs.get('rows', [])]
    return leaked, probe_sql


def _join_edge_drift(old_t, cur_t, cat):
    """Detect if cur_t switched the FK join edge between a table pair with >=2 declared FKs."""
    if not (old_t and cur_t and old_t.args.get('joins') and cur_t.args.get('joins')):
        return None
    old_edges = gv8.join_edge_sigs(old_t, cat)
    cur_edges = gv8.join_edge_sigs(cur_t, cat)
    by_pair_old = {}
    for a, b in old_edges:
        by_pair_old.setdefault(tuple(sorted([a[0], b[0]])), []).append((a, b))
    for a, b in cur_edges:
        pair = tuple(sorted([a[0], b[0]]))
        if pair in by_pair_old and len(by_pair_old[pair]) == 1 and (a, b) != by_pair_old[pair][0]:
            t1, t2 = pair
            fk_cnt = sum(1 for _, rt, _ in cat[t1]['fks'] if rt == t2) + sum(1 for _, rt, _ in cat[t2]['fks'] if rt == t1)
            if fk_cnt >= 2:
                return {'pair': list(pair), 'previous_edge': list(by_pair_old[pair][0]), 'candidate_edge': [a, b]}
    return None


def _dropped_prior_predicates(old_t, cur_t, q, cat):
    """Identify unaffected prior conjunctive WHERE atoms dropped by cur_t.

    Crucially excludes any prior predicate whose column IS re-constrained in cur_t's WHERE
    or explicitly named in q (protecting legitimate same-column value replacements / intent drift!).
    """
    if not old_t or not old_t.args.get('where'):
        return []
    # Do not treat disjunctive OR trees as simple dropped conjuncts
    if any(isinstance(n, exp.Or) for n in old_t.args['where'].walk()):
        return []
    old_atoms = gv8.and_atoms(old_t.args['where'].this)
    cur_atoms = gv8.and_atoms(cur_t.args['where'].this) if (cur_t and cur_t.args.get('where')) else []
    cur_sigs = {gv8.sig(a, cur_t, cat) for a in cur_atoms}
    cur_cols = set()
    for a in cur_atoms:
        pa = gv8.parse_simple_atom(a, cur_t, cat)
        if pa:
            cur_cols.add(pa[0])
        else:
            for c in a.find_all(exp.Column):
                b = gv8.bind_col(c, cur_t, cat)
                if b:
                    cur_cols.add(b)
    qw = gv8.norm_words(q)
    dropped = []
    for oa in old_atoms:
        sa = gv8.sig(oa, old_t, cat)
        if sa in cur_sigs:
            continue
        pa = gv8.parse_simple_atom(oa, old_t, cat)
        if pa:
            col_pair = pa[0]  # (table_cf, col_cf)
            # If user re-constrained this exact column (e.g. year=2000 -> year=2010), it's a replacement, NOT leakage!
            if col_pair in cur_cols:
                continue
            col_words = gv8.norm_words(col_pair[1])
            if col_words and col_words <= qw:
                continue
            dropped.append(oa.sql(dialect='sqlite'))
        else:
            # Handle IN / LIKE / BETWEEN / IS NOT NULL atoms cleanly
            cols = [gv8.bind_col(c, old_t, cat) for c in oa.find_all(exp.Column)]
            cols = [b for b in cols if b]
            if cols and not any(b in cur_cols for b in cols):
                if not any(gv8.norm_words(b[1]) and gv8.norm_words(b[1]) <= qw for b in cols):
                    dropped.append(oa.sql(dialect='sqlite'))
    return dropped


def probe_live_witnesses_v10(case, candidate_sql, meta, con):
    """Stage 2 (V10): Native DBMS Pushdown Relational Witness Engine.

    Zero Python full-table PK materialization! Returns (witness_list, old_obs_preview, cand_obs_preview).
    """
    q = (case.get('question') or '').strip()
    old_sql = case.get('old_SQL') or ''
    turns = gv8.parse_history(case.get('evidence') or '')
    if not turns:
        return [], [], []  # Proposition 1: strictly inert on non-dialogue tasks!

    cat = gv8.catalog_map(meta)
    old_obs = execute(con, old_sql)
    cand_obs = execute(con, candidate_sql)
    old_rows = old_obs.get('rows', [])
    cand_rows = cand_obs.get('rows', [])

    witnesses = []
    has_drift_or_retract = bool(EXPLICIT_DRIFT_OR_RETRACT_RE.search(q))
    ot = gv8.parse_select(old_sql)
    pt = gv8.parse_select(candidate_sql)
    if ot: ot = gv8.normalize_sqlite_dqs(ot, cat)
    if pt: pt = gv8.normalize_sqlite_dqs(pt, cat)

    # W1: SQL execution error or Empty/NULL collapse (when prior turn was non-empty)
    is_empty_or_null = (len(cand_rows) == 0) or (len(cand_rows) == 1 and all(x is None for x in cand_rows[0]))
    if not cand_obs.get('submitted_answer'):
        witnesses.append({
            'code': 'EXEC_ERROR',
            'detail': f"Candidate SQL failed to execute on SQLite: {cand_obs.get('error')}. Fix syntax/column binding while preserving the conversational view.",
        })
    elif is_empty_or_null and len(old_rows) > 0:
        witnesses.append({
            'code': 'EMPTY_COLLAPSE',
            'detail': (
                f"Previous turn returned {len(old_rows)} row(s) (sample: {old_rows[:3]}), but candidate SQL returns empty/NULL ({cand_rows}). "
                "Check for: (a) row-level unsatisfiable WHERE conjunction on a 1-to-N table (should use INTERSECT), "
                "(b) leaked outer filter alongside a subquery MAX/MIN, (c) wrong string literal casing/value, or (d) over-inherited predicate."
            ),
        })

    # Zero-scan AST table-set analysis for W3 & W4
    old_ts = gv8.frame_tables(ot) if ot else []
    cand_ts = gv8.frame_tables(pt) if pt else []
    old_tset = {t.name.casefold() for t in old_ts}
    cand_tset = {t.name.casefold() for t in cand_ts}
    shared_tables = sorted(old_tset & cand_tset)
    qw = gv8.norm_words(q)

    # W4 (V10 Core): Native DBMS-Pushdown Anti-Join View Containment Witness (PUSHDOWN_VIEW_LEAKAGE)
    # Fires on BOTH full AND partial WHERE-conjunct / restricting-JOIN drops under non-override continuations!
    if (
        ot and pt
        and cand_obs.get('submitted_answer')
        and not is_empty_or_null
        and shared_tables
        and not has_drift_or_retract
    ):
        dropped_preds = _dropped_prior_predicates(ot, pt, q, cat)
        dropped_joins = sorted(old_tset - cand_tset)
        has_anaph = bool(EXPLICIT_ANAPHORA_RE.search(q))
        is_short_ellip = (
            len(q.split()) <= 10
            and bool(ELLIPTICAL_CONT_OPENER_RE.search(q))
            and old_tset <= cand_tset
        )
        # Require either explicit anaphora OR short elliptical continuation on same/extended frame
        # (and for partial WHERE drops, require either explicit anaphora OR exact same base table set!)
        has_cont_cue = has_anaph or (is_short_ellip and bool(dropped_preds))
        # Ensure dropped_joins only counts when there was a genuine prior filter or explicit anaphora (not benign lookup drop)
        meaningful_drop = bool(dropped_preds) or (bool(dropped_joins) and has_anaph and not pt.args.get('where'))
        if has_cont_cue and meaningful_drop:
            # Prefer a shared table with a single-column PK
            for st in shared_tables:
                tinfo = cat.get(st)
                if not tinfo or len(tinfo['pks']) != 1:
                    continue
                leaked, probe_sql = pushdown_antijoin_leakage(ot, pt, st, cat, con, limit=5)
                if leaked:
                    witnesses.append({
                        'code': 'PUSHDOWN_VIEW_LEAKAGE',
                        'entity_table': st,
                        'pk_column': tinfo['columns'][tinfo['pks'][0]][0],
                        'leaked_pks_limit5': leaked,
                        'dropped_prior_predicates': dropped_preds,
                        'dropped_prior_joins': dropped_joins,
                        'pushdown_probe_sql': probe_sql,
                        'detail': (
                            f"DBMS pushdown anti-join (`EXCEPT ... LIMIT 5`) on `{st}` proved live-DB view leakage: "
                            f"candidate returns concrete out-of-view entity key(s) {leaked} absent from the previous turn's view. "
                            + (f"Unaffected prior WHERE predicate(s) dropped: {dropped_preds}. " if dropped_preds else "")
                            + (f"Prior restricting table(s) dropped: {dropped_joins}. " if dropped_joins else "")
                            + "Restore the unaffected prior constraint(s) unless the user explicitly retracted/broadened them."
                        ),
                    })
                    break

    # W3 (Hardened in V10): DISJOINT_BASE_TABLES — zero-scan AST + explicit anaphora gate (eliminates CoSQL topic-switch false alarms!)
    if old_tset and cand_tset and not shared_tables and not has_drift_or_retract:
        has_disjoint_anaph = bool(
            re.search(r'\b(?:them|those|these|their|its|they|his|her|of\s+that|of\s+this|for\s+it|from\s+it|the\s+same)\b', q, re.I)
            or re.match(r'^\s*(?:and\s+)?(?:who|whose|which\s+ones?)\b', q, re.I)
        )
        # Check if candidate table was explicitly introduced as a fresh standalone topic without pronouns
        cand_named_in_q = any(gv8.norm_words(tn) and (gv8.norm_words(tn) & qw) for tn in cand_tset)
        strong_pronoun = bool(re.search(r'\b(?:them|those|these|their|its|they|his|her)\b', q, re.I))
        if has_disjoint_anaph and (strong_pronoun or not cand_named_in_q):
            witnesses.append({
                'code': 'DISJOINT_BASE_TABLES',
                'prior_tables': sorted(old_tset),
                'candidate_tables': sorted(cand_tset),
                'detail': (
                    f"Candidate queries completely disjoint table(s) {sorted(cand_tset)} vs previous turn {sorted(old_tset)} "
                    "despite explicit cross-turn anaphora/continuation. Check if pronouns ('their/those/these/who') actually refer to the previous turn's entity."
                ),
            })

    # W2: Multi-FK Join Edge Drift Witness (exact schema provenance check)
    drift = _join_edge_drift(ot, pt, cat)
    if drift and not has_drift_or_retract:
        witnesses.append({
            'code': 'MULTI_FK_JOIN_EDGE_DRIFT',
            **drift,
            'detail': (
                f"Tables {drift['pair']} have multiple foreign keys between them. Previous turn joined on {drift['previous_edge']}, "
                f"but candidate switched to {drift['candidate_edge']}. Restore the previous FK edge unless the user asked to change role."
            ),
        })

    # W5: Scalar Collapse Witness (prior >1 rows, candidate returns 1 ungrouped aggregate row under plural anaphora)
    if (
        ot and pt
        and len(old_rows) > 1 and len(cand_rows) == 1
        and gv8.has_agg(pt) and not pt.args.get('group')
        and not has_drift_or_retract
        and re.search(r'\b(?:their|each|for\s+them)\b', q, re.I)
        and not re.search(r'\b(?:overall|combined|altogether|in\s+total|total\s+number)\b', q, re.I)
    ):
        witnesses.append({
            'code': 'SCALAR_AGG_COLLAPSE',
            'detail': (
                f"Previous turn returned {len(old_rows)} rows, but candidate returns a single global scalar row ({cand_rows[:1]}) without GROUP BY "
                "despite plural/per-entity phrasing ('their/each/for them'). Verify whether the user wants one aggregate per prior entity (GROUP BY) or a single global aggregate."
            ),
        })

    # W6: Set-Op / Row-Conflict / Negation Structural Witness
    if ot and pt and ot.args.get('where') and pt.args.get('where') and re.search(
        r'\b(?:among\s+(?:them|those|these)|out\s+of\s+(?:them|those|these)|both\b.*\band\b|also\s+(?:include|show)|not\b|never\b)\b',
        q, re.I,
    ):
        old_a = [gv8.parse_simple_atom(a, ot, cat) for a in gv8.and_atoms(ot.args['where'].this)]
        cur_a = [gv8.parse_simple_atom(a, pt, cat) for a in gv8.and_atoms(pt.args['where'].this)]
        old_a = [x for x in old_a if x]; cur_a = [x for x in cur_a if x]
        conflict = any(gv8.is_row_unsatisfiable(p1, p2) for p1 in old_a for p2 in cur_a)
        neq_join = bool(pt.args.get('joins') and any(p[1] == '!=' for p in cur_a))
        add_and = bool(re.search(r'\balso\s+(?:include|show)\b', q, re.I) and isinstance(gv8.bare(pt.args['where'].this), exp.And))
        if conflict or neq_join or add_and:
            witnesses.append({
                'code': 'SETOP_COMPOSITION_WITNESS',
                'row_unsatisfiable_conflict': conflict,
                'negation_over_join': neq_join,
                'additive_conjunction': add_and,
                'detail': (
                    "Relational set-composition anomaly detected between previous WHERE and candidate WHERE: "
                    + ("same-column predicate is row-level unsatisfiable (use INTERSECT over entities instead of dropping prior filter or writing empty AND); " if conflict else "")
                    + ("negation `!=` over a 1-to-N joined child table may fail to exclude entities with multiple child rows (consider EXCEPT / NOT IN); " if neq_join else "")
                    + ("'also include/show' with AND shrinks instead of expanding the entity set (consider OR / UNION)." if add_and else "")
                ),
            })

    return witnesses, old_rows[:5], cand_rows[:5]
