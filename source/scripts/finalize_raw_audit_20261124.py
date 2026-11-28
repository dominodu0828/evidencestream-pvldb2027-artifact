"""Create a versioned audit supplement; never rewrite frozen runs or ZIPs."""
import csv
import hashlib
import io
import json
import math
import statistics
import tarfile
import zipfile
from collections import defaultdict
from datetime import datetime,timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
RAW=ROOT/'raw_archives'
PAPER=ROOT/'paper_draft_v1_20261119'
AUDIT=RAW/'independent_audit_20261124_02'
PACKAGE=ROOT/'review_packages/EvidenceStream_v051_audit_supplement_20261124'

def sha(b): return hashlib.sha256(b).hexdigest()
def write(path,text):
    assert not path.exists(),path
    path.write_text(text,encoding='utf-8')
def js(path,obj): write(path,json.dumps(obj,indent=2,ensure_ascii=False)+'\n')
def prepend(path,note):
    old=path.read_text(encoding='utf-8')
    assert note not in old
    path.write_text(note+'\n\n'+old,encoding='utf-8')

receipt=json.loads((AUDIT/'audit_receipt.json').read_bytes())
assert receipt['status']=='PASSED_WITH_REPORTING_CORRECTIONS'
assert not PACKAGE.exists()
archive=RAW/'evidencestream-optimized-matrix-raw-with-coverage-20261123T162854Z.tar.xz'
members={}
with tarfile.open(archive) as t:
    for m in t:
        if m.isfile() and (m.name.endswith('/metrics.json') or m.name.endswith('/timing_samples.jsonl')):
            members[m.name]=t.extractfile(m).read()
corrections=[];groups=defaultdict(list)
for name,raw in sorted(members.items()):
    if not name.endswith('/metrics.json'): continue
    m=json.loads(raw);directory=name.rsplit('/',1)[0]
    samples=[json.loads(line) for line in members[directory+'/timing_samples.jsonl'].splitlines()]
    matrix=directory.split('/')[1]
    for kind in ('update','read'):
        values=sorted(s['elapsed_ns'] for s in samples if s['kind']==kind)
        for p in (50,95,99):
            metric=f'{kind}_p{p}_ms'; corrected=values[math.ceil(p*len(values)/100)-1]/1e6
            row=dict(matrix=matrix,scenario=m['workload'],method=m['method'],warmup=m['warmup'],repeat=m['repeat'],metric=metric,samples=len(values),recorded_ms=m[metric],protocol_corrected_ms=corrected,delta_ms=corrected-m[metric],source_member=directory+'/timing_samples.jsonl',source_sha256=sha(members[directory+'/timing_samples.jsonl']))
            corrections.append(row)
            if matrix!='smoke' and not m['warmup']:
                groups[(matrix,m['workload'],m['method'],metric)].append(row)
assert len(corrections)==1896 and sum(r['delta_ms']!=0 for r in corrections)==680
csvpath=RAW/'07_PERCENTILE_CORRECTIONS_20261124.csv'
with csvpath.open('x',encoding='utf-8',newline='') as f:
    writer=csv.DictWriter(f,fieldnames=list(corrections[0]));writer.writeheader();writer.writerows(corrections)
summary=[]
for key,rows in sorted(groups.items()):
    assert len(rows)==5
    summary.append(dict(zip(['matrix','scenario','method','metric'],key),repetitions=5,recorded_median_ms=statistics.median(r['recorded_ms'] for r in rows),corrected_median_ms=statistics.median(r['protocol_corrected_ms'] for r in rows)))
assert len(summary)==312
with (RAW/'08_PERCENTILE_GROUP_SUMMARY_20261124.csv').open('x',encoding='utf-8',newline='') as f:
    writer=csv.DictWriter(f,fieldnames=list(summary[0]));writer.writeheader();writer.writerows(summary)

oldpath=PAPER/'01_Manuscript_EN_v0.5_20261124.md';oldraw=oldpath.read_bytes();old=oldraw.decode('utf-8')
assert sha(oldraw)=='c652d2a3a45ec2da09c44ef4bff356b8446c466e1c2a8403c65079441ff54719'
new=old.replace('Working manuscript v0.5 —','Working manuscript v0.5.1 —',1)
needle='The full SQLite databases, per-event timing samples, and service logs remain in a separately retained cloud archive; these raw files have not been independently downloaded and audited on the local review machine.'
replacement='The corrected full archive has now been downloaded to the local review machine and verified against its 7,610,584-byte length and SHA-256. A subsequent offline audit checked all 368 SQLite databases, 116,808 B2 delivery records across initial and recovery generations, and 372,416 timing samples. Independent prefix reconstruction from the frozen inputs agreed with all 33,060 coverage outputs and 171,808 scheduled outputs, the latter including 2,560 smoke outputs excluded from formal results. These checks establish consistency of the saved evidence; they do not constitute a fresh performance run or a host-power-loss test.'
assert new.count(needle)==1;new=new.replace(needle,replacement)
heading='### 4.4 Same-VM four-method costs'
paragraph='An offline audit after raw-artifact retrieval identified a percentile-reporting defect: the frozen timing implementation used a floor rank, although the protocol specified the nearest-rank ceiling. Recalculation from the original samples changes 680 of 1,896 update/read p50, p95, and p99 values across formal and smoke jobs. In one 40-read B2 repetition, read p99 changes from 11.490061 ms to 79.858776 ms. The original records remain preserved, and a separate correction table reports the protocol-compliant values. The function has been fixed for future runs. This correction does not change measured stream totals, their repetition medians or ranges, or Tables 2–4. We make no stable tail-latency claim from these small samples.\n\n'
assert new.count(heading)==1;new=new.replace(heading,paragraph+heading)
new+='\n\n**Local raw-audit supplement (24 November 2026).** See `raw_archives/06_INDEPENDENT_AUDIT_CORRECTIONS_20261124.md`, `independent_audit_20261124_02/audit_receipt.json`, and the versioned percentile correction CSVs. The frozen v0.5 ZIP remains intact. Its unpacked working copy has a subsequently modified `EXTERNAL_ARTIFACTS.json`; use the original ZIP together with the v0.5.1 audit supplement instead of treating that modified directory as hash-identical to the ZIP. The archived benchmark source remains the source binding for the historical experiments; the repaired percentile function belongs to subsequent code.\n'
newpath=PAPER/'01_Manuscript_EN_v0.5.1_20261124.md';write(newpath,new)
assert [s for s in old.splitlines() if s.startswith('|')]==[s for s in new.splitlines() if s.startswith('|')]
fix={'created_utc':datetime.now(timezone.utc).isoformat(),'gate':'HOLD_FOR_B2_OR_EVIDENCE','new_performance_runs':0,'frozen_child_sha256':sha((ROOT/'runs/codex_cloud_handoff_20261123_144725_169483/optimized_functional_restored/source/experiments/bench_child_v2.py').read_bytes()),'corrected_child_sha256':sha((ROOT/'experiments/bench_child_v2.py').read_bytes()),'protocol_sha256':sha((ROOT/'experiments/BENCH_PROTOCOL_V2.md').read_bytes()),'targeted_test_command':'python tests/test_percentile_protocol.py','targeted_tests_observed_passed':3,'negative_controls_receipt':'raw_archives/independent_audit_20261124_negative_controls_v2/negative_controls.json','quantiles':len(corrections),'changed_quantiles':680,'correction_csv_sha256':sha(csvpath.read_bytes()),'corrected_group_summary_rows':len(summary),'old_manuscript_sha256':sha(oldraw),'new_manuscript_sha256':sha(newpath.read_bytes()),'all_manuscript_table_rows_unchanged':True}
js(RAW/'09_PERCENTILE_FIX_AND_MANUSCRIPT_RECEIPT_20261124.json',fix)
note='''## 2026-11-24 原始归档全量独立审计与百分位更正（最新）

本机全量核验完成：368 SQLite、233,616 持久事件、116,808 B2 两代三重 ack、372,416 timing 样本；从冻结输入独立重建 8,265 个前缀，与 33,060 coverage、169,248 正式及 2,560 smoke 完整输出一致。逐事件顺序、B2 屏障汇总、5 CSV、恢复、stream 闭合和主表汇总通过。

**发现真实协议缺陷，不能称“零异常”：** frozen percentile 函数向下取整，协议要求 ceil nearest-rank。680/1,896 个分位数需更正；一条 40-read B2 p99 从 11.490061 变为 79.858776 ms。已保存逐项/组级修正 CSV，修复后续代码并通过 3 个针对性测试；3 个 DB 故意损坏负控制均拒绝。stream 总耗时及正文主表不变。旧 run/源码快照/metrics 保留，未来 run 需绑定新 child 哈希。

最新报告：`raw_archives/06_INDEPENDENT_AUDIT_CORRECTIONS_20261124.md`；机器回执：`raw_archives/independent_audit_20261124_02/audit_receipt.json`。正文另版 `paper_draft_v1_20261119/01_Manuscript_EN_v0.5.1_20261124.md`，原 v0.5 保留。原 ZIP 校验通过，但展开目录 EXTERNAL_ARTIFACTS.json 已被改写，不再整体匹配冻结 manifest；使用原 ZIP 加 `review_packages/EvidenceStream_v051_audit_supplement_20261124.zip`。

**HOLD_FOR_B2_OR_EVIDENCE 不变。** 本轮是离线审计/汇总修正，没有新性能实验，未验证 I3 引擎仍 pending 时序或宿主掉电。成本对齐、规模、构建依赖及投稿材料仍未完成。下方“原件尚未本地审计”等为历史阶段记录。
'''
prepend(ROOT/'STATUS.md',note)
short='**2026-11-24 最新更正：** 原件现已在本机完成全量独立审计；发现 frozen percentile 的 floor/ceil 协议偏差，已另存修正值和 v0.5.1 正文，stream 主表不变。请先读 `raw_archives/06_INDEPENDENT_AUDIT_CORRECTIONS_20261124.md` 和 STATUS 顶部。原 ZIP 有效，修改过的展开目录不是原 ZIP 的逐字节副本。Gate 仍 HOLD；下方未回收/未审计等表述按历史时点理解。'
for path in [ROOT/'00_新窗口开始这里.md',ROOT/'GO_NO_GO.md',ROOT/'B2_CLOUD_FINAL_REPORT.md',ROOT/'EVIDENCE_HANDLING_PLAN.md',RAW/'README.md',ROOT/'runs/codex_cloud_handoff_20261123_144725_169483/EVIDENCE_INDEX.md']:
    prepend(path,short)
prepend(PAPER/'00_README_KIMI.md','**最新审阅入口（2026-11-24 原件复核后）：** 请读 `01_Manuscript_EN_v0.5.1_20261124.md`，并附 `../review_packages/EvidenceStream_v051_audit_supplement_20261124.zip`。原 v0.5 ZIP 保留；新补充包含全量原件审计、680 项分位数修正和剩余门禁说明。主表数字不变。不要再用“零异常”概括本轮，也不要将已改写的旧展开目录当作冻结包。下方为历史交付记录。')
tasks=RAW/'05_INDEPENDENT_AUDIT_TASKS_20261124.md'
tasks.write_text(tasks.read_text(encoding='utf-8').replace('- [ ]','- [x]')+'\n实际发现及修复：nearest-rank 实现错误；680 项分位数另表修正，主表不变。完整结论见 06 报告；修复、测试、正文及封包回执另存。\n',encoding='utf-8')

PACKAGE.mkdir()
readfirst='''# EvidenceStream v0.5.1 原始证据审计补充包

先读 `01_READ_ALL_FOR_KIMI.md`（新正文 + 全量审计报告），再查看逐项更正 CSV 和 JSON 回执。本包是 2026-11-24 原 v0.5 ZIP 的补充，不覆盖旧包。

审阅重点：百分位实现违背 ceil 协议的缺陷已披露；680 项分位数已从原样本补算，stream 主表不变。数据库/完整输出全量一致不代表新性能重现，也不证明掉电耐久或内核算法优势。Gate 仍 HOLD。

原 v0.5 ZIP SHA-256：b4bed1f9d112e885b69402526900c3ca472b5421caec35dd043d069169c6c391。该 ZIP 未改；其本地展开副本的 EXTERNAL_ARTIFACTS.json 已改写，不再整体匹配原 manifest。

本包不包含 7,610,584-byte 原始 tar.xz；其哈希和本地路径见 EXTERNAL_ARTIFACTS_v2.json。`verify_supplement.py` 只检查补充包文件哈希，不重跑引擎。完整审计脚本需原项目布局、冻结输入/源码及 raw archive；不能仅凭本补充包独立运行全部实验。
'''
write(PACKAGE/'00_READ_FIRST.md',readfirst)
report=(RAW/'06_INDEPENDENT_AUDIT_CORRECTIONS_20261124.md').read_text(encoding='utf-8')
write(PACKAGE/'01_READ_ALL_FOR_KIMI.md',readfirst+'\n\n'+new+'\n\n'+report)
external={'version':2,'local_copy_status':'RECEIVED_FULL_POPULATION_AUDITED_WITH_PERCENTILE_PROTOCOL_CORRECTION','local_copy_path':str(archive),'bytes':archive.stat().st_size,'sha256':sha(archive.read_bytes()),'sqlite_databases_audited':368,'ack_rows_audited':116808,'timing_samples_audited':372416,'oracle_comparison':'independent prefix reconstruction and all full outputs','experiment_reproduction':'NOT_RUN','gate':'HOLD_FOR_B2_OR_EVIDENCE','original_zip_unchanged':True,'old_unpacked_directory_status':'MODIFIED_SINCE_FREEZE','protocol_defect':'floor instead of ceil percentile rank; 680 values corrected separately'}
js(PACKAGE/'EXTERNAL_ARTIFACTS_v2.json',external)
paths=[newpath,RAW/'05_INDEPENDENT_AUDIT_TASKS_20261124.md',RAW/'06_INDEPENDENT_AUDIT_CORRECTIONS_20261124.md',csvpath,RAW/'08_PERCENTILE_GROUP_SUMMARY_20261124.csv',RAW/'09_PERCENTILE_FIX_AND_MANUSCRIPT_RECEIPT_20261124.json',AUDIT/'audit_receipt.json',AUDIT/'member_inventory.json',RAW/'independent_audit_20261124_negative_controls_v2/negative_controls.json',ROOT/'scripts/audit_raw_archive_independent.py',ROOT/'scripts/test_raw_archive_audit_negative_controls.py',ROOT/'scripts/finalize_raw_audit_20261124.py',ROOT/'tests/test_percentile_protocol.py',ROOT/'experiments/bench_child_v2.py',ROOT/'experiments/BENCH_PROTOCOL_V2.md',ROOT/'runs/codex_cloud_handoff_20261123_144725_169483/optimized_functional_restored/source/experiments/bench_child_v2.py']
for path in paths:
    dest=PACKAGE/path.relative_to(ROOT);dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(path.read_bytes())
verifier='''import hashlib,json
from pathlib import Path
root=Path(__file__).resolve().parent
manifest=json.loads((root/'SUPPLEMENT_MANIFEST.json').read_bytes())
for name,entry in manifest['files'].items():
    path=(root/name).resolve()
    assert path.is_relative_to(root),name
    data=path.read_bytes()
    assert len(data)==entry['bytes'] and hashlib.sha256(data).hexdigest()==entry['sha256'],name
print(json.dumps({'status':'PASSED','hashed_files':len(manifest['files']),'scope':'supplement integrity only; no experiment rerun'}))
'''
write(PACKAGE/'verify_supplement.py',verifier)
files={p.relative_to(PACKAGE).as_posix():{'bytes':p.stat().st_size,'sha256':sha(p.read_bytes())} for p in sorted(PACKAGE.rglob('*')) if p.is_file()}
js(PACKAGE/'SUPPLEMENT_MANIFEST.json',{'created_utc':datetime.now(timezone.utc).isoformat(),'gate':'HOLD_FOR_B2_OR_EVIDENCE','files':files})
zip_path=Path(str(PACKAGE)+'.zip')
with zipfile.ZipFile(zip_path,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as z:
    for path in sorted(PACKAGE.rglob('*')):
        if path.is_file(): z.write(path,path.relative_to(PACKAGE).as_posix())
with zipfile.ZipFile(zip_path) as z:
    assert z.testzip() is None
    for n in z.namelist(): assert z.read(n)==(PACKAGE/n).read_bytes()
assert oldpath.read_bytes()==oldraw
delivery={'status':'PASSED','zip':str(zip_path),'bytes':zip_path.stat().st_size,'sha256':sha(zip_path.read_bytes()),'files':len(files)+1,'old_manuscript_unchanged':True,'main_tables_unchanged':True,'gate':'HOLD_FOR_B2_OR_EVIDENCE'}
js(Path(str(PACKAGE)+'.receipt.json'),delivery)
print(json.dumps(delivery,ensure_ascii=False,indent=2))
