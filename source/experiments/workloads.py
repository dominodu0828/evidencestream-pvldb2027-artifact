"""Deterministic fixtures; events and workload descriptions are frozen before runs."""
import csv,json,os,random
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def obs(i,entity,v,k,value=0,op='upsert'):
    return dict(event_id=i,kind='obs',entity_id=entity,version=v,op=op,cell=k[0],bucket=k[1],value=value)
def claim(i,v,k,covered):
    return dict(event_id=i,kind='claim',entity_id=f'{k[0]}:{k[1]}',version=v,op='set',cell=k[0],bucket=k[1],covered=covered)
def pack(name,u,q,e,description):
    return dict(name=name,universe=u,queries={k:sorted(v) for k,v in q.items()},events=e,description=description)
def directed():
    u=[(0,0),(1,0),(0,1)];q={'all':u,'first':u[:1],'empty':[]}
    e=[claim('c1',1,u[0],1),obs('o1','A',1,u[0],0),obs('o2','B',1,u[0],7),
       obs('o3','A',3,u[0],5),obs('o4','A',2,u[0],99),obs('o3','A',3,u[0],5),
       obs('o5','B',2,u[0],0,'retract'),claim('c2',2,u[0],0),claim('c3',3,u[0],1),
       obs('o6','A',4,u[0],0,'retract'),claim('c4',1,u[1],1),obs('o7','C',1,u[0],-3),
       obs('o8','C',2,u[1],4),claim('c5',1,u[2],1),obs('o9','C',3,u[2],9),
       obs('o10','C',4,u[0],0,'retract'),claim('c0',1,u[0],0)]
    # Last event intentionally conflicts with existing claim version: tested separately.
    return pack('directed',u,q,e[:-1],'Hand-derived expected outputs; zero/late/replay/retract/move/bucket/negative.')
def synthetic(seed=12,n=140,size=24,fanout=5):
    rng=random.Random(seed);u=[(i,0) for i in range(size)]
    q={f'q{i:03}':[k for k in u if (k[0]+i)%max(2,fanout)!=0] for i in range(fanout)}
    q['empty']=[];e=[claim(f'init{k[0]}',1,k,1) for k in u];vs={};cs={k:1 for k in u}
    for i in range(n):
        k=rng.choice(u)
        if i%7==0:
            cs[k]+=1;e.append(claim(f'c{i}',cs[k],k,int(i%14!=0)))
        else:
            a=f'ent{rng.randrange(max(1,n//5))}';vs[a]=vs.get(a,0)+1
            e.append(obs(f'o{i}',a,vs[a],k,rng.randrange(-20,21),'retract' if i%11==0 else 'upsert'))
    rng.shuffle(e);e.extend([dict(x) for x in e[:8]])
    return pack(f'synthetic_s{seed}_f{fanout}',u,q,e,'Synthetic shuffled revision stream, seed '+str(seed))
def real(patch,fanout=4):
    manifest=json.loads((ROOT/'data_manifest.json').read_text(encoding='utf-8'))
    manifest_path=Path(os.environ.get('EVIDENCESTREAM_DATA_MANIFEST_PATH',manifest['manifest_path']))
    if not manifest_path.is_file(): raise FileNotFoundError(manifest_path)
    d=manifest_path.parent
    rows=[{k:int(v) for k,v in r.items()} for r in csv.DictReader((d/'pixels.csv').open(encoding='utf-8')) if int(r['patch'])==patch]
    # Top-left 16x16, fixed independently of QA outcomes; preserve 32-wide source cell IDs.
    rows=[r for r in rows if r['cell']%1024//32<16 and r['cell']%32<16]
    u=[(r['cell'],0) for r in rows]
    q={f'q{i:03}':[k for j,k in enumerate(u) if i==0 or (j+i)%7!=0] for i in range(fanout)};q['empty']=[]
    e=[]
    for r in rows:
        k=(r['cell'],0);e.append(claim(f'qa{r["cell"]}',1,k,r['accepted']))
        if r['present']: e.append(obs(f'obs{r["cell"]}',str(r['cell']),1,k,r['red_dn']))
    base=len(e)
    for i,r in enumerate(rows[:48]):
        k=(r['cell'],0)
        if i%3==0: e.append(claim(f'synth_qa{i}',2,k,1-r['accepted']))
        elif r['present']: e.append(obs(f'synth_obs{i}',str(r['cell']),2,k,r['red_dn']+1,'retract' if i%3==1 else 'upsert'))
    return pack(f'hls_patch{patch}_f{fanout}',u,q,e,dict(source_manifest=str(d/'data_manifest.json'),initial_events=base,
        synthetic_revision_events=len(e)-base,arrival_order='QA then value per pixel; synthetic revisions appended; not real timing'))
