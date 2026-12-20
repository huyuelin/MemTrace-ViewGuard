"""Exact existing read-only SQLite helpers plus bounded prompt display."""
from pathlib import Path
import sqlite3,time,re,json,hashlib
def open_db(path):
    con=sqlite3.connect(path.resolve().as_uri()+'?mode=ro&immutable=1',uri=True)
    con.execute('PRAGMA query_only=ON');con.execute('PRAGMA temp_store=MEMORY')
    def authorize(action,a,b,database,trigger):
        if action in {sqlite3.SQLITE_SELECT,sqlite3.SQLITE_READ,sqlite3.SQLITE_RECURSIVE}:return sqlite3.SQLITE_OK
        if action==sqlite3.SQLITE_FUNCTION and (b or '').lower() not in {'load_extension','readfile','writefile','fts3_tokenizer'}:return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    con.set_authorizer(authorize);return con

def execute(con,sql):
    begin=time.perf_counter()
    if not isinstance(sql,str) or not re.match(r'^\s*(SELECT|WITH)\b',sql,re.I):return {'status':'not_SELECT','submitted_answer':False}
    con.set_progress_handler(lambda:int(time.perf_counter()-begin>3),10000)
    try:
        rows=con.execute(sql).fetchmany(100001)
        return {'status':'complete' if len(rows)<=100000 else 'row_limit','rows':rows[:100000],
                'seconds':time.perf_counter()-begin,'submitted_answer':len(rows)<=100000}
    except sqlite3.Error as e:return {'status':'SQL_error_or_timeout','error':str(e),'submitted_answer':False,'seconds':time.perf_counter()-begin}
    finally:con.set_progress_handler(None,0)

def shown(obs):
    result={k:v for k,v in obs.items() if k!='rows'}
    if 'rows' in obs:
        rows=obs['rows'];result['rows']=[[v[:1000] if isinstance(v,str) else v for v in r] for r in rows[:20]]
        result['total_rows']=len(rows);result['row_display_truncated']=len(rows)>20 or any(isinstance(v,str) and len(v)>1000 for r in rows[:20] for v in r)
        result['full_rows_SHA256']=hashlib.sha256(json.dumps(rows,ensure_ascii=False).encode()).hexdigest()
    return result
