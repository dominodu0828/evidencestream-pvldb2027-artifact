from pathlib import Path
import hashlib,json
repo=Path(r'D:\PVLDB_2027\EvidenceStream\paper_draft_v1_20261119\github_supplement_v0.9_20261129')
manifest_path=repo/'SHA256_MANIFEST.json'
files=[]
for p in sorted(repo.rglob('*')):
    if not p.is_file() or '.git' in p.parts or p == manifest_path or p.name == manifest_path.name+'.sha256':
        continue
    b=p.read_bytes()
    files.append({'path':p.relative_to(repo).as_posix(),'bytes':len(b),'sha256':hashlib.sha256(b).hexdigest()})
raw=(json.dumps(files,indent=2,ensure_ascii=False)+'\n').encode()
manifest_path.write_bytes(raw)
digest=hashlib.sha256(raw).hexdigest()
(repo/(manifest_path.name+'.sha256')).write_text(f'{digest}  {manifest_path.name}\n',encoding='ascii')
print('files',len(files),'manifest_sha256',digest)
