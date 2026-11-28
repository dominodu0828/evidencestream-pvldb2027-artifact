"""V1 contract, persistent raw log, independent B0, indexed B1, delta candidate.

All methods commit the same raw input log using WAL + synchronous FULL.
B1 and candidate derived state is volatile and replayable; B0 derives at read.
"""
from __future__ import annotations
import json, sqlite3, time
from collections import defaultdict
from pathlib import Path

TRUTH = Path(__file__).with_name('truth_v1.sql').read_text(encoding='utf-8')
LIMIT = 2**31-1
def integer(x, lo=0, hi=LIMIT):
    return type(x) is int and lo <= x <= hi

def config(universe, queries):
    u=list(universe)
    if any(not isinstance(k,(list,tuple)) or len(k)!=2 or not all(integer(x) for x in k) for k in u):
        raise ValueError('invalid universe')
    u=[tuple(k) for k in u]
    if len(set(u))!=len(u): raise ValueError('duplicate universe')
    if not isinstance(queries,dict): raise ValueError('queries must be mapping')
    q={}
    for name,members in queries.items():
        if not isinstance(name,str) or not name: raise ValueError('invalid query id')
        try: m={tuple(k) for k in members}
        except (TypeError,ValueError): raise ValueError('invalid member')
        if any(len(k)!=2 or not all(integer(x) for x in k) for k in m) or not m<=set(u):
            raise ValueError('outside universe')
        q[name]=m
    return set(u),q

def validate(e, universe):
    if not isinstance(e,dict): raise ValueError('event must be object')
    kind=e.get('kind')
    if kind not in ('obs','claim'): raise ValueError('invalid kind')
    fields={'event_id','kind','entity_id','version','op','cell','bucket', 'value' if kind=='obs' else 'covered'}
    if set(e)!=fields: raise ValueError('field set')
    if any(not isinstance(e[k],str) or not e[k] for k in ['event_id','entity_id']): raise ValueError('invalid id')
    if not integer(e['version'],1) or not integer(e['cell']) or not integer(e['bucket']): raise ValueError('invalid integer')
    if (e['cell'],e['bucket']) not in universe: raise ValueError('outside universe')
    if kind=='obs':
        if e['op'] not in ('upsert','retract') or not integer(e['value'],-10**9,10**9): raise ValueError('invalid obs')
    elif e['op']!='set' or not integer(e['covered'],0,1): raise ValueError('invalid claim')
    return json.dumps(e,sort_keys=True,separators=(',',':'),ensure_ascii=False)

SCHEMA='''
CREATE TABLE universe(cell INTEGER,bucket INTEGER,PRIMARY KEY(cell,bucket));
CREATE TABLE queries(query_id TEXT PRIMARY KEY);
CREATE TABLE membership(query_id TEXT,cell INTEGER,bucket INTEGER,PRIMARY KEY(query_id,cell,bucket));
CREATE INDEX membership_reverse ON membership(cell,bucket,query_id);
CREATE TABLE events(seq INTEGER PRIMARY KEY,event_id TEXT UNIQUE,kind TEXT,entity_id TEXT,
 version INTEGER,op TEXT,cell INTEGER,bucket INTEGER,value INTEGER,covered INTEGER,payload TEXT NOT NULL);
CREATE UNIQUE INDEX obs_versions ON events(entity_id,version DESC) WHERE kind='obs';
CREATE UNIQUE INDEX claim_versions ON events(cell,bucket,version DESC) WHERE kind='claim';
CREATE TABLE obs_entities(entity_id TEXT PRIMARY KEY);
'''

class Log:
    def __init__(self,path,universe=None,queries=None):
        self.path=Path(path); exists=self.path.exists()
        self.db=sqlite3.connect(self.path, check_same_thread=False)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('PRAGMA temp_store=MEMORY')
        t=time.perf_counter_ns()
        if not exists:
            self.universe,self.queries=config(universe,queries)
            self.db.executescript(SCHEMA)
            self.db.executemany('INSERT INTO universe VALUES (?,?)',sorted(self.universe))
            self.db.executemany('INSERT INTO queries VALUES (?)',[(q,) for q in sorted(self.queries)])
            self.db.executemany('INSERT INTO membership VALUES (?,?,?)',[(q,*k) for q in sorted(self.queries) for k in sorted(self.queries[q])])
            self.db.commit()
        else:
            self.universe=set(self.db.execute('SELECT cell,bucket FROM universe'))
            self.queries={q:set() for q, in self.db.execute('SELECT query_id FROM queries')}
            for q,c,b in self.db.execute('SELECT * FROM membership'): self.queries[q].add((c,b))
        self.build_ns=time.perf_counter_ns()-t
        self.entity_count=self.db.execute('SELECT COUNT(*) FROM obs_entities').fetchone()[0]
        self.last_preprocess_ns=0
        self.failed=None

    def ensure_usable(self):
        if self.failed: raise RuntimeError(self.failed)

    def append(self,e):
        self.ensure_usable()
        t=time.perf_counter_ns()
        payload=validate(e,self.universe)
        old=self.db.execute('SELECT payload FROM events WHERE event_id=?',(e['event_id'],)).fetchone()
        if old:
            if old[0]!=payload: raise ValueError('conflicting event_id')
            self.last_preprocess_ns=time.perf_counter_ns()-t
            return False
        new_entity=e['kind']=='obs' and not self.db.execute('SELECT 1 FROM obs_entities WHERE entity_id=?',(e['entity_id'],)).fetchone()
        if new_entity and self.entity_count>=10**6: raise ValueError('entity bound')
        try:
            self.db.execute('INSERT INTO events(event_id,kind,entity_id,version,op,cell,bucket,value,covered,payload) VALUES (?,?,?,?,?,?,?,?,?,?)',
                tuple(e.get(k) for k in ['event_id','kind','entity_id','version','op','cell','bucket','value','covered'])+(payload,))
            if new_entity: self.db.execute('INSERT INTO obs_entities VALUES (?)',(e['entity_id'],))
            self.db.commit()
            self.entity_count+=int(new_entity)
        except sqlite3.IntegrityError as ex:
            self.db.rollback(); raise ValueError('same key/version conflict') from ex
        except BaseException as ex:
            try: self.db.rollback()
            except Exception: pass
            self.failed=f'log transaction outcome is uncertain after {ex!r}; recover by reopening'
            raise
        self.last_preprocess_ns=time.perf_counter_ns()-t
        return True

    def history(self):
        self.ensure_usable()
        return [json.loads(x) for x, in self.db.execute('SELECT payload FROM events ORDER BY seq')]
    def close(self): self.db.close()

def out(n,s,c,d): return (n,s,c,d,c/d if d else None)

class B0:
    name='B0_full_sql'
    def __init__(self,path,universe=None,queries=None): self.log=Log(path,universe,queries)
    def update(self,e): return self.log.append(e)
    def read(self):
        self.log.ensure_usable()
        return {r[0]:tuple(r[1:]) for r in self.log.db.execute(TRUTH)}
    def close(self): self.log.close()

class B1(B0):
    name='B1_indexed_partition'
    def __init__(self,path,universe=None,queries=None):
        super().__init__(path,universe,queries)
        self.failed=None
        d=self.log.db
        d.executescript('''
        CREATE TEMP TABLE latest_obs(entity_id TEXT PRIMARY KEY,version INTEGER,op TEXT,cell INTEGER,bucket INTEGER,value INTEGER);
        CREATE INDEX temp.active_cell ON latest_obs(cell,bucket,op);
        CREATE TEMP TABLE latest_claim(cell INTEGER,bucket INTEGER,version INTEGER,covered INTEGER,PRIMARY KEY(cell,bucket));
        CREATE TEMP TABLE cell_state(cell INTEGER,bucket INTEGER,n INTEGER,s INTEGER,covered INTEGER,PRIMARY KEY(cell,bucket));
        CREATE TEMP TABLE result(query_id TEXT PRIMARY KEY,n INTEGER,s INTEGER,covered INTEGER,expected INTEGER);
        INSERT INTO cell_state SELECT cell,bucket,0,0,0 FROM universe;
        INSERT INTO result SELECT q.query_id,0,0,0,COUNT(m.cell) FROM queries q LEFT JOIN membership m USING(query_id) GROUP BY q.query_id;
        ''')
        for e in self.log.history(): self._apply(e)
        d.commit()

    def _apply(self,e):
        d=self.log.db; k=(e['cell'],e['bucket']); touched={k}
        if e['kind']=='obs':
            old=d.execute('SELECT version,op,cell,bucket FROM latest_obs WHERE entity_id=?',(e['entity_id'],)).fetchone()
            if old and old[0]>=e['version']: return
            if old and old[1]=='upsert': touched.add((old[2],old[3]))
            d.execute('INSERT OR REPLACE INTO latest_obs VALUES (?,?,?,?,?,?)',tuple(e[x] for x in ['entity_id','version','op','cell','bucket','value']))
        else:
            old=d.execute('SELECT version FROM latest_claim WHERE cell=? AND bucket=?',k).fetchone()
            if old and old[0]>=e['version']: return
            d.execute('INSERT OR REPLACE INTO latest_claim VALUES (?,?,?,?)',(*k,e['version'],e['covered']))
        affected=set()
        for key in touched:
            row=d.execute('''SELECT COUNT(o.entity_id),COALESCE(SUM(o.value),0) FROM latest_obs o
                JOIN latest_claim c ON o.cell=c.cell AND o.bucket=c.bucket
                WHERE o.cell=? AND o.bucket=? AND o.op='upsert' AND c.covered=1''',key).fetchone()
            d.execute('UPDATE cell_state SET n=?,s=?,covered=? WHERE cell=? AND bucket=?',(row[0],row[1],int(row[0]>0),*key))
            affected.update(q for q, in d.execute('SELECT query_id FROM membership WHERE cell=? AND bucket=?',key))
        for q in sorted(affected):
            n,s,c=d.execute('''SELECT COALESCE(SUM(c.n),0),COALESCE(SUM(c.s),0),COALESCE(SUM(c.covered),0)
                FROM membership m JOIN cell_state c USING(cell,bucket) WHERE m.query_id=?''',(q,)).fetchone()
            d.execute('UPDATE result SET n=?,s=?,covered=? WHERE query_id=?',(n,s,c,q))

    def _ensure_usable(self):
        self.log.ensure_usable()
        if self.failed: raise RuntimeError(self.failed)

    def update(self,e):
        self._ensure_usable()
        if not self.log.append(e): return False
        try:
            self._apply(e)
            self.log.db.commit()
        except Exception as ex:
            self.failed=f'derived update or commit failed after log commit: {ex!r}; recover by reopening'
            raise
        return True
    def read(self):
        self._ensure_usable()
        return {q:out(n,s,c,d) for q,n,s,c,d in self.log.db.execute('SELECT * FROM result ORDER BY query_id')}

class Candidate(B0):
    name='C_delta'
    def __init__(self,path,universe=None,queries=None):
        super().__init__(path,universe,queries)
        self.failed=None
        self.latest={}; self.claims={}; self.raw=defaultdict(lambda:[0,0]); self.cells={k:(0,0,0) for k in self.log.universe}
        self.reverse=defaultdict(list)
        self.results={q:out(0,0,0,len(m)) for q,m in self.log.queries.items()}
        for q,m in self.log.queries.items():
            for k in m: self.reverse[k].append(q)
        for e in self.log.history(): self._apply(e)

    def _apply(self,e):
        k=e['cell'],e['bucket']; touched=set()
        if e['kind']=='claim':
            old=self.claims.get(k)
            if old and old['version']>=e['version']: return
            self.claims[k]=e.copy(); touched.add(k)
        else:
            old=self.latest.get(e['entity_id'])
            if old and old['version']>=e['version']: return
            if old and old['op']=='upsert':
                ok=old['cell'],old['bucket']; self.raw[ok][0]-=1; self.raw[ok][1]-=old['value']; touched.add(ok)
            self.latest[e['entity_id']]=e.copy()
            if e['op']=='upsert': self.raw[k][0]+=1; self.raw[k][1]+=e['value']; touched.add(k)
        for key in touched:
            n,s=self.raw[key]; claim=self.claims.get(key)
            new=(n,s,1) if n>0 and claim and claim['covered']==1 else (0,0,0)
            old=self.cells[key]
            if old==new: continue
            delta=tuple(new[i]-old[i] for i in range(3)); self.cells[key]=new
            for q in self.reverse[key]:
                a,b,c,d,_=self.results[q]; self.results[q]=out(a+delta[0],b+delta[1],c+delta[2],d)
    def _ensure_usable(self):
        self.log.ensure_usable()
        if self.failed: raise RuntimeError(self.failed)

    def update(self,e):
        self._ensure_usable()
        if not self.log.append(e): return False
        try: self._apply(e)
        except Exception as ex:
            self.failed=f'derived update failed after log commit: {ex!r}; recover by reopening'
            raise
        return True
    def read(self):
        self._ensure_usable()
        return dict(sorted(self.results.items()))

METHODS={x.name:x for x in [B0,B1,Candidate]}
