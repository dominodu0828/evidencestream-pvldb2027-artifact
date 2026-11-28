"""Receive the immutable final cloud review archive; never execute received code."""
import base64
import hashlib
import io
import json
import tarfile
from pathlib import Path, PurePosixPath

RUN = Path(__file__).resolve().parents[1] / 'runs/codex_cloud_handoff_20261123_144725_169483'
EXPECTED = '3f384d708dfb75e9a916c51e03ca07b1be8f7b84e8b665bba3f645db0534afa3'
chunks = []
for start in range(0, 50, 10):
    chunks.extend(json.loads((RUN / f'final_chunks_{start:02d}.json').read_bytes()))
chunks.sort(key=lambda c: c['index'])
assert [c['index'] for c in chunks] == list(range(50))
assert all(c['total'] == 50 and c['archive_bytes'] == 437700 and c['archive_sha256'] == EXPECTED for c in chunks)
data = base64.b64decode(''.join(c['base64_chunk'] for c in chunks), validate=True)
assert len(data) == 437700 and hashlib.sha256(data).hexdigest() == EXPECTED
archive = RUN / 'evidencestream-final-matrix-review.tar.xz'
if archive.exists():
    assert archive.read_bytes() == data
else:
    archive.write_bytes(data)
dest = RUN / 'final_matrix_received'
assert not dest.exists(), 'Refuse to overwrite existing received evidence'
contents = {}
with tarfile.open(fileobj=io.BytesIO(data), mode='r:xz') as tar:
    members = tar.getmembers()
    assert len(members) < 10000 and sum(m.size for m in members) < 300_000_000
    for member in members:
        path = PurePosixPath(member.name)
        assert not path.is_absolute() and '..' not in path.parts
        assert '\\' not in member.name and ':' not in member.name
        if member.isdir():
            continue
        name = path.as_posix()
        assert member.isfile() and name not in contents
        contents[name] = tar.extractfile(member).read()
dest.mkdir()
for name, content in contents.items():
    target = (dest / name).resolve()
    assert target.is_relative_to(dest.resolve())
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('xb') as f:
        f.write(content)
receipt = dict(status='ARCHIVE_HASH_VERIFIED_CONTENTS_PENDING_REVIEW',archive_bytes=len(data),
               archive_sha256=EXPECTED,files=len(contents),paths=sorted(contents),
               production_sources_modified=False)
(RUN/'final_matrix_receipt.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8')
print(json.dumps({k:v for k,v in receipt.items() if k!='paths'},indent=2))
print(json.dumps(sorted({p.split('/')[0] for p in contents})))
