"""Contract-led differential, hand oracle, metamorphic, negative-control,
failure-boundary and crash-recovery checks.

B3 scope (2026-11-18): extends the original 12,327-check run with
  - hand expectations for the `first` and `empty` queries (SEMANTICS_V1_AUDIT.md §3),
  - reject-then-next-valid-input paths,
  - order metamorphism for equal-key different-version arrivals,
  - tombstone-no-resurrection focused cases,
  - failed-state injection (derived update raises after log commit),
  - abrupt process termination recovery (os._exit child, not power-loss),
  - oracle negative controls (three directed mutants plus last-arrival-wins must be detected).
B2 (Feldera) is not runnable on this host; four-way comparison remains three-way
plus an explicit pending marker.
"""
import copy,datetime,hashlib,importlib.util,json,pathlib,random,sys,csv,subprocess
ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'experiments')]
from engines import B0,B1,Candidate,config,out
from workloads import directed,synthetic,real,obs,claim
RUN=ROOT/'runs'/('gate_ab_correctness_'+datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
RUN.mkdir(parents=True); rows=[]
def dump(name,x): (RUN/name).write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf-8')
def digest(x): return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def row(test,step,method,ok,expected,actual):
    rows.append(dict(test=test,step=step,method=method,match=ok,expected_digest=digest(expected),actual_digest=digest(actual)))
    if not ok: dump('counterexample.json',dict(test=test,step=step,method=method,expected=expected,actual=actual)); raise AssertionError(rows[-1])
def prop(pid,claim_,transform,status='COMPLETED'):
    template={}
    template.update(record_type='executed_property',property_id=pid,claim=claim_,system_revision=digest({p.name:p.read_text(encoding='utf-8') for p in (ROOT/'src').glob('*') if p.is_file()}),
                    specification=dict(source='SEMANTICS_V1.md',sha256=hashlib.sha256((ROOT/'SEMANTICS_V1.md').read_bytes()).hexdigest(),trusted_independently_of_subject=True),
                    domain=dict(history_bound='fixtures and seeds 20..29, <= 280 events/stream; real windows <= 560',preconditions=['valid V1 finite workload; no conflicting versions in reorder/replay tests']),
                    transformation=transform,oracle=dict(expected='complete outputs equal contract',independent_basis='SQL ROW_NUMBER reconstruction plus hand-authored directed expected outputs (SEMANTICS_V1_AUDIT.md) and mutation-detection negative controls',shared_dependencies=['Python','SQLite','input validator'],independence_limitations='shared ingestion can correlate defects; hand tables and mutant-detection controls supplement'),
                    controls=[dict(case='P0 unknown kind accepted and empty membership failure; four oracle mutants must diverge',expected='negative controls detected')],
                    execution=dict(status=status,command=[sys.executable,*sys.argv],exit_code=0,actual='all applicable checks match',seed=list(range(20,30)),artifacts=['correctness.csv']),
                    evidence=dict(status='EMPIRICALLY_SUPPORTED',proof_method=None,limitations=['Finite empirical tests; no proof. Crash recovery covers abrupt process termination (os._exit after commit), not OS crash or power loss.']))
    properties.append(template)
properties=[]

# Hand-derived full expectation table for the directed workload (all three queries),
# independently recomputed in SEMANTICS_V1_AUDIT.md §3. (n,s,covered) per query; the
# driver supplies expected_cells and ratio per query definition.
HAND_ALL=[(0,0,0),(1,0,1),(2,7,1),(2,12,1),(2,12,1),(2,12,1),(1,5,1),(0,0,0),(1,5,1),(0,0,0),(0,0,0),(1,-3,1),(1,4,1),(1,4,1),(1,9,1),(0,0,0)]
HAND_FIRST=[(0,0,0),(1,0,1),(2,7,1),(2,12,1),(2,12,1),(2,12,1),(1,5,1),(0,0,0),(1,5,1),(0,0,0),(0,0,0),(1,-3,1),(0,0,0),(0,0,0),(0,0,0),(0,0,0)]

try:
    # Preserve demonstrable P0 limitations without modifying original source/results.
    spec=importlib.util.spec_from_file_location('p0',ROOT/'p0_reference/prototype.py');p0=importlib.util.module_from_spec(spec);spec.loader.exec_module(p0)
    malformed=obs('bad','a',1,(0,0));malformed['kind']='unknown'
    control=dict(malformed=malformed,p0_accepted=p0.EventStore([(0,0)],{'q':{(0,0)}}).append(malformed))
    try: p0.output({(0,0):(0,0,0)},{'empty':set()})
    except Exception as e: control['empty_query_exception']=type(e).__name__
    assert control['p0_accepted'] and control['empty_query_exception']=='ZeroDivisionError'
    dump('p0_negative_controls.json',control)
    workloads=[directed()]+[synthetic(seed=s,n=200) for s in range(20,30)]
    workloads += [dict(name='empty_queries',universe=[(0,0)],queries={},events=[claim('c',1,(0,0),1),obs('o','a',1,(0,0),0)]),
                  dict(name='empty_universe',universe=[],queries={'empty':[]},events=[])]
    if (ROOT/'data_manifest.json').exists(): workloads += [real(p) for p in range(5)]+[real(0,32)]
    hand=[(0,0,0),(1,0,1),(2,7,1),(2,12,1),(2,12,1),(2,12,1),(1,5,1),(0,0,0),(1,5,1),(0,0,0),(0,0,0),(1,-3,1),(1,4,1),(1,4,1),(1,9,1),(0,0,0)]
    for w in workloads:
        dump(w['name']+'.input.json',w)
        engines=[cls(RUN/(w['name']+'_'+cls.name+'.sqlite'),w['universe'],w['queries']) for cls in (B0,B1,Candidate)]
        for x in engines: row(w['name']+'_initial',0,x.name,x.read()==engines[0].read(),engines[0].read(),x.read())
        for i,e in enumerate(w['events'],1):
            for x in engines: x.update(e)
            truth=engines[0].read()
            if w['name']=='directed':
                n,s,c=hand[i-1];expected=(n,s,c,3,c/3)
                row('hand_oracle',i,'B0',truth['all']==expected,expected,truth['all'])
                nf,sf,cf=HAND_FIRST[i-1];expected_f=(nf,sf,cf,1,cf/1)
                row('hand_oracle_first',i,'B0',truth['first']==expected_f,expected_f,truth['first'])
                row('hand_oracle_empty',i,'B0',truth['empty']==(0,0,0,0,None),(0,0,0,0,None),truth['empty'])
            for x in engines: row(w['name'],i,x.name,x.read()==truth,truth,x.read())
        final=engines[0].read();accepted=len(engines[0].log.history())
        for x in engines:
            path=x.log.path;cls=type(x);x.close();y=cls(path)
            row(w['name']+'_recovery',0,cls.name,y.read()==final,final,y.read())
            for e in w['events']: y.update(e)
            row(w['name']+'_full_replay',0,cls.name,y.read()==final and len(y.log.history())==accepted,final,y.read());y.close()
        # Arrival-order metamorphism: B0 independent journal, not candidate-fed state.
        shuffled=copy.deepcopy(w['events']);random.Random(411).shuffle(shuffled)
        z=B0(RUN/(w['name']+'_permuted.sqlite'),w['universe'],w['queries'])
        for e in shuffled: z.update(e)
        row(w['name']+'_permutation',0,z.name,z.read()==final,final,z.read());z.close()
    # Focused §8 properties on a dedicated small workload, all three methods.
    # Hand-derived contract expectations (SEMANTICS_V1_AUDIT.md §5):
    #   1 X v3 upsert: obs without claim -> not covered            (0,0,0)
    #   2 X v2 late: older version accepted, no state change       (0,0,0)
    #   3 Y v1 same cell: second entity, still no claim            (0,0,0)
    #   4 claim (0,0)=1: two entities become covered               (2,9,1)
    #   5 X v4 retract at (1,0) (not X's cell): tombstone frees
    #     (0,0) only; Y unaffected                                 (1,4,1)
    #   6 X v2 again, different event_id: same key/version conflict
    #     REJECTED even with identical payload; no resurrection    (1,4,1)
    #   7 X v1 late below tombstone: accepted, no resurrection     (1,4,1)
    #   8 Y v2 moves to (1,0): old cell freed, new cell uncovered  (0,0,0)
    #   9 claim (1,0)=1: Y covered                                 (1,6,1)
    #  10 claim (1,0)=0: quality flip false removes contribution   (0,0,0)
    #  11 Y v3 upsert same cell/value: obs kept, claim still false (0,0,0)
    #  12 claim (1,0)=1: restored                                  (1,6,1)
    fw=dict(name='focused',universe=[(0,0),(1,0)],queries={'all':[(0,0),(1,0)],'empty':[]},
            events=[obs('f1','X',3,(0,0),5),obs('f2','X',2,(0,0),7),
                    obs('f3','Y',1,(0,0),4),
                    claim('f4',1,(0,0),1),
                    obs('f5','X',4,(1,0),0,'retract'),
                    obs('f6','X',2,(0,0),7),
                    obs('f6b','X',1,(0,0),7),
                    obs('f7','Y',2,(1,0),6),
                    claim('f8',1,(1,0),1),claim('f9',2,(1,0),0),
                    obs('f10','Y',3,(1,0),6),
                    claim('f11',3,(1,0),1)])
    dump(fw['name']+'.input.json',fw)
    fengines=[cls(RUN/('focused_'+cls.name+'.sqlite'),fw['universe'],fw['queries']) for cls in (B0,B1,Candidate)]
    focused_expected=[(0,0,0),(0,0,0),(0,0,0),(2,9,1),(1,4,1),(1,4,1),(1,4,1),(0,0,0),(1,6,1),(0,0,0),(0,0,0),(1,6,1)]
    for i,e in enumerate(fw['events'],1):
        rejected={}
        for x in fengines:
            try: x.update(e)
            except ValueError: rejected[x.name]=True
        truth=fengines[0].read()
        n,s,c=focused_expected[i-1]
        row('focused_hand',i,'B0',truth['all']==(n,s,c,2,c/2),(n,s,c,2,c/2),truth['all'])
        for x in fengines: row('focused',i,x.name,x.read()==truth,truth,x.read())
        if i==6:
            for x in fengines:
                row('focused_conflict_rejected',i,x.name,rejected.get(x.name,False),
                    dict(same_key_version_rejected=True),dict(rejected=rejected.get(x.name,False)))
            row('focused_reject_no_resurrect',i,'B0',truth['all']==(1,4,1,2,0.5),(1,4,1,2,0.5),truth['all'])
    # An effective claim makes version-order differences observable in the sum.
    for order,tag in [([claim('p0',1,(0,0),1),obs('p1','Z',3,(0,0),5),obs('p2','Z',2,(0,0),7)],'v3_first'),
                      ([claim('p0',1,(0,0),1),obs('p2','Z',2,(0,0),7),obs('p1','Z',3,(0,0),5)],'v2_first')]:
        z=B0(RUN/(tag+'.sqlite'),[(0,0)],{'q':[(0,0)]})
        for e in order: z.update(e)
        globals().setdefault('_order_snaps',{})[tag]=z.read();z.close()
    order_expected={'q':(1,5,1,1,1.0)}
    row('order_metamorphism',0,'B0',_order_snaps['v3_first']==_order_snaps['v2_first']==order_expected,
        order_expected,_order_snaps)
    class MutLastArrival(Candidate):
        name='mut_last_arrival'
        def _apply(self,e):
            if e['kind']!='obs': return super()._apply(e)
            k=e['cell'],e['bucket'];touched={k};old=self.latest.get(e['entity_id'])
            if old and old['op']=='upsert':
                ok=old['cell'],old['bucket'];self.raw[ok][0]-=1;self.raw[ok][1]-=old['value'];touched.add(ok)
            self.latest[e['entity_id']]=e.copy()
            if e['op']=='upsert': self.raw[k][0]+=1;self.raw[k][1]+=e['value']
            for key in touched:
                n,s=self.raw[key];active=self.claims.get(key)
                new=(n,s,1) if n>0 and active and active['covered']==1 else (0,0,0)
                previous=self.cells[key]
                if previous==new: continue
                delta=tuple(new[i]-previous[i] for i in range(3));self.cells[key]=new
                for q in self.reverse[key]:
                    a,b,c,d,_=self.results[q];self.results[q]=out(a+delta[0],b+delta[1],c+delta[2],d)
    mut=MutLastArrival(RUN/'negcontrol_last_arrival.sqlite',[(0,0)],{'q':[(0,0)]})
    for e in [claim('p0',1,(0,0),1),obs('p1','Z',3,(0,0),5),obs('p2','Z',2,(0,0),7)]: mut.update(e)
    row('negcontrol_last_arrival',0,mut.name,mut.read()!=order_expected,dict(detected=True),dict(detected=mut.read()!=order_expected,output=mut.read()))
    mut.close()
    # Schema and transactional rejection tests with manual rejection expectation,
    # plus reject-then-next-valid-input recovery of the stream.
    valid=obs('good','a',1,(0,0),7)
    cases=[]
    for k in list(valid):
        e=dict(valid);del e[k];cases.append(('missing_'+k,e))
    for key,value in [('kind','unknown'),('version',0),('version',True),('version',1.0),('version',2**31),('cell',-1),('bucket',True),('value',None),('value',True),('value',10**9+1),('event_id',''),('entity_id',''),('op','delete'),('cell',99),('extra',1)]:
        e=dict(valid);e[key]=value;cases.append((f'invalid_{key}_{value}',e))
    for v in [True,2,'1',None]:
        e=claim('badclaim',1,(0,0),v);cases.append(('invalid_covered_'+str(v),e))
    cases += [('event_conflict',dict(valid,value=8)),('obs_version_conflict',dict(valid,event_id='new')),
              ('claim_version_conflict',claim('newc',1,(0,0),1)),('not_object',[])]
    for cls in (B0,B1,Candidate):
        x=cls(RUN/('invalid_'+cls.name+'.sqlite'),[(0,0)],{'q':[(0,0)]})
        x.update(claim('c',1,(0,0),1));x.update(valid)
        for i,(label,e) in enumerate(cases):
            prior=x.read();history=x.log.history();rejected=False
            try: x.update(e)
            except ValueError: rejected=True
            ok=rejected and x.read()==prior and x.log.history()==history
            row(label,i,cls.name,ok,dict(rejected=True,state=prior),dict(rejected=rejected,state=x.read()))
        # §6.4.3: after the whole rejection battery, the next valid input must be
        # accepted and fully processed.
        x.update(obs('post_reject','b',1,(0,0),9))
        row('reject_then_valid',0,cls.name,x.read()=={'q':(2,16,1,1,1.0)},{'q':(2,16,1,1,1.0)},x.read())
        x.close()
    for i,(u,q) in enumerate([([(0,0),(0,0)],{}),([(True,0)],{}),([(0,0)],{'q':[(2,0)]}),([],{'':[]})]):
        rejected=False
        try:config(u,q)
        except ValueError: rejected=True
        row('invalid_config',i,'config',rejected,True,rejected)
    # §6.4.1 failed-state injection: derived update raises after the log commit.
    for cls in (B1,Candidate):
        x=cls(RUN/('failstate_'+cls.name+'.sqlite'),[(0,0)],{'q':[(0,0)]})
        x.update(claim('c',1,(0,0),1));x.update(obs('o1','a',1,(0,0),5))
        def boom(e): raise ValueError('injected derived-state failure')  # instance attribute: not bound, no self
        x._apply=boom
        injected=False
        try: x.update(obs('o2','b',1,(0,0),6))
        except ValueError: injected=True
        read_refused=False
        try: x.read()
        except RuntimeError: read_refused=True
        committed=len(x.log.history())
        update_refused=False
        try: x.update(obs('o3','c',1,(0,0),100))
        except RuntimeError: update_refused=True
        history_unchanged=len(x.log.history())==committed
        x.close()
        y=cls(RUN/('failstate_'+cls.name+'.sqlite'))
        row('failstate',0,cls.name,injected and read_refused and update_refused and history_unchanged
            and y.read()=={'q':(2,11,1,1,1.0)} and len(y.log.history())==committed,
            dict(injected=True,read_refused=True,update_refused=True,history_unchanged=True,
                 recovered={'q':(2,11,1,1,1.0)},history=committed),
            dict(injected=injected,read_refused=read_refused,update_refused=update_refused,
                 history_unchanged=history_unchanged,recovered=y.read(),history=len(y.log.history())))
        y.close()
    # §6.4.2 abrupt process termination: committed prefix survives os._exit.
    dw=directed();dw_path=RUN/'directed.input.json'
    for cls in (B0,B1,Candidate):
        for k in (5,8,len(dw['events'])):
            db=RUN/('crash_'+cls.name+f'_k{k}.sqlite')
            r=subprocess.run([sys.executable,'-B','-X','utf8',str(ROOT/'tests'/'crash_child.py'),
                              str(db),str(dw_path),str(k),cls.name],capture_output=True,text=True)
            expected_unique=len({e['event_id'] for e in dw['events'][:k]})
            y=cls(db,dw['universe'],dw['queries'])
            recovered_ok=len(y.log.history())==expected_unique
            # committed prefix must equal an independent fresh recomputation
            ref=B0(RUN/('crash_ref_'+cls.name+f'_k{k}.sqlite'),dw['universe'],dw['queries'])
            for e in dw['events'][:k]:
                try: ref.update(e)
                except ValueError: pass
            recovered_ok=recovered_ok and y.read()==ref.read()
            ref_read=ref.read();y_read=y.read();y_hist=len(y.log.history())
            y.close();ref.close()
            row('crash_recovery',k,cls.name,r.returncode==9 and recovered_ok,
                dict(exit=9,history=expected_unique,read=ref_read),
                dict(exit=r.returncode,history=y_hist,read=y_read))
    # §8 oracle negative controls: each mutant must be DETECTED (diverge from the
    # contract), with the first divergent prefix saved; no minimization is claimed.
    class MutIgnoreClaim(Candidate):
        name='mut_ignore_claim'
        def _apply(self,e):
            k=e['cell'],e['bucket'];touched=set()
            if e['kind']=='claim': return  # mutant defect: claims ignored entirely
            old=self.latest.get(e['entity_id'])
            if old and old['version']>=e['version']: return
            if old and old['op']=='upsert':
                ok=old['cell'],old['bucket'];self.raw[ok][0]-=1;self.raw[ok][1]-=old['value'];touched.add(ok)
            self.latest[e['entity_id']]=e.copy()
            if e['op']=='upsert': self.raw[k][0]+=1;self.raw[k][1]+=e['value'];touched.add(k)
            for key in touched:
                n,s=self.raw[key]
                new=(n,s,1) if n>0 else (0,0,0)  # mutant defect: coverage ignores claim
                old=self.cells[key]
                if old==new: continue
                delta=tuple(new[i]-old[i] for i in range(3));self.cells[key]=new
                for q in self.reverse[key]:
                    a,b,c,d,_=self.results[q];self.results[q]=out(a+delta[0],b+delta[1],c+delta[2],d)
    class MutMoveOnlyAdd(Candidate):
        name='mut_move_only_add'
        def _apply(self,e):
            if e['kind']=='obs' and e['op']=='upsert':
                self.latest[e['entity_id']]=e.copy()  # mutant defect: old cell contribution never removed
                self.raw[(e['cell'],e['bucket'])][0]+=1;self.raw[(e['cell'],e['bucket'])][1]+=e['value']
                key=(e['cell'],e['bucket']);n,s=self.raw[key];claim=self.claims.get(key)
                new=(n,s,1) if n>0 and claim and claim['covered']==1 else (0,0,0)
                old=self.cells[key]
                if old!=new:
                    delta=tuple(new[i]-old[i] for i in range(3));self.cells[key]=new
                    for q in self.reverse[key]:
                        a,b,c,d,_=self.results[q];self.results[q]=out(a+delta[0],b+delta[1],c+delta[2],d)
                return
            return super()._apply(e)
    class MutFilterRetractFirst(B0):
        name='mut_filter_retract_first'
        TRUTH=TRUTH_MUT='''WITH ranked_obs AS (
 SELECT *, ROW_NUMBER() OVER (PARTITION BY entity_id ORDER BY version DESC) rn
 FROM events WHERE kind='obs' AND op='upsert'
), ranked_claim AS (
 SELECT *, ROW_NUMBER() OVER (PARTITION BY cell,bucket ORDER BY version DESC) rn
 FROM events WHERE kind='claim'
), vals AS (
 SELECT cell,bucket,COUNT(*) n,SUM(value) s FROM ranked_obs
 WHERE rn=1 GROUP BY cell,bucket
), cells AS (
 SELECT u.cell,u.bucket,
 CASE WHEN c.covered=1 AND v.n>0 THEN v.n ELSE 0 END n,
 CASE WHEN c.covered=1 AND v.n>0 THEN v.s ELSE 0 END s,
 CASE WHEN c.covered=1 AND v.n>0 THEN 1 ELSE 0 END covered
 FROM universe u LEFT JOIN ranked_claim c
 ON c.cell=u.cell AND c.bucket=u.bucket AND c.rn=1
 LEFT JOIN vals v ON v.cell=u.cell AND v.bucket=u.bucket
)
SELECT q.query_id,COALESCE(SUM(c.n),0),COALESCE(SUM(c.s),0),
 COALESCE(SUM(c.covered),0),COUNT(m.cell),
 CASE WHEN COUNT(m.cell)>0 THEN CAST(COALESCE(SUM(c.covered),0) AS REAL)/COUNT(m.cell) ELSE NULL END
FROM queries q LEFT JOIN membership m ON q.query_id=m.query_id
LEFT JOIN cells c ON c.cell=m.cell AND c.bucket=m.bucket
GROUP BY q.query_id ORDER BY q.query_id;'''
        def read(self): return {r[0]:tuple(r[1:]) for r in self.log.db.execute(self.TRUTH)}
    for mut_cls,trigger_desc in [(MutIgnoreClaim,'claim flip false must remove coverage'),
                                 (MutMoveOnlyAdd,'entity move must free the old cell'),
                                 (MutFilterRetractFirst,'tombstone must beat older upsert versions')]:
        m=mut_cls(RUN/('negcontrol_'+mut_cls.name+'.sqlite'),dw['universe'],dw['queries'])
        ref=B0(RUN/('negcontrol_ref_'+mut_cls.name+'.sqlite'),dw['universe'],dw['queries'])
        first_diff=None
        for i,e in enumerate(dw['events'],1):
            try: m.update(e)
            except ValueError: pass
            try: ref.update(e)
            except ValueError: pass
            if m.read()!=ref.read():
                first_diff=dict(first_divergent_step=i,event_id=e['event_id'],mutant=m.read(),contract=ref.read());break
        row('negcontrol_'+mut_cls.name,0,mut_cls.name,first_diff is not None,
            dict(detected=True,trigger=trigger_desc),dict(detected=first_diff is not None,counterexample=first_diff))
        if first_diff: dump('negcontrol_'+mut_cls.name+'.counterexample.json',first_diff)
        m.close();ref.close()
    for pid,c,t in [('ES-OUTPUT','All full outputs match independent SQL and manual fixtures','single arrival'),
                    ('ES-REPLAY','Identical replay preserves state and journal size','replay entire history'),
                    ('ES-ORDER','Valid event permutation preserves final snapshot','shuffle with seed 411'),
                    ('ES-ORDER2','v3-before-v2 and v2-before-v3 give the same final snapshot','two arrival orders of one pair'),
                    ('ES-REJECT','Malformed and conflicting input leaves state unchanged; next valid input processed','mutate one field or duplicate key/version, then send a valid event'),
                    ('ES-RECOVER','Reopen committed log reproduces full output','close and construct fresh engine'),
                    ('ES-CRASH','Committed prefix survives abrupt process termination (os._exit)','apply k events in a child process, os._exit(9), reopen'),
                    ('ES-FAILSTATE','Derived-update failure after log commit refuses reads and writes until recovery','inject exception into derived update, refuse another update, reopen from log'),
                    ('ES-NEGCTRL','Deliberate oracle mutants are detected by this verifier','run four defective variants against the contract')]:
        prop(pid,c,t)
    dump('properties.json',properties)
    with (RUN/'correctness.csv').open('w',newline='',encoding='utf-8') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    dump('run_manifest.json',dict(command=[sys.executable,*sys.argv],exit_code=0,checks=len(rows),mismatches=0,
        workloads=len(workloads),
        methods=dict(three_way=['B0_full_sql','B1_indexed_partition','C_delta'],b2='PENDING_ENGINE_UNAVAILABLE_ON_THIS_HOST'),
        semantics_sha256=hashlib.sha256((ROOT/'SEMANTICS_V1.md').read_bytes()).hexdigest(),
        audit_sha256=hashlib.sha256((ROOT/'SEMANTICS_V1_AUDIT.md').read_bytes()).hexdigest(),
        sources={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for sub in ['src','tests','experiments'] for p in (ROOT/sub).glob('*') if p.is_file()}))
    (ROOT/'results').mkdir(exist_ok=True)
    (ROOT/'results/latest_correctness.json').write_text(json.dumps(dict(run=str(RUN)),indent=2),encoding='utf-8')
    print(json.dumps(dict(run=str(RUN),checks=len(rows),mismatches=0,b2='PENDING')))
except Exception:
    dump('run_manifest.json',dict(command=[sys.executable,*sys.argv],exit_code=1,completed_checks=len(rows)))
    raise
