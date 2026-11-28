"""Corrupt disposable DB copies to verify row checks reject independent defects."""
import importlib.util
import json
import sys
import sqlite3
import tarfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('audit',ROOT/'scripts/audit_raw_archive_independent.py')
audit=importlib.util.module_from_spec(spec);spec.loader.exec_module(audit)
OUT=ROOT/'raw_archives'/('independent_audit_20261124_negative_controls' + (sys.argv[1] if len(sys.argv)>1 else ''))
OUT.mkdir(exist_ok=False)
archive=ROOT/'raw_archives/evidencestream-optimized-matrix-raw-with-coverage-20261123T162854Z.tar.xz'
with tarfile.open(archive) as tf:
    name=next(n for n in tf.getnames() if n.endswith('matrix_fix1seven/high_accept_f4/w0_r0_B2_feldera/state.sqlite'))
    raw=tf.extractfile(name).read()
w=json.loads((ROOT/'experiments/bench_workloads_v2_fix1_20261121_233227_178949/high_accept_f4.json').read_bytes())
expected=audit.reconstruction(w)[-1]
results=[]
for label,sql,error in [
    ('accept_before_durable','UPDATE deliveries SET input_accept_ack_ns=1 WHERE seq=1 AND generation=1','ack row'),
    ('missing_recovery_delivery','DELETE FROM deliveries WHERE seq=640 AND generation=2','ack count'),
    ('changed_event_column','UPDATE accepted_events SET version=version+1 WHERE seq=1','event row'),
]:
    path=OUT/(label+'.sqlite');path.write_bytes(raw)
    con=sqlite3.connect(path);con.execute(sql);con.commit();con.close()
    audit.MEMBERS[name]=path.read_bytes()
    try:
        audit.db_audit(name,w,expected,OUT/'readonly_copy.sqlite')
    except AssertionError as ex:
        if error not in str(ex): raise
        results.append({'case':label,'mutation_sql':sql,'status':'REJECTED_AS_EXPECTED','reason':str(ex),'sha256':audit.sha(path.read_bytes())})
    else:
        raise AssertionError('negative control not rejected: '+label)
report={'status':'PASSED','script_sha256':audit.sha(Path(__file__).read_bytes()),'auditor_sha256':audit.sha((ROOT/'scripts/audit_raw_archive_independent.py').read_bytes()),'scope':'Disposable modified SQLite copies only. Database hash precheck deliberately omitted to reach row-semantic assertions. No engine executed.','cases':results}
(OUT/'negative_controls.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report,indent=2))
