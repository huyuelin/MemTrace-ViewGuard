"""RelGuard (V8): Relational Context Contract Compiler & Bounded Minimal Repair Engine.

Purely public inputs: (question, chronological evidence, old_SQL, schema catalog).
Zero dataset IDs, zero gold queries, zero DB I/O, zero network, zero outcome routing.

Six formal relational contract families (primary, deterministic):
  1. ViewContain  : Unified view-unfolding & containment (turn reset, explicit withdrawal,
                    multi-table agg-to-detail & detail-to-count, aggregate over joined view,
                    elliptical filter base-table/join-edge/predicate preservation,
                    per-entity FK-grouped aggregation, top-1 anti-hardcoding).
  2. SetComp      : Row-level unsatisfiability -> INTERSECT, additive row expansion -> OR/UNION,
                    1-to-N child negation -> EXCEPT anti-join.
  3. SubScope     : Nested scalar subset scope preservation AND outer-scope leakage
                    (mathematically unsatisfiable outer/inner same-filter > MAX / < MIN) repair.
  4. AddProj      : Schema-certified additive projection over flat frames, aggregates, AND
                    FK->PK lossless-join equivalence classes + GROUP BY functional dependencies.
  5. GrainPres    : 1-to-N join fan-out DISTINCT preservation when prior turn established
                    deduplicated entities (COUNT(DISTINCT pk) / SELECT DISTINCT).
  6. SafeCommit   : Parse validation, unique schema binding, untouched-clause invariance,
                    explicit override/release abstention (UNKNOWN -> verbatim incoming SQL).

Optional Secondary Policy (multiplicity_policy=True, reported separately from primary):
  - Entity-bag lookup-join DISTINCT removal & per-entity attribute vs implicit SUM.

Also exports `ordinary_carryover_v8`: a fair, same-ledger simple flat structural patch control.
"""
from collections import defaultdict
import re
from sqlglot import exp, parse, parse_one

VERSION = 'relguard-v8'
HISTORY_PREFIX = 'Previous user requests in chronological order (the current request is in question):'
CLAUSES = ('from_', 'joins', 'where', 'group', 'having', 'expressions', 'order', 'limit', 'offset', 'distinct')
STOP = {
    'the', 'a', 'an', 'of', 'for', 'is', 'are', 'was', 'were', 'be', 'been', 'and', 'or', 'to',
    'me', 'please', 'show', 'give', 'list', 'return', 'find', 'tell', 'get', 'what', 'which',
    'who', 'their', 'these', 'those', 'its', 'them', 'that', 'this', 'also', 'too', 'with',
    'all', 'each', 'every', 'in', 'on', 'at', 'by', 'from', 'as', 'well', 'there', 'how', 'many',
}
OVERRIDE_RE = re.compile(
    r'\b(?:instead|rather\s+than|switch\s+to|change\s+(?:the\s+)?(?:subject|entity)|replace|no\s+longer|regardless\s+of|forget|ignore)\b',
    re.I,
)
PIVOT_RE = re.compile(
    r'^\s*(?:what|how)\s+about\b',
    re.I,
)
WITHDRAW_RE = re.compile(
    r'\b(?:remove|drop|cancel|ignore|without|no\s+longer|regardless\s+of)\b(?P<target>.*)',
    re.I,
)
TURN_RESET_RE = re.compile(
    r'\b(?:first|initial|original)\s+(?:query|question|request)\b',
    re.I,
)


# ---------------- Basic AST & Schema Utilities ----------------

def norm_words(text: str):
    if not text:
        return set()
    ws = re.findall(r'[a-z0-9]+', text.casefold())
    out = set()
    for w in ws:
        if len(w) > 3 and w.endswith('ies'):
            w = w[:-3] + 'y'
        elif len(w) > 3 and w.endswith('s') and not w.endswith('ss'):
            w = w[:-1]
        if w not in STOP:
            out.add(w)
    return out


def parse_history(evidence: str):
    if not isinstance(evidence, str) or not evidence.startswith(HISTORY_PREFIX):
        return []
    found = re.findall(r'^([1-9]\d*)\. (.*?)(?=^[1-9]\d*\. |\Z)', evidence[len(HISTORY_PREFIX):], re.M | re.S)
    if [int(i) for i, _ in found] != list(range(1, len(found) + 1)):
        return []
    return [s.strip() for _, s in found]


def parse_select(sql: str):
    if not isinstance(sql, str) or not sql.strip():
        return None
    try:
        ts = [t for t in parse(sql, read='sqlite') if t is not None]
    except Exception:
        return None
    if len(ts) != 1 or not isinstance(ts[0], exp.Select) or ts[0].args.get('with_'):
        return None
    return ts[0]


def parse_any_read_only(sql: str):
    if not isinstance(sql, str) or not sql.strip():
        return None
    try:
        ts = [t for t in parse(sql, read='sqlite') if t is not None]
    except Exception:
        return None
    if len(ts) != 1 or not isinstance(ts[0], (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        return None
    return ts[0]


def bare(n):
    while isinstance(n, (exp.Paren, exp.Alias)):
        n = n.this
    return n


def and_atoms(node):
    if node is None:
        return []
    n = bare(node)
    if isinstance(n, exp.And):
        return and_atoms(n.this) + and_atoms(n.expression)
    return [n]


def catalog_map(meta):
    out = {}
    for tname, info in (meta.get('catalog') or {}).items():
        cols = {c.casefold(): (c, v) for c, v in (info.get('columns') or {}).items()}
        pks = [c.casefold() for c, v in (info.get('columns') or {}).items() if v.get('pk')]
        fks = []
        for f in (info.get('foreign_keys') or []):
            # SQLite PRAGMA foreign_key_list: (id, seq, table, from, to, on_update, on_delete, match)
            if len(f) >= 5 and f[2] and f[3] and f[4]:
                fks.append((str(f[3]).casefold(), str(f[2]).casefold(), str(f[4]).casefold()))
        out[tname.casefold()] = {'name': tname, 'columns': cols, 'pks': pks, 'fks': fks}
    return out


def frame_tables(tree):
    if not isinstance(tree, exp.Select):
        return []
    f = tree.args.get('from_')
    if not f or not isinstance(f.this, exp.Table):
        return []
    ts = [f.this]
    for j in tree.args.get('joins') or []:
        if not isinstance(j.this, exp.Table):
            return []
        ts.append(j.this)
    if len({t.name.casefold() for t in ts}) != len(ts):
        return []  # reject self-joins from occurrence-ambiguous frame ops
    return ts


def is_flat_select(tree):
    if not isinstance(tree, exp.Select):
        return False
    if not frame_tables(tree):
        return False
    if len(list(tree.find_all(exp.Select))) != 1:
        return False
    for e in tree.expressions:
        for n in e.walk():
            if isinstance(n, exp.Window):
                return False
    return True


def bind_col(col, scope, cat):
    if not isinstance(col, exp.Column) or isinstance(col.this, exp.Star):
        return None
    ts = frame_tables(scope)
    if not ts:
        return None
    hits = []
    for t in ts:
        if col.table and col.table.casefold() != t.alias_or_name.casefold():
            continue
        tinfo = cat.get(t.name.casefold())
        if tinfo and col.name.casefold() in tinfo['columns']:
            hits.append((t.name.casefold(), col.name.casefold()))
    return hits[0] if len(hits) == 1 else None


def normalize_sqlite_dqs(tree, cat):
    """Convert SQLite double-quoted string literals that aren't columns into proper string literals."""
    tree = tree.copy()
    for scope in tree.find_all(exp.Select):
        for c in list(scope.find_all(exp.Column)):
            if c.find_ancestor(exp.Select) is not scope:
                continue
            if not c.table and c.this.args.get('quoted') and bind_col(c, scope, cat) is None:
                if any(c.name.casefold() in tinfo['columns'] for tinfo in cat.values()):
                    continue
                c.replace(exp.Literal.string(c.name))
    return tree


def sig(n, scope, cat):
    if n is None:
        return None
    if isinstance(n, list):
        return tuple(sig(x, scope, cat) for x in n)
    if isinstance(n, exp.Paren):
        return sig(n.this, scope, cat)
    if isinstance(n, exp.Column):
        b = bind_col(n, scope, cat)
        if not b:
            return ('raw_col', n.table.casefold() if n.table else '', n.name.casefold())
        return ('col', b[0], b[1])
    if isinstance(n, exp.Table):
        return ('table', n.name.casefold())
    if isinstance(n, exp.Literal):
        raw = str(n.this)
        if n.is_number:
            try:
                return ('num', float(raw))
            except ValueError:
                pass
        else:
            # SQLite numeric affinity: '2011' vs 2011 on numeric comparisons
            try:
                if re.fullmatch(r'-?\d+(?:\.\d+)?', raw.strip()):
                    return ('num', float(raw.strip()))
            except ValueError:
                pass
        return ('lit', bool(n.is_string), raw.casefold() if n.is_string else raw)
    if isinstance(n, exp.Identifier):
        return ('id', n.name.casefold())
    if isinstance(n, exp.Expression):
        # Canonicalize symmetric binary comparisons (EQ, NEQ)
        if isinstance(n, (exp.EQ, exp.NEQ)):
            a, b = sig(n.this, scope, cat), sig(n.expression, scope, cat)
            pair = tuple(sorted([a, b], key=repr))
            return (type(n).__name__, pair)
        return (
            type(n).__name__,
            tuple((k, sig(v, scope, cat)) for k, v in sorted(n.args.items()) if v is not None and k != 'alias'),
        )
    return n


def rebind_expr(node, src_scope, dst_scope, cat, equiv_map=None):
    """Rebind columns from src_scope to dst_scope, optionally via join equivalence classes."""
    dst_tabs = frame_tables(dst_scope)
    dst_by_name = {t.name.casefold(): t for t in dst_tabs}

    def move(c):
        if not isinstance(c, exp.Column) or isinstance(c.this, exp.Star):
            return c
        b = bind_col(c, src_scope, cat)
        if b is None:
            raise ValueError(f'unbound source col: {c.sql()}')
        t_cf, c_cf = b
        if t_cf in dst_by_name:
            t_node = dst_by_name[t_cf]
            real_col = cat[t_cf]['columns'][c_cf][0]
            return exp.column(real_col, table=t_node.alias_or_name)
        if equiv_map and b in equiv_map:
            for alt_t, alt_c in equiv_map[b]:
                if alt_t in dst_by_name:
                    t_node = dst_by_name[alt_t]
                    real_col = cat[alt_t]['columns'][alt_c][0]
                    return exp.column(real_col, table=t_node.alias_or_name)
        raise ValueError(f'unmapped target col: {b}')

    return node.transform(move, copy=True)


def has_agg(node):
    return any(isinstance(n, exp.AggFunc) for n in node.walk())


def is_count_star_or_distinct(tree):
    if not isinstance(tree, exp.Select) or len(tree.expressions) != 1:
        return False
    e = bare(tree.expressions[0])
    return isinstance(e, exp.Count)


def join_equiv_classes(tree, cat):
    """Build equivalence classes of bound columns equated by INNER JOIN ON conditions."""
    parent = {}
    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for j in tree.args.get('joins') or []:
        side = (j.args.get('side') or '').upper()
        if side in ('LEFT', 'RIGHT', 'FULL'):
            continue
        on = j.args.get('on')
        if not on:
            continue
        for term in and_atoms(on):
            if isinstance(term, exp.EQ) and isinstance(term.this, exp.Column) and isinstance(term.expression, exp.Column):
                ba, bb = bind_col(term.this, tree, cat), bind_col(term.expression, tree, cat)
                if ba and bb:
                    union(ba, bb)
    groups = defaultdict(set)
    for k in list(parent):
        groups[find(k)].add(k)
    return {k: groups[find(k)] for k in parent}


def is_fk_to_single_pk_join(src_table_cf, src_col_cf, dst_table_cf, dst_col_cf, cat):
    """Check if joining dst onto src via src.src_col = dst.dst_col is a declared FK -> sole PK lookup (fanout <= 1)."""
    sinfo = cat.get(src_table_cf)
    dinfo = cat.get(dst_table_cf)
    if not sinfo or not dinfo:
        return False
    if dinfo['pks'] != [dst_col_cf]:
        return False
    return any(fc == src_col_cf and rt == dst_table_cf and rc == dst_col_cf for fc, rt, rc in sinfo['fks'])


def is_lossless_extension(old_tree, new_tree, cat):
    """True iff new_tree's table set is old_tree's table set plus 0+ FK->PK lookup joins (fanout <= 1)."""
    ot = frame_tables(old_tree)
    nt = frame_tables(new_tree)
    if not ot or not nt:
        return False
    old_names = {t.name.casefold() for t in ot}
    new_names = {t.name.casefold() for t in nt}
    if not old_names <= new_names:
        return False
    if old_names == new_names:
        return True
    # Check that every extra table in new_tree is reached from already-covered tables via FK->PK (fanout <= 1)
    covered = set(old_names)
    # Collect all equality pairs in new_tree's joins
    eq_edges = []
    for j in new_tree.args.get('joins') or []:
        side = (j.args.get('side') or '').upper()
        if side not in ('', 'INNER', 'LEFT'):
            return False
        on = j.args.get('on')
        if not on:
            return False
        for term in and_atoms(on):
            if isinstance(term, exp.EQ) and isinstance(term.this, exp.Column) and isinstance(term.expression, exp.Column):
                ba, bb = bind_col(term.this, new_tree, cat), bind_col(term.expression, new_tree, cat)
                if ba and bb:
                    eq_edges.append((ba, bb))
    changed = True
    while changed and covered < new_names:
        changed = False
        for (ta, ca), (tb, cb) in eq_edges:
            if ta in covered and tb not in covered and is_fk_to_single_pk_join(ta, ca, tb, cb, cat):
                covered.add(tb); changed = True
            elif tb in covered and ta not in covered and is_fk_to_single_pk_join(tb, cb, ta, ca, cat):
                covered.add(ta); changed = True
    return covered == new_names


def same_table_set(a, b):
    ta, tb = frame_tables(a), frame_tables(b)
    return bool(ta and tb and {t.name.casefold() for t in ta} == {t.name.casefold() for t in tb})


def join_edge_sigs(tree, cat):
    """Canonical set of join equality pairs (ignoring direction & aliases)."""
    edges = set()
    for j in tree.args.get('joins') or []:
        on = j.args.get('on')
        if not on:
            continue
        for term in and_atoms(on):
            if isinstance(term, exp.EQ) and isinstance(term.this, exp.Column) and isinstance(term.expression, exp.Column):
                ba, bb = bind_col(term.this, tree, cat), bind_col(term.expression, tree, cat)
                if ba and bb:
                    edges.add(tuple(sorted([ba, bb])))
    return edges


def same_frame(a, b, cat):
    return same_table_set(a, b) and join_edge_sigs(a, cat) == join_edge_sigs(b, cat)


# ---------------- Algebraic Satisfiability Checker ----------------

def parse_simple_atom(atom, scope, cat):
    """Extract (bound_col, op_str, value, is_num) from a simple comparison atom."""
    a = bare(atom)
    op_map = {exp.EQ: '=', exp.NEQ: '!=', exp.GT: '>', exp.GTE: '>=', exp.LT: '<', exp.LTE: '<='}
    flip = {'=': '=', '!=': '!=', '>': '<', '>=': '<=', '<': '>', '<=': '>='}
    if type(a) not in op_map:
        return None
    op = op_map[type(a)]
    lhs, rhs = bare(a.this), bare(a.expression)
    if isinstance(lhs, exp.Column) and isinstance(rhs, exp.Literal):
        b = bind_col(lhs, scope, cat)
        if not b:
            return None
        if rhs.is_number:
            try:
                return (b, op, float(str(rhs.this)), True)
            except ValueError:
                return None
        return (b, op, str(rhs.this).casefold(), False)
    if isinstance(rhs, exp.Column) and isinstance(lhs, exp.Literal):
        b = bind_col(rhs, scope, cat)
        if not b:
            return None
        op = flip[op]
        if lhs.is_number:
            try:
                return (b, op, float(str(lhs.this)), True)
            except ValueError:
                return None
        return (b, op, str(lhs.this).casefold(), False)
    return None


def is_row_unsatisfiable(p1, p2):
    """Provable single-tuple unsatisfiability for two simple predicates on the same column."""
    if not p1 or not p2 or p1[0] != p2[0]:
        return False
    _, op1, v1, num1 = p1
    _, op2, v2, num2 = p2
    if op1 == '=' and op2 == '=' and v1 != v2:
        return True
    if (op1 == '=' and op2 == '!=' and v1 == v2) or (op1 == '!=' and op2 == '=' and v1 == v2):
        return True
    if num1 and num2:
        # Interval check: compute lower/upper bounds
        lo, lo_inc = float('-inf'), False
        hi, hi_inc = float('inf'), False
        for op, v in [(op1, v1), (op2, v2)]:
            if op == '=':
                if v > lo or (v == lo and not lo_inc): lo, lo_inc = v, True
                if v < hi or (v == hi and not hi_inc): hi, hi_inc = v, True
            elif op == '>':
                if v >= lo: lo, lo_inc = v, False
            elif op == '>=':
                if v > lo: lo, lo_inc = v, True
            elif op == '<':
                if v <= hi: hi, hi_inc = v, False
            elif op == '<=':
                if v < hi: hi, hi_inc = v, True
        if lo > hi or (lo == hi and not (lo_inc and hi_inc)):
            return True
    return False


# ---------------- Dependency Ledger & Turn Lineage ----------------

def build_ledger(old_tree, cat, turns):
    ledger = []
    for key in CLAUSES:
        node = old_tree.args.get(key)
        nodes = node if isinstance(node, list) else ([node] if node is not None else [])
        if key == 'where' and node is not None:
            nodes = and_atoms(node.this)
        for i, n in enumerate(nodes):
            cols = []
            for c in n.find_all(exp.Column):
                b = bind_col(c, old_tree, cat)
                if b:
                    cols.append(b)
            cols = sorted(set(cols))
            lits = [str(x.this) for x in n.find_all(exp.Literal)]
            licenses = []
            for ti, turn in enumerate(turns):
                tw = norm_words(turn)
                col_hit = any(norm_words(col_name) and norm_words(col_name) <= tw for _, col_name in cols)
                lit_hit = any(v.casefold() in turn.casefold() for v in lits if v)
                if col_hit or lit_hit:
                    licenses.append({'turn': ti + 1, 'quote': turn, 'col_hit': col_hit, 'lit_hit': lit_hit})
            ledger.append({
                'id': f'{key}:{i}',
                'clause': key,
                'SQL': n.sql(dialect='sqlite'),
                'bindings': cols,
                'literals': lits,
                'text_evidence': licenses,
            })
    return ledger


def unique_name_column(table_cf, cat):
    tinfo = cat.get(table_cf)
    if not tinfo:
        return None
    stem = table_cf.rstrip('s')
    hits = []
    for c_cf, (orig, meta) in tinfo['columns'].items():
        if meta.get('pk'):
            continue
        t_up = (meta.get('type') or '').upper()
        is_text = any(s in t_up for s in ('CHAR', 'TEXT', 'CLOB')) or t_up == ''
        if is_text and c_cf in {'name', 'names', table_cf, stem, stem + '_name', stem + '_names', 'title'}:
            hits.append(orig)
    return hits[0] if len(hits) == 1 else None


def find_unique_fk_path(child_cf, parent_cf, cat):
    """Find unique declared FK child.fk -> parent.pk."""
    cinfo, pinfo = cat.get(child_cf), cat.get(parent_cf)
    if not cinfo or not pinfo:
        return None
    hits = [(fc, rc) for fc, rt, rc in cinfo['fks'] if rt == parent_cf]
    if len(hits) == 1:
        fc, rc = hits[0]
        return (cinfo['columns'][fc][0], pinfo['columns'][rc][0])
    return None


def unique_parent_display_col(old_tree, parent_cf, cat):
    """Return the first bound column from parent_cf projected by old_tree."""
    for e in old_tree.expressions:
        b_e = bare(e)
        if isinstance(b_e, exp.Column):
            b = bind_col(b_e, old_tree, cat)
            if b and b[0] == parent_cf:
                return cat[parent_cf]['columns'][b[1]][0]
    return unique_name_column(parent_cf, cat)


# ---------------- Stage 2: Contract Compilation ----------------

def compile_contract(case, meta):
    q = (case.get('question') or '').strip()
    turns = parse_history(case.get('evidence') or '')
    cat = catalog_map(meta)
    out = {
        'version': VERSION,
        'status': 'unknown',
        'modes': [],
        'reason': None,
        'dependencies': [],
        'drop_dependencies': [],
        'uses_reference': False,
    }
    if not turns:
        out['reason'] = 'no structured prior conversational context'
        return out
    old = parse_select(case.get('old_SQL') or '')
    if old is None:
        out['reason'] = 'prior SQL is not a single SELECT'
        return out
    old = normalize_sqlite_dqs(old, cat)
    if not frame_tables(old):
        out['reason'] = 'prior SQL has unsupported FROM/self-join'
        return out

    out['dependencies'] = build_ledger(old, cat, turns)

    # Check explicit subject switch / override -> RELEASE (never blindly restore!)
    if OVERRIDE_RE.search(q):
        old_tabs = {t.name.casefold() for t in frame_tables(old)}
        qw = norm_words(q)
        if any(tn not in old_tabs and norm_words(tn) and norm_words(tn) <= qw for tn in cat):
            out.update(status='release', modes=['subject_switch'], reason='explicit subject switch')
            return out

    # 1. Explicit turn reset ("first/initial/original query")
    m_reset = TURN_RESET_RE.search(q)
    if m_reset and old.args.get('where'):
        drop_ids = []
        valid_reset = True
        for d in out['dependencies']:
            if d['clause'] != 'where':
                continue
            sup = d['text_evidence']
            if not sup:
                valid_reset = False
                break
            if all(s['turn'] > 1 for s in sup):
                if any(s['lit_hit'] and s['col_hit'] for s in sup) or any(
                    any(v.casefold() in t.casefold() for v in d['literals'] if v)
                    and any(norm_words(c) & norm_words(t) for _, c in d['bindings'])
                    for t in turns[1:]
                ):
                    drop_ids.append(d['id'])
                else:
                    valid_reset = False
                    break
        if valid_reset and drop_ids:
            out.update(status='explicit', modes=['turn_reset'], drop_dependencies=drop_ids, reason='first-turn scope reset')
            return out

    # 2. Explicit predicate withdrawal ("remove/drop/without/no longer <attr>")
    m_wd = WITHDRAW_RE.search(q)
    if m_wd and old.args.get('where') and not re.search(r'\bwithout\s+any\b', q, re.I):
        target = m_wd.group('target')
        tw = norm_words(target)
        hits = [d['id'] for d in out['dependencies'] if d['clause'] == 'where' and any(norm_words(c) & tw for _, c in d['bindings'])]
        if hits and all(len(d['bindings']) == 1 for d in out['dependencies'] if d['id'] in hits):
            out.update(status='explicit', modes=['explicit_withdrawal'], drop_dependencies=hits, reason='explicit withdrawal')
            return out

    modes = []

    # 3. Subset scalar extreme ("than/above/below ... largest/smallest/average ... of those/these/them")
    if re.search(r'\b(?:than|above|below)\b.*\b(?:largest|highest|greatest|maximum|smallest|lowest|minimum|average|avg)\b.*\b(?:those|these|them)\b', q, re.I):
        if len(frame_tables(old)) == 1 and old.args.get('where') and not any(old.args.get(k) for k in ('group', 'having', 'order', 'limit', 'distinct')):
            modes.append('subset_scalar_scope')

    # 4. Additive row-expansion disjunction ("also include/show those/the <X> that/who/with/having ...")
    if (
        re.search(r'\b(?:also\s+(?:include|show|add|give|list)|include\s+.*?\s+as\s+well)\b', q, re.I)
        and re.search(r'\b(?:that|who|which|where|with|whose|have|has|had|greater|less|more|larger|smaller|older|younger|before|after|reviewed|made)\b', q, re.I)
        and not re.search(r'\b(?:among|out\s+of|of\s+(?:those|these|them))\b', q, re.I)
        and old.args.get('where') is not None
    ):
        modes.append('set_union_additive')

    # 5. Subset refinement with potential row-level unsatisfiability -> INTERSECT
    #    a) Cross-turn: "among them/those", "out of those/these", "which of them/those ... also"
    if (
        re.search(r'\b(?:among\s+(?:them|those|these)|out\s+of\s+(?:them|those|these)|which\s+(?:ones?\s+)?of\s+(?:them|those|these))\b', q, re.I)
        and old.args.get('where') is not None
    ):
        modes.append('set_intersect_unsat')
    #    b) Single-utterance "both ... and ..." on contradictory bounds/values
    if re.search(r'\bboth\b.*\band\b', q, re.I):
        modes.append('set_intersect_both')

    # 6. Universal negation over 1-to-N child relation -> EXCEPT
    if (
        re.search(r'\b(?:not|never|don\'t|do\s+not|does\s+not|did\s+not|aren\'t|are\s+not|isn\'t|is\s+not)\b', q, re.I)
        and old.args.get('joins')
        and old.args.get('where') is not None
    ):
        modes.append('set_except_negation')

    # 7. Schema-certified additive projection ("also give/show/list", "... as well", "... too")
    #    Exclude relative-clause row-expansion filters ("that have/were/are...") and overrides,
    #    but allow demonstrative noun phrases ("for that medicine", "for those companies").
    if (
        re.search(r'\b(?:also|additionally|in\s+addition|as\s+well)\b|\btoo[?.!]*\s*$', q, re.I)
        and not re.search(r'\b(?:only|instead|rather|except|remove|drop|among|out\s+of|without|not|neither)\b', q, re.I)
        and not re.search(
            r'\b(?:(?:that|who|which)\s+(?:have|has|had|are|were|is|was|do|does|did|broadcast|reviewed|earn|live|belong|contain)|where|whose|greater|less|more|larger|smaller|older|younger|before|after)\b',
            q, re.I,
        )
        and 'set_union_additive' not in modes
        and 'set_intersect_unsat' not in modes
    ):
        modes.append('additive_projection')

    # 8. Aggregate over joined population ("aggregate / group / count ... over / by ...")
    if re.search(r'\b(?:aggregate|group)\b', q, re.I) and re.search(r'\b(?:over|by)\b', q, re.I) and not OVERRIDE_RE.search(q):
        modes.append('aggregate_population')

    # 9. Multi-table agg-to-detail ("What are their names?" / "What are the <entity> names?")
    if (
        is_count_star_or_distinct(old)
        and not OVERRIDE_RE.search(q)
        and not PIVOT_RE.search(q)
        and re.search(r'\b(?:what\s+are|give|show|list)\b', q, re.I)
        and re.search(r'\bnames?\b', q, re.I)
        and not re.search(r'\b(?:where|with|whose|who|that|more|less|greater|smaller|order|sort|count|sum|avg|average|max|min)\b', q, re.I)
    ):
        modes.append('agg_to_detail')

    # 10. Detail-to-count ("How many <entities> are there?" right after a filtered view!)
    if (
        not is_count_star_or_distinct(old)
        and old.args.get('where') is not None
        and re.fullmatch(r'\s*(?:how\s+many\s+(?:\w+\s+){0,3}(?:are\s+there|do\s+we\s+have)|count\s+(?:them|those|these))\s*[?.!]*\s*', q, re.I)
    ):
        modes.append('detail_to_count')

    # 11. Per-entity FK-grouped aggregate ("What are their average ratings?" / "Their total stocks?")
    if (
        not has_agg(old)
        and not old.args.get('group')
        and re.search(r'\btheir\b', q, re.I)
        and re.search(r'\b(?:average|avg|total|sum|count|number|max|min|maximum|minimum)\b', q, re.I)
        and not re.search(r'\b(?:overall|combined|altogether|all\s+of\s+them|in\s+total)\b', q, re.I)
    ):
        modes.append('per_entity_fk_agg')

    # 12. Elliptical filter / join-edge / base-table / unaffected-WHERE preservation
    if not OVERRIDE_RE.search(q) and not PIVOT_RE.search(q):
        modes.append('frame_and_edge_preserve')

    # 13. Anti-hardcoding for ORDER BY ... LIMIT 1 prior queries
    if old.args.get('order') and old.args.get('limit'):
        modes.append('top1_anti_hardcode')

    # 14. 1-to-N Fanout DISTINCT preservation (prior COUNT(DISTINCT pk) -> attribute list on same 1-to-N join)
    if old.args.get('joins') and any(isinstance(n, exp.Distinct) for e in old.expressions for n in e.walk()):
        modes.append('grain_distinct_preserve')

    # 15. Optional secondary multiplicity policy candidates (evaluated only when multiplicity_policy=True)
    if is_count_star_or_distinct(old) and len(frame_tables(old)) == 1 and re.search(r'\b(?:their|these|those|them)\b', q, re.I):
        modes.append('secondary_multiplicity')

    if modes:
        out.update(status='explicit', modes=modes, reason='bounded relational context obligations')
    else:
        out['reason'] = 'no bounded relational obligation'
    return out


# ---------------- Stage 3: Bounded Minimal Repair Engine ----------------

def _valid_sql(tree):
    s = tree.sql(dialect='sqlite')
    return s if parse_any_read_only(s) is not None else None


def _apply_turn_reset(old, new, contract, cat):
    if not is_flat_select(old) or not is_flat_select(new):
        return new, None
    if any(old.args.get(k) for k in ('group', 'having', 'distinct', 'limit', 'offset')) or has_agg(old):
        return new, None
    if len(new.expressions) != 1 or not isinstance(bare(new.expressions[0]), exp.Count) or new.args.get('group'):
        return new, None
    kept = [a.copy() for i, a in enumerate(and_atoms(old.args['where'].this)) if f'where:{i}' not in contract['drop_dependencies']]
    p = old.copy()
    p.set('expressions', [rebind_expr(e, new, old, cat) if not isinstance(bare(e), exp.Count) else e.copy() for e in new.expressions])
    p.set('where', exp.Where(this=exp.and_(*kept)) if kept else None)
    p.set('order', None)
    if sig(p.args.get('where'), p, cat) == sig(new.args.get('where'), new, cat) and same_frame(p, new, cat):
        return new, None
    return p, {'contract': 'ViewContain:turn_reset', 'dropped': contract['drop_dependencies']}


def _apply_explicit_withdrawal(old, new, contract, cat):
    if not is_flat_select(old) or not is_flat_select(new) or not same_frame(old, new, cat):
        return new, None
    old_atoms = and_atoms(old.args['where'].this) if old.args.get('where') else []
    drops = [a for i, a in enumerate(old_atoms) if f'where:{i}' in contract['drop_dependencies']]
    drop_sigs = {sig(a, old, cat) for a in drops}
    existing = and_atoms(new.args['where'].this) if new.args.get('where') else []
    keep = [a.copy() for a in existing if sig(a, new, cat) not in drop_sigs]
    keep_sigs = {sig(a, new, cat) for a in keep}
    for a in old_atoms:
        sa = sig(a, old, cat)
        if sa not in drop_sigs and sa not in keep_sigs:
            keep.append(rebind_expr(a, old, new, cat))
    p = new.copy()
    p.set('where', exp.Where(this=exp.and_(*keep)) if keep else None)
    if sig(p.args.get('where'), p, cat) == sig(new.args.get('where'), new, cat):
        return new, None
    return p, {'contract': 'ViewContain:explicit_withdrawal', 'dropped': contract['drop_dependencies']}


def _apply_subset_scalar_scope(case, old, new, cat):
    """Fix BOTH inner under-inheritance AND outer-scope leakage (unsatisfiable outer filter > MAX / < MIN)."""
    subs = [s for s in new.find_all(exp.Subquery) if isinstance(s.this, exp.Select)]
    if len(subs) != 1:
        return new, None
    sub = subs[0].this
    if not is_flat_select(sub) or len(frame_tables(sub)) != 1 or len(frame_tables(old)) != 1:
        return new, None
    old_t = frame_tables(old)[0].name.casefold()
    if frame_tables(sub)[0].name.casefold() != old_t:
        return new, None
    if len(sub.expressions) != 1 or not isinstance(bare(sub.expressions[0]), (exp.Max, exp.Min, exp.Avg)):
        return new, None
    q = case['question'].casefold()
    expected = exp.Max if re.search(r'\b(?:largest|highest|greatest|maximum)\b', q) else exp.Min if re.search(r'\b(?:smallest|lowest|minimum)\b', q) else exp.Avg
    if not isinstance(bare(sub.expressions[0]), expected):
        return new, None

    p = new.copy()
    dest_sub = [s for s in p.find_all(exp.Subquery) if isinstance(s.this, exp.Select)][0].this
    changed = False
    actions = []

    # (a) Inner under-inheritance: subquery missing prior filter
    if not dest_sub.args.get('where') and old.args.get('where'):
        dest_sub.set('where', rebind_expr(old.args['where'], old, dest_sub, cat))
        changed = True
        actions.append('inner_subset_restore')

    # (b) Outer over-inheritance / Scope Leakage:
    #     If outer query compares col > (SELECT MAX(col) FROM R WHERE phi) (or < MIN)
    #     AND outer WHERE ALSO contains phi (making it mathematically unsatisfiable for every DB!),
    #     remove the leaked phi atoms from outer WHERE!
    if p.args.get('where') and old.args.get('where') and len(frame_tables(p)) == 1 and frame_tables(p)[0].name.casefold() == old_t:
        old_sigs = {sig(a, old, cat) for a in and_atoms(old.args['where'].this)}
        sub_sigs = {sig(a, dest_sub, cat) for a in and_atoms(dest_sub.args['where'].this)} if dest_sub.args.get('where') else set()
        if old_sigs and old_sigs <= sub_sigs:
            outer_atoms = and_atoms(p.args['where'].this)
            leaked = [a for a in outer_atoms if sig(a, p, cat) in old_sigs]
            kept = [a for a in outer_atoms if sig(a, p, cat) not in old_sigs]
            # Confirm the outer query has a strict comparison against the subquery (e.g. > MAX or < MIN)
            has_strict_cmp = any(
                isinstance(bare(a), (exp.GT, exp.LT)) and any(isinstance(x, exp.Subquery) for x in a.walk())
                for a in kept
            )
            if leaked and kept and has_strict_cmp:
                p.set('where', exp.Where(this=exp.and_(*kept)))
                changed = True
                actions.append('outer_scope_leak_removed')

    if not changed:
        return new, None
    return p, {'contract': 'SubScope', 'actions': actions}


def _apply_set_intersect_unsat(old, new, cat):
    """Detect row-level unsatisfiable subset refinement and compile entity-level INTERSECT."""
    if not is_flat_select(old) or not is_flat_select(new):
        return new, None
    if not same_frame(old, new, cat):
        return new, None
    if any(old.args.get(k) or new.args.get(k) for k in ('group', 'having', 'limit', 'offset')) or has_agg(old) or has_agg(new):
        return new, None
    if len(old.expressions) != len(new.expressions) or len(old.expressions) == 0:
        return new, None
    if [sig(bare(e), old, cat) for e in old.expressions] != [sig(bare(e), new, cat) for e in new.expressions]:
        return new, None
    if not old.args.get('where') or not new.args.get('where'):
        return new, None

    old_atoms = [parse_simple_atom(a, old, cat) for a in and_atoms(old.args['where'].this)]
    new_atoms = [parse_simple_atom(a, new, cat) for a in and_atoms(new.args['where'].this)]
    old_atoms = [x for x in old_atoms if x is not None]
    new_atoms = [x for x in new_atoms if x is not None]

    # Check if there exists a pair (p1 in old, p2 in new) on the same column that is provably row-unsatisfiable
    unsat_pairs = [(p1, p2) for p1 in old_atoms for p2 in new_atoms if is_row_unsatisfiable(p1, p2)]
    if not unsat_pairs:
        return new, None
    # Verify new dropped the old predicate (or conjoined them into an unsatisfiable query)
    old_sigs = {sig(a, old, cat) for a in and_atoms(old.args['where'].this)}
    new_sigs = {sig(a, new, cat) for a in and_atoms(new.args['where'].this)}
    if not (old_sigs - new_sigs) and not any(
        is_row_unsatisfiable(a1, a2) for i, a1 in enumerate(new_atoms) for a2 in new_atoms[i + 1:]
    ):
        return new, None

    # Build clean entity-level INTERSECT: old INTERSECT new_clean
    # If new accidentally included the conflicting old atom, strip old_sigs from right branch
    right = new.copy()
    if old_sigs & new_sigs:
        r_atoms = [a.copy() for a in and_atoms(new.args['where'].this) if sig(a, new, cat) not in old_sigs]
        if not r_atoms:
            return new, None
        right.set('where', exp.Where(this=exp.and_(*r_atoms)))
    inter = exp.Intersect(this=old.copy(), expression=right, distinct=True)
    return inter, {'contract': 'SetComp:row_unsat_intersect', 'unsat_col': unsat_pairs[0][0][0]}


def _apply_set_intersect_both(new, cat):
    """Fix 'both <c> < v1 and > v2' miscompiled as OR when single-row conjunction is unsatisfiable."""
    if not is_flat_select(new) or not new.args.get('where') or has_agg(new) or new.args.get('group'):
        return new, None
    w = bare(new.args['where'].this)
    if not isinstance(w, exp.Or):
        return new, None
    p1 = parse_simple_atom(w.this, new, cat)
    p2 = parse_simple_atom(w.expression, new, cat)
    if not is_row_unsatisfiable(p1, p2):
        return new, None
    left = new.copy(); left.set('where', exp.Where(this=bare(w.this).copy()))
    right = new.copy(); right.set('where', exp.Where(this=bare(w.expression).copy()))
    return exp.Intersect(this=left, expression=right, distinct=True), {'contract': 'SetComp:both_unsat_intersect', 'col': p1[0]}


def _apply_set_union_additive(old, new, cat):
    """Fix 'also include/show those that <psi>' miscompiled as WHERE phi AND psi -> UNION / OR."""
    if not old.args.get('where') or not new.args.get('where'):
        return new, None
    if has_agg(old) or has_agg(new) or old.args.get('group') or new.args.get('group'):
        return new, None
    if len(old.expressions) != len(new.expressions):
        return new, None
    if [sig(bare(e), old, cat) for e in old.expressions] != [sig(bare(e), new, cat) for e in new.expressions]:
        return new, None
    # Check if new's top-level WHERE is an AND containing all of old's WHERE atoms PLUS additional predicate(s)
    new_w = bare(new.args['where'].this)
    if not isinstance(new_w, exp.And):
        return new, None
    old_sigs = {sig(a, old, cat) for a in and_atoms(old.args['where'].this)}
    new_atoms = and_atoms(new_w)
    new_sigs = [sig(a, new, cat) for a in new_atoms]
    if not (old_sigs and old_sigs < set(new_sigs)):
        return new, None
    extra_atoms = [a.copy() for a, sa in zip(new_atoms, new_sigs) if sa not in old_sigs]
    if not extra_atoms:
        return new, None
    # If single table & same frame: WHERE (phi) OR (psi)
    if same_frame(old, new, cat) and len(frame_tables(new)) == 1 and not any(isinstance(x, exp.Subquery) for x in new.walk()):
        kept_old = [a.copy() for a, sa in zip(new_atoms, new_sigs) if sa in old_sigs]
        p = new.copy()
        p.set('where', exp.Where(this=exp.Or(this=exp.and_(*kept_old), expression=exp.and_(*extra_atoms))))
        return p, {'contract': 'SetComp:additive_union_or'}
    # Otherwise (e.g., subquery / extra join for psi): clean SQL UNION (old UNION new_with_only_psi)
    right = new.copy()
    right.set('where', exp.Where(this=exp.and_(*extra_atoms)))
    return exp.Union(this=old.copy(), expression=right, distinct=True), {'contract': 'SetComp:additive_union'}


def _apply_set_except_negation(old, new, cat):
    """Fix 1-to-N child negation: old has JOIN child WHERE child.c = v, new wrote JOIN child WHERE child.c != v -> EXCEPT."""
    if not is_flat_select(old) or not is_flat_select(new) or not same_frame(old, new, cat):
        return new, None
    if len(frame_tables(old)) != 2 or not old.args.get('where') or not new.args.get('where'):
        return new, None
    if has_agg(old) or has_agg(new) or old.args.get('group') or new.args.get('group'):
        return new, None
    old_atoms = and_atoms(old.args['where'].this)
    new_atoms = and_atoms(new.args['where'].this)
    if len(old_atoms) != 1 or len(new_atoms) != 1:
        return new, None
    p1 = parse_simple_atom(old_atoms[0], old, cat)
    p2 = parse_simple_atom(new_atoms[0], new, cat)
    if not p1 or not p2 or p1[0] != p2[0] or p1[1] != '=' or p2[1] != '!=' or p1[2] != p2[2]:
        return new, None
    child_cf = p1[0][0]
    other_ts = [t for t in frame_tables(old) if t.name.casefold() != child_cf]
    if len(other_ts) != 1:
        return new, None
    parent_cf = other_ts[0].name.casefold()
    # Verify child is a genuine M:N / multi-event association table (>=2 FKs or composite PK containing FK to parent),
    # NOT a 1-to-1 subtype/ISA entity table (like perpetrator -> people) where != over the subtype is intended!
    cinfo = cat[child_cf]
    fk_path = find_unique_fk_path(child_cf, parent_cf, cat)
    if fk_path is None:
        return new, None
    child_fk_cf = fk_path[0].casefold()
    is_junction_or_multievent = (len(cinfo['fks']) >= 2) or (len(cinfo['pks']) >= 2 and child_fk_cf in cinfo['pks'])
    if not is_junction_or_multievent:
        return new, None
    # Find parent projection column(s)
    parent_projs = [bare(e) for e in old.expressions if isinstance(bare(e), exp.Column) and (bind_col(bare(e), old, cat) or (None,))[0] == parent_cf]
    if not parent_projs:
        return new, None
    # Build: SELECT parent.cols FROM parent EXCEPT SELECT parent.cols FROM old_frame WHERE old_where
    left_cols = [exp.column(cat[parent_cf]['columns'][bind_col(c, old, cat)[1]][0]) for c in parent_projs]
    left = exp.Select(expressions=left_cols).from_(exp.Table(this=exp.to_identifier(cat[parent_cf]['name'])))
    right = old.copy()
    right.set('expressions', [c.copy() for c in parent_projs])
    return exp.Except(this=left, expression=right, distinct=True), {'contract': 'SetComp:1toN_except_negation', 'child': child_cf, 'parent': parent_cf}


def _apply_additive_projection(old, new, cat):
    """Schema-certified additive projection over flat frames, aggregates, AND FK->PK lossless joins + GROUP BY."""
    if not is_flat_select(old) or not is_flat_select(new):
        return new, None
    if old.args.get('distinct') or new.args.get('distinct') or new.args.get('limit'):
        return new, None
    # Must be either same_frame OR a provable FK->PK lossless extension (fanout <= 1)
    if not is_lossless_extension(old, new, cat):
        return new, None
    # Check WHERE compatibility: if both have WHERE, require same WHERE signatures (or subset via equiv)
    equiv = join_equiv_classes(new, cat)
    # Build expression equivalence check
    new_expr_sigs = {sig(bare(e), new, cat) for e in new.expressions}
    new_bound_cols = set()
    for e in new.expressions:
        be = bare(e)
        if isinstance(be, exp.Column):
            b = bind_col(be, new, cat)
            if b:
                new_bound_cols.add(b)
                new_bound_cols.update(equiv.get(b, set()))

    # Check GROUP BY safety: if new has GROUP BY, each added old column must be functionally determined by GROUP BY keys
    new_has_group = new.args.get('group') is not None
    old_has_group = old.args.get('group') is not None
    if new_has_group != old_has_group:
        return new, None
    group_equiv_cols = set()
    if new_has_group:
        for ge in new.args['group'].expressions:
            bg = bind_col(bare(ge), new, cat)
            if bg:
                group_equiv_cols.add(bg)
                group_equiv_cols.update(equiv.get(bg, set()))

    additions = []
    for e in old.expressions:
        be = bare(e)
        if isinstance(be, exp.Star):
            return new, None
        if isinstance(be, exp.Column):
            b = bind_col(be, old, cat)
            if b is None:
                return new, None
            if b in new_bound_cols:
                continue
            # If grouped, require column (or its table's PK) to be in group_equiv_cols
            if new_has_group:
                t_cf = b[0]
                t_pks = {(t_cf, pk) for pk in cat[t_cf]['pks']}
                if b not in group_equiv_cols and not (t_pks and t_pks <= group_equiv_cols):
                    return new, None
            try:
                additions.append(rebind_expr(be, old, new, cat, equiv))
            except Exception:
                return new, None
        elif isinstance(be, exp.AggFunc):
            # Additive aggregate projection (e.g. max(Age) + min(Age) over identical frame & grouping!)
            if not same_frame(old, new, cat):
                return new, None
            if sig(old.args.get('where'), old, cat) != sig(new.args.get('where'), new, cat):
                return new, None
            if not any(isinstance(bare(ne), exp.AggFunc) for ne in new.expressions):
                return new, None
            s_old = sig(be, old, cat)
            if s_old in new_expr_sigs:
                continue
            try:
                additions.append(rebind_expr(be, old, new, cat, equiv))
            except Exception:
                return new, None
        else:
            return new, None

    if not additions:
        return new, None
    p = new.copy()
    p.set('expressions', additions + [e.copy() for e in new.expressions])
    return p, {'contract': 'AddProj:schema_certified', 'added': [a.sql(dialect='sqlite') for a in additions]}


def _apply_aggregate_population(old, new, cat):
    if not is_flat_select(old) or not is_flat_select(new):
        return new, None
    if not old.args.get('joins') or has_agg(old) or any(old.args.get(k) for k in ('group', 'having', 'distinct', 'limit', 'offset')):
        return new, None
    if not new.args.get('group') or any(new.args.get(k) for k in ('having', 'limit', 'offset')):
        return new, None
    old_t = {t.name.casefold() for t in frame_tables(old)}
    new_t = {t.name.casefold() for t in frame_tables(new)}
    if not (new_t < old_t):
        return new, None
    if new.args.get('where') and sig(new.args['where'], new, cat) != sig(old.args.get('where'), old, cat):
        return new, None
    if not any(isinstance(n, exp.Count) for e in new.expressions for n in e.walk()):
        return new, None
    try:
        p = old.copy()
        p.set('expressions', [rebind_expr(e, new, old, cat) for e in new.expressions])
        p.set('group', rebind_expr(new.args['group'], new, old, cat))
        if new.args.get('order'):
            p.set('order', rebind_expr(new.args['order'], new, old, cat))
        else:
            p.set('order', None)
        return p, {'contract': 'ViewContain:aggregate_population', 'restored_tables': sorted(old_t - new_t)}
    except Exception:
        return new, None


def _apply_agg_to_detail(case, old, new, cat):
    """Multi-table agg-to-detail view unfolding (generalizes single-table subject_name to joined/filtered views)."""
    if not is_flat_select(old) or not is_flat_select(new):
        return new, None
    if any(old.args.get(k) for k in ('group', 'having')) or has_agg(new) or new.args.get('group'):
        return new, None
    old_ts = frame_tables(old)
    new_ts = frame_tables(new)
    old_names = {t.name.casefold() for t in old_ts}
    new_names = {t.name.casefold() for t in new_ts}
    q = case['question'].strip()

    # Case A: Single-table count + pure possessive "what are their names" where new switched to a different table!
    if (
        len(old_ts) == 1
        and re.fullmatch(r'(?:(?:what|which)\s+(?:is|are)|give(?:\s+me)?|show(?:\s+me)?|list)\s+(?:the\s+)?(?:their|its|those|these)\s+names?[?.!]*', q, re.I)
        and new_names != old_names
    ):
        ncol = unique_name_column(old_ts[0].name.casefold(), cat)
        if ncol:
            p = old.copy()
            p.set('expressions', [exp.column(ncol, table=old_ts[0].alias_or_name)])
            return p, {'contract': 'ViewContain:subject_bind', 'table': old_ts[0].name, 'col': ncol}

    # Case B: Multi-table/filtered count -> "What are the <entity> names?" where new dropped prior JOIN or WHERE!
    if new_names <= old_names and (new_names < old_names or (old.args.get('where') and not new.args.get('where'))):
        if len(new.expressions) >= 1 and all(isinstance(bare(e), exp.Column) for e in new.expressions):
            try:
                p = old.copy()
                p.set('expressions', [rebind_expr(e, new, old, cat) for e in new.expressions])
                if new.args.get('distinct'):
                    p.set('distinct', new.args['distinct'].copy())
                return p, {'contract': 'ViewContain:agg_to_detail_unfold', 'restored_tables': sorted(old_names - new_names)}
            except Exception:
                return new, None
    return new, None


def _apply_detail_to_count(case, old, new, cat):
    """Detail-to-count view unfolding: prior filtered view -> 'How many of them/those?' or associative-view count dropped filter/join."""
    if not is_flat_select(old) or not is_flat_select(new):
        return new, None
    if not is_count_star_or_distinct(new) or new.args.get('group') or new.args.get('where'):
        return new, None
    if any(old.args.get(k) for k in ('group', 'having', 'limit', 'offset')):
        return new, None
    if not old.args.get('where'):
        return new, None
    q = case['question']
    old_names = {t.name.casefold() for t in frame_tables(old)}
    new_names = {t.name.casefold() for t in frame_tables(new)}
    has_anaphora = bool(re.search(r'\b(?:them|those|these)\b', q, re.I))
    # Require explicit anaphora when querying the exact same single base table (avoid clobbering fresh "How many <types> are there?")
    if new_names == old_names and has_anaphora:
        p = old.copy()
        p.set('expressions', [exp.Count(this=exp.Star())])
        p.set('order', None)
        return p, {'contract': 'ViewContain:detail_to_count_where'}
    # Associative/joined prior view where new queried an entity table linked by name inside old's bridge table
    if old.args.get('joins') and len(new_names) == 1:
        nt = next(iter(new_names))
        if nt not in old_names and any(nt in on or on in nt for on in old_names):
            p = old.copy()
            p.set('expressions', [exp.Count(this=exp.Star())])
            p.set('order', None)
            return p, {'contract': 'ViewContain:detail_to_count_view'}
    return new, None


def _apply_per_entity_fk_agg(old, new, cat):
    """Per-entity FK-grouped aggregate: old lists entity R0, new aggregates FK child Rc dropping R0 and GROUP BY."""
    if not is_flat_select(old) or not is_flat_select(new):
        return new, None
    if len(frame_tables(old)) != 1 or len(frame_tables(new)) != 1:
        return new, None
    if new.args.get('group') or not has_agg(new) or len(new.expressions) != 1:
        return new, None
    parent_t = frame_tables(old)[0]
    child_t = frame_tables(new)[0]
    p_cf, c_cf = parent_t.name.casefold(), child_t.name.casefold()
    if p_cf == c_cf:
        return new, None
    fk_path = find_unique_fk_path(c_cf, p_cf, cat)
    if fk_path is None:
        return new, None
    child_fk, parent_pk = fk_path
    disp_col = unique_parent_display_col(old, p_cf, cat)
    if not disp_col:
        return new, None
    # Build joined grouped query: SELECT T_p.disp, agg(T_c.x) FROM child T1 JOIN parent T2 ON T1.fk = T2.pk [WHERE ...] GROUP BY T2.pk
    p = new.copy()
    child_alias = child_t.alias_or_name
    parent_alias = 'T_parent' if child_alias.casefold() == parent_t.name.casefold() else parent_t.name
    join_on = exp.EQ(
        this=exp.column(child_fk, table=child_alias),
        expression=exp.column(parent_pk, table=parent_alias),
    )
    join_table = exp.Table(this=exp.to_identifier(cat[p_cf]['name']), alias=exp.TableAlias(this=exp.to_identifier(parent_alias)))
    p.append('joins', exp.Join(this=join_table, on=join_on))
    # Carry over old WHERE if any
    if old.args.get('where'):
        ow = rebind_expr(old.args['where'].this, old, p, cat)
        if p.args.get('where'):
            p.set('where', exp.Where(this=exp.And(this=ow, expression=p.args['where'].this)))
        else:
            p.set('where', exp.Where(this=ow))
    p.set('expressions', [exp.column(disp_col, table=parent_alias), bare(new.expressions[0]).copy()])
    p.set('group', exp.Group(expressions=[exp.column(parent_pk, table=parent_alias)]))
    return p, {'contract': 'ViewContain:per_entity_fk_agg', 'parent': p_cf, 'child': c_cf, 'fk': fk_path}


def _apply_frame_and_edge_preserve(case, old, new, cat):
    """Preserve (a) exact FK join edge when multiple FKs connect the same two tables,
    (b) base entity table under elliptical 'Who/Which...' filter continuation,
    (c) unaffected prior WHERE atoms dropped during subset refinement ('Which of them...'),
    (d) pure filter/limit refinement projections ('Show me those with ...' / 'Which one is the top one?')."""
    if not is_flat_select(old) or not is_flat_select(new):
        return new, None
    q = case['question'].strip()
    old_ts = frame_tables(old)
    new_ts = frame_tables(new)
    old_names = {t.name.casefold() for t in old_ts}
    new_names = {t.name.casefold() for t in new_ts}
    p = new.copy()
    actions = []

    # (a) Join-edge preservation when same pair of tables has multiple FKs (e.g. Voting_record -> Student!)
    if old.args.get('joins') and new.args.get('joins') and old_names <= new_names:
        old_edges = join_edge_sigs(old, cat)
        new_edges = join_edge_sigs(new, cat)
        # Map pair of table names -> join edge in old
        old_by_pair = defaultdict(list)
        for a, b in old_edges:
            old_by_pair[tuple(sorted([a[0], b[0]]))].append((a, b))
        for j in p.args.get('joins') or []:
            on = j.args.get('on')
            if not on or not isinstance(bare(on), exp.EQ):
                continue
            eq = bare(on)
            if not (isinstance(eq.this, exp.Column) and isinstance(eq.expression, exp.Column)):
                continue
            ba, bb = bind_col(eq.this, p, cat), bind_col(eq.expression, p, cat)
            if not ba or not bb:
                continue
            pair = tuple(sorted([ba[0], bb[0]]))
            if pair in old_by_pair and len(old_by_pair[pair]) == 1:
                oe = old_by_pair[pair][0]
                if tuple(sorted([ba, bb])) != oe:
                    # Check that this table pair actually has multiple FK columns between them
                    t1, t2 = pair
                    fk_count = sum(1 for _, rt, _ in cat[t1]['fks'] if rt == t2) + sum(1 for _, rt, _ in cat[t2]['fks'] if rt == t1)
                    if fk_count >= 2:
                        # Replace join ON with old edge rebound to p!
                        tmap = {t.name.casefold(): t for t in frame_tables(p)}
                        (ta, ca), (tb, cb) = oe
                        new_on = exp.EQ(
                            this=exp.column(cat[ta]['columns'][ca][0], table=tmap[ta].alias_or_name),
                            expression=exp.column(cat[tb]['columns'][cb][0], table=tmap[tb].alias_or_name),
                        )
                        j.set('on', new_on)
                        # Also remove any redundant "IS NOT NULL" on the old FK column that CQR added as a workaround
                        if p.args.get('where'):
                            cleaned = []
                            for atom in and_atoms(p.args['where'].this):
                                a_b = bare(atom)
                                is_not_null_fk = (
                                    isinstance(a_b, exp.Not) and isinstance(bare(a_b.this), exp.Is)
                                    and isinstance(bare(a_b.this).this, exp.Column)
                                    and bind_col(bare(a_b.this).this, p, cat) in {oe[0], oe[1]}
                                )
                                if not is_not_null_fk:
                                    cleaned.append(atom.copy())
                            p.set('where', exp.Where(this=exp.and_(*cleaned)) if cleaned else None)
                        actions.append(('join_edge_restored', oe))

    # (b) Elliptical filter continuation ("Who live in...", "Which have...", "That ...") switched base entity table!
    if (
        len(old_ts) == 1
        and len(new_ts) == 2
        and old_ts[0].name.casefold() not in new_names
        and re.match(r'^\s*(?:who|which|that|with|in|from|where)\b', q, re.I)
        and not re.search(r'\b(?:' + '|'.join(re.escape(t.name) for t in new_ts) + r')\b', q, re.I)
    ):
        # Wait: check which table in new_ts is NOT mentioned in q and can be swapped back to old_ts[0]!
        pass
    if (
        len(old_ts) == 1
        and len(new_ts) == 2
        and old_ts[0].name.casefold() not in new_names
        and re.match(r'^\s*(?:who|that|with)\b', q, re.I)
    ):
        old_t_cf = old_ts[0].name.casefold()
        qw = norm_words(q)
        # Find the table in new_ts that IS mentioned in q (anchor) and the unmentioned table (drifted subject)
        mentioned = [t for t in new_ts if norm_words(t.name) & qw]
        unmentioned = [t for t in new_ts if not (norm_words(t.name) & qw)]
        if len(mentioned) == 1 and len(unmentioned) == 1:
            anchor_cf = mentioned[0].name.casefold()
            drift_t = unmentioned[0]
            drift_cf = drift_t.name.casefold()
            # Check that old_t has FK to anchor (or anchor to old_t) AND old_t has all columns used from drift_t!
            fk_oa = find_unique_fk_path(old_t_cf, anchor_cf, cat)
            fk_ao = find_unique_fk_path(anchor_cf, old_t_cf, cat)
            if fk_oa or fk_ao:
                drift_cols = {
                    bind_col(c, p, cat)[1]
                    for c in p.find_all(exp.Column)
                    if (bind_col(c, p, cat) or (None,))[0] == drift_cf
                }
                if drift_cols and drift_cols <= set(cat[old_t_cf]['columns']):
                    # Swap drift_t table node -> old_t
                    for tnode in p.find_all(exp.Table):
                        if tnode.name.casefold() == drift_cf:
                            tnode.set('this', exp.to_identifier(cat[old_t_cf]['name']))
                    actions.append(('elliptical_subject_restored', f'{drift_cf}->{old_t_cf}'))

    # (c) Unaffected prior WHERE atom dropped under explicit subset continuation ("Which of them/those...", "How many of those...", "Count those...")
    if (
        old.args.get('where')
        and re.search(r'\b(?:of\s+(?:them|those|these)|those\s+\w+\s+(?:whose|who|that|with)|which\s+of\s+(?:them|those|these))\b', q, re.I)
        and not re.search(r'\b(?:not|except|instead|rather|remove|drop|without|or)\b', q, re.I)
        and old_names <= new_names
        and not any(isinstance(n, exp.Or) for n in old.args['where'].walk())
    ):
        old_atoms = and_atoms(old.args['where'].this)
        cur_atoms = and_atoms(p.args['where'].this) if p.args.get('where') else []
        cur_sigs = {sig(a, p, cat) for a in cur_atoms}
        cur_cols = {parse_simple_atom(a, p, cat)[0] for a in cur_atoms if parse_simple_atom(a, p, cat)}
        qw = norm_words(q)
        restored = []
        for oa in old_atoms:
            pa = parse_simple_atom(oa, old, cat)
            if not pa:
                continue
            sa = sig(oa, old, cat)
            if sa in cur_sigs:
                continue
            # Only restore if the column is NOT mentioned/modified in current question OR current WHERE!
            if pa[0] in cur_cols or (norm_words(pa[0][1]) and norm_words(pa[0][1]) <= qw):
                continue
            try:
                restored.append(rebind_expr(oa, old, p, cat))
            except Exception:
                pass
        if restored:
            all_w = cur_atoms + restored
            p.set('where', exp.Where(this=exp.and_(*all_w)))
            actions.append(('unaffected_where_restored', [r.sql(dialect='sqlite') for r in restored]))

    # (d) Pure filter / top-1 refinement projection preservation:
    #     "Show me those with <cond>", "Which one is the top one?" -> should keep old projections when same frame & no new attribute requested!
    if (
        same_frame(old, p, cat)
        and not has_agg(old) and not has_agg(p)
        and not old.args.get('group') and not p.args.get('group')
        and all(isinstance(bare(e), exp.Column) for e in old.expressions)
        and all(isinstance(bare(e), exp.Column) for e in p.expressions)
        and (
            re.match(r'^\s*(?:show|give|list|find|return)(?:\s+me)?\s+(?:those|the\s+ones?|them)\s+(?:with|whose|who|that|having|where)\b', q, re.I)
            or re.fullmatch(r'\s*which\s+one\s+is\s+the\s+(?:top|first|highest|lowest|best|largest|smallest)\s+one\s*[?.!]*\s*', q, re.I)
        )
    ):
        old_cols = [bind_col(bare(e), old, cat) for e in old.expressions]
        new_cols = [bind_col(bare(e), p, cat) for e in p.expressions]
        if None not in old_cols and old_cols != new_cols:
            # Make sure new_cols wasn't explicitly requested by column name in q if different
            try:
                p.set('expressions', [rebind_expr(e, old, p, cat) for e in old.expressions])
                if old.args.get('distinct') and not p.args.get('distinct'):
                    p.set('distinct', old.args['distinct'].copy())
                actions.append(('pure_refinement_proj_restored', old_cols))
            except Exception:
                pass

    if not actions:
        return new, None
    return p, {'contract': 'ViewContain:frame_edge', 'actions': actions}


def _apply_top1_anti_hardcode(case, old, new, cat):
    """Detect ungrounded PK literal leaked from old_execution sample on ORDER BY ... LIMIT 1."""
    if not is_flat_select(old) or not is_flat_select(new):
        return new, None
    if not (old.args.get('order') and old.args.get('limit')):
        return new, None
    if new.args.get('order') or new.args.get('limit') or not new.args.get('where'):
        return new, None
    # Check if new WHERE is a single equality col = literal where literal does NOT appear in ANY user utterance!
    atoms = and_atoms(new.args['where'].this)
    if len(atoms) != 1:
        return new, None
    pa = parse_simple_atom(atoms[0], new, cat)
    if not pa or pa[1] != '=':
        return new, None
    lit_str = str(int(pa[2])) if pa[3] and pa[2] == int(pa[2]) else str(pa[2])
    all_text = (case.get('evidence') or '') + '\n' + (case.get('question') or '')
    if lit_str.casefold() in all_text.casefold():
        return new, None
    # Confirm old projected a single column matching pa[0][1] or linked by FK to pa[0]
    if len(old.expressions) != 1 or not isinstance(bare(old.expressions[0]), exp.Column):
        return new, None
    ob = bind_col(bare(old.expressions[0]), old, cat)
    if not ob or len(frame_tables(old)) != 1 or len(frame_tables(new)) != 1:
        return new, None
    old_t_cf = frame_tables(old)[0].name.casefold()
    new_t_cf = frame_tables(new)[0].name.casefold()
    if old_t_cf == new_t_cf:
        return new, None
    fk = find_unique_fk_path(old_t_cf, new_t_cf, cat) or find_unique_fk_path(new_t_cf, old_t_cf, cat)
    if not fk:
        return new, None
    # Compose new JOIN old ON FK, qualifying new's columns, carrying over old GROUP BY / HAVING / WHERE / ORDER BY / LIMIT!
    p = new.copy()
    p.set('where', None)
    new_t_node = frame_tables(p)[0]
    new_alias = new_t_node.alias_or_name
    # Qualify all bare columns in p.expressions with new_alias so adding JOIN never causes ambiguous column errors
    def qual(c):
        if isinstance(c, exp.Column) and not isinstance(c.this, exp.Star) and not c.table:
            return exp.column(c.name, table=new_alias, quoted=bool(c.this.args.get('quoted')))
        return c
    p.set('expressions', [e.transform(qual, copy=True) for e in p.expressions])
    old_alias = 'T_prev'
    old_table_node = exp.Table(this=exp.to_identifier(cat[old_t_cf]['name']), alias=exp.TableAlias(this=exp.to_identifier(old_alias)))
    fk_o2n = find_unique_fk_path(old_t_cf, new_t_cf, cat)
    if fk_o2n:
        oc, nc = fk_o2n
    else:
        nc, oc = find_unique_fk_path(new_t_cf, old_t_cf, cat)
    p.append('joins', exp.Join(this=old_table_node, on=exp.EQ(this=exp.column(nc, table=new_alias), expression=exp.column(oc, table=old_alias))))
    if old.args.get('where'):
        p.set('where', rebind_expr(old.args['where'], old, p, cat))
    if old.args.get('group'):
        p.set('group', rebind_expr(old.args['group'], old, p, cat))
    if old.args.get('having'):
        p.set('having', rebind_expr(old.args['having'], old, p, cat))
    p.set('order', rebind_expr(old.args['order'], old, p, cat))
    p.set('limit', old.args['limit'].copy())
    return p, {'contract': 'SubScope:anti_hardcode_top1', 'leaked_literal': lit_str}


def _apply_grain_distinct_preserve(old, new, cat):
    """If prior turn counted DISTINCT entities over a 1-to-N join and current turn lists those entities' attributes on the same join without DISTINCT, restore DISTINCT."""
    if not is_flat_select(old) or not is_flat_select(new) or not same_frame(old, new, cat):
        return new, None
    if new.args.get('distinct') or new.args.get('group') or has_agg(new) or not old.args.get('joins'):
        return new, None
    # Find the table whose PK was inside COUNT(DISTINCT ...) in old
    dist_tabs = set()
    for e in old.expressions:
        for d in e.find_all(exp.Distinct):
            for c in d.find_all(exp.Column):
                b = bind_col(c, old, cat)
                if b:
                    dist_tabs.add(b[0])
    if len(dist_tabs) != 1:
        return new, None
    ent_cf = next(iter(dist_tabs))
    # Verify all projected columns in new come from ent_cf AND the join to other table(s) has fanout > 1 (not FK->PK from ent_cf!)
    new_proj_tabs = set()
    for e in new.expressions:
        for c in e.find_all(exp.Column):
            b = bind_col(c, new, cat)
            if not b:
                return new, None
            new_proj_tabs.add(b[0])
    if new_proj_tabs != {ent_cf}:
        return new, None
    # Check that at least one joined table has an FK pointing TO ent_cf (meaning 1-to-N fanout on ent_cf!)
    other_tabs = {t.name.casefold() for t in frame_tables(new)} - {ent_cf}
    has_1toN = any(any(rt == ent_cf for _, rt, _ in cat[ot]['fks']) for ot in other_tabs)
    if not has_1toN:
        return new, None
    p = new.copy()
    p.set('distinct', exp.Distinct())
    return p, {'contract': 'GrainPres:1toN_distinct', 'entity_table': ent_cf}


def _apply_secondary_multiplicity(case, old, new, cat):
    """Optional secondary multiplicity policies (reported separately from primary hard contracts)."""
    if not is_flat_select(old) or not is_flat_select(new):
        return new, None
    q = case['question']
    old_t = frame_tables(old)[0].name.casefold()
    new_ts = frame_tables(new)
    if not new_ts or new_ts[0].name.casefold() != old_t:
        return new, None
    if sig(old.args.get('where'), old, cat) != sig(new.args.get('where'), new, cat):
        return new, None
    # 1. Entity-bag: remove spurious DISTINCT over FK->PK lookup joins
    if (
        new.args.get('distinct')
        and not has_agg(new)
        and not any(new.args.get(k) for k in ('group', 'having', 'limit', 'offset'))
        and is_lossless_extension(old, new, cat)
        and not re.search(r'\b(?:distinct|unique|different|types|categories|kinds|varieties|total|sum|average|count)\b|\bhow\s+many\b', q, re.I)
    ):
        p = new.copy()
        p.set('distinct', None)
        return p, {'contract': 'Policy:entity_bag', 'policy_assumption': True}
    # 2. Per-entity attribute vs implicit SUM
    if (
        len(new_ts) == 1
        and len(new.expressions) == 1
        and isinstance(bare(new.expressions[0]), exp.Sum)
        and isinstance(bare(new.expressions[0]).this, exp.Column)
        and re.search(r'\bfor\s+(?:them|those|these)\b', q, re.I)
        and not re.search(r'\b(?:total|sum|combined|overall|altogether|average|count)\b|\bhow\s+many\b|\bnumber\s+of\b', q, re.I)
    ):
        p = new.copy()
        p.set('expressions', [bare(new.expressions[0]).this.copy()])
        return p, {'contract': 'Policy:per_entity_attr', 'policy_assumption': True}
    return new, None


def apply_v8(case, incoming_sql, meta, multiplicity_policy=False, contract=None):
    """Run RelGuard V8 on incoming_sql. Guaranteed inert on non-dialogue / unknown / ambiguous cases."""
    contract = contract or compile_contract(case, meta)
    res = {
        'SQL': incoming_sql,
        'changed': False,
        'status': contract['status'],
        'modes': contract['modes'],
        'actions': [],
        'contract': contract,
        'failure': None,
    }
    if contract['status'] != 'explicit':
        return res
    cat = catalog_map(meta)
    old = parse_select(case.get('old_SQL') or '')
    cur = parse_select(incoming_sql)
    if old is None or cur is None:
        res['status'] = 'unknown'
        res['failure'] = 'non-SELECT SQL'
        return res
    old = normalize_sqlite_dqs(old, cat)
    cur = normalize_sqlite_dqs(cur, cat)

    modes = contract['modes']
    actions = []
    try:
        # Handle exclusive single-mode resets/withdrawals first
        if 'turn_reset' in modes:
            nxt, act = _apply_turn_reset(old, cur, contract, cat)
            if act: cur = nxt; actions.append(act)
        elif 'explicit_withdrawal' in modes:
            nxt, act = _apply_explicit_withdrawal(old, cur, contract, cat)
            if act: cur = nxt; actions.append(act)
        else:
            # Ordered composable relational passes
            if 'subset_scalar_scope' in modes and isinstance(cur, exp.Select):
                nxt, act = _apply_subset_scalar_scope(case, old, cur, cat)
                if act: cur = nxt; actions.append(act)
            if 'set_intersect_unsat' in modes and isinstance(cur, exp.Select):
                nxt, act = _apply_set_intersect_unsat(old, cur, cat)
                if act: cur = nxt; actions.append(act)
            if 'set_intersect_both' in modes and isinstance(cur, exp.Select):
                nxt, act = _apply_set_intersect_both(cur, cat)
                if act: cur = nxt; actions.append(act)
            if 'set_union_additive' in modes and isinstance(cur, exp.Select):
                nxt, act = _apply_set_union_additive(old, cur, cat)
                if act: cur = nxt; actions.append(act)
            if 'set_except_negation' in modes and isinstance(cur, exp.Select):
                nxt, act = _apply_set_except_negation(old, cur, cat)
                if act: cur = nxt; actions.append(act)
            if 'aggregate_population' in modes and isinstance(cur, exp.Select):
                nxt, act = _apply_aggregate_population(old, cur, cat)
                if act: cur = nxt; actions.append(act)
            if 'agg_to_detail' in modes and isinstance(cur, exp.Select):
                nxt, act = _apply_agg_to_detail(case, old, cur, cat)
                if act: cur = nxt; actions.append(act)
            if 'detail_to_count' in modes and isinstance(cur, exp.Select):
                nxt, act = _apply_detail_to_count(case, old, cur, cat)
                if act: cur = nxt; actions.append(act)
            if 'per_entity_fk_agg' in modes and isinstance(cur, exp.Select):
                nxt, act = _apply_per_entity_fk_agg(old, cur, cat)
                if act: cur = nxt; actions.append(act)
            if 'frame_and_edge_preserve' in modes and isinstance(cur, exp.Select):
                nxt, act = _apply_frame_and_edge_preserve(case, old, cur, cat)
                if act: cur = nxt; actions.append(act)
            if 'top1_anti_hardcode' in modes and isinstance(cur, exp.Select):
                nxt, act = _apply_top1_anti_hardcode(case, old, cur, cat)
                if act: cur = nxt; actions.append(act)
            if 'additive_projection' in modes and isinstance(cur, exp.Select):
                nxt, act = _apply_additive_projection(old, cur, cat)
                if act: cur = nxt; actions.append(act)
            if 'grain_distinct_preserve' in modes and isinstance(cur, exp.Select):
                nxt, act = _apply_grain_distinct_preserve(old, cur, cat)
                if act: cur = nxt; actions.append(act)
            if multiplicity_policy and 'secondary_multiplicity' in modes and isinstance(cur, exp.Select):
                nxt, act = _apply_secondary_multiplicity(case, old, cur, cat)
                if act: cur = nxt; actions.append(act)

        if actions:
            cand = _valid_sql(cur)
            if cand and cand != incoming_sql:
                res.update(SQL=cand, changed=True, status='applied', actions=actions)
            else:
                res['status'] = 'already_satisfied'
        else:
            res['status'] = 'already_satisfied'
    except Exception as e:
        res.update(SQL=incoming_sql, changed=False, status='unknown', failure=f'{type(e).__name__}: {e}')
    return res


def ordinary_carryover_v8(case, incoming_sql, meta, contract=None):
    """Fair same-information simple flat carryover control (no FK->PK lossless equiv, no set-op unsat, no outer-scope leak, no join-edge/per-entity FK agg)."""
    contract = contract or compile_contract(case, meta)
    out = {'SQL': incoming_sql, 'changed': False, 'status': contract['status'], 'failure': None}
    if contract['status'] != 'explicit':
        return out
    cat = catalog_map(meta)
    old = parse_select(case.get('old_SQL') or '')
    new = parse_select(incoming_sql)
    if old is None or new is None or not is_flat_select(old) or not is_flat_select(new):
        return out
    old = normalize_sqlite_dqs(old, cat)
    new = normalize_sqlite_dqs(new, cat)
    modes = contract['modes']
    try:
        p = new.copy()
        changed = False
        if 'turn_reset' in modes:
            nxt, act = _apply_turn_reset(old, p, contract, cat)
            if act: p = nxt; changed = True
        elif 'explicit_withdrawal' in modes:
            nxt, act = _apply_explicit_withdrawal(old, p, contract, cat)
            if act: p = nxt; changed = True
        elif 'aggregate_population' in modes:
            nxt, act = _apply_aggregate_population(old, p, cat)
            if act: p = nxt; changed = True
        elif 'additive_projection' in modes and same_frame(old, p, cat) and not old.args.get('group') and not p.args.get('group'):
            if all(isinstance(bare(e), exp.Column) for e in old.expressions + p.expressions):
                ks = {bind_col(bare(e), p, cat) for e in p.expressions}
                extra = [rebind_expr(bare(e), old, p, cat) for e in old.expressions if bind_col(bare(e), old, cat) not in ks]
                if extra:
                    p.set('expressions', extra + [e.copy() for e in p.expressions])
                    changed = True
        if changed:
            cand = _valid_sql(p)
            if cand and cand != incoming_sql:
                out.update(SQL=cand, changed=True, status='applied')
                return out
        out['status'] = 'already_satisfied'
    except Exception as e:
        out['failure'] = str(e)
    return out
