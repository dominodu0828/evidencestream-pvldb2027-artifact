"""Assemble a scoped, immutable review snapshot; never publish or modify raw runs."""
import datetime
import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
stamp=datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
OUT=ROOT/'review_packages'/('EvidenceStream_v05_'+stamp)
OUT.mkdir(parents=True,exist_ok=False)
H=Path('runs/codex_cloud_handoff_20261123_144725_169483')
P=Path('paper_draft_v1_20261119')
selected={}


def add(relative):
    source=ROOT/relative
    if source.is_dir():
        for item in source.rglob('*'):
            if item.is_file() and '__pycache__' not in item.parts:
                add(item.relative_to(ROOT))
    else:
        assert source.is_file(),source
        name=Path(relative).as_posix()
        selected[name]=source


for name in ('SEMANTICS_V1.md','B2_ADAPTER_CONTRACT.md','B2_CLOUD_FINAL_REPORT.md',
             'EVIDENCE_HANDLING_PLAN.md','STATUS.md','GO_NO_GO.md'):
    add(Path(name))
for name in ('01_Manuscript_EN_v0.5_20261124.md','06_HISTORICAL_RESULTS_v0.5_20261124.md',
             '07_v05_修订说明与证据映射_20261124.md','v05_table_source_data.csv',
             'v05_cost_component_source_data.csv','v05_revision_audit.json'):
    add(P/name)
for name in ('engines.py','truth_v1.sql','feldera_adapter.py','feldera_program.sql'):
    add(Path('src')/name)
for name in ('BENCH_PROTOCOL_V2.md','b2_runtime.py','bench_child_v2.py','run_matrix_v2.py','workloads.py','gen_bench_workloads_v2.py'):
    add(Path('experiments')/name)
for name in ('verify_gate_ab.py','crash_child.py','verify_b2_fixtures.py','verify_frozen_workloads.py'):
    add(Path('tests')/name)
for name in ('bench_workloads_v1','bench_workloads_v2_fix1_20261121_233227_178949','b2_fixtures_v1'):
    add(Path('experiments')/name)
for name in ('final_matrix_received','optimized_functional_received'):
    add(H/name)
for name in ('EVIDENCE_INDEX.md','NATIVE_B2_LOCAL_REVIEW.md','final_matrix_local_review.json',
             'optimized_coverage_local_review.json','final_integration_review.json','final_package_manifest_review.json',
             'cloud_archive_audit_receipt.json','source_integration_receipt.json','native_fixture_local_review.json',
             'optimized_final_manager_stop_receipt.json','optimized_final_ports_receipt.json',
             'evidencestream-final-matrix-review.tar.xz'):
    add(H/name)
for name in ('linux-regression-run_manifest.json','linux-regression-receipt.json','linux-data-path.patch'):
    add(H/'matrix_source_received/evidence'/name)
for name in ('runs/qa_bit_verify_20261121/table4_transcription.json',
             'runs/data_verify_20261121_073451_633441/verify_report.json',
             'data/hls_l30_slices_20261118_033833_832361/data_manifest_v2.json',
             'data/hls_l30_slices_20261118_033833_832361/pixels.csv'):
    add(Path(name))
for name,source in selected.items():
    target=OUT/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target)
shutil.copyfile(ROOT/'scripts/verify_v05_review_package.py',OUT/'verify_review_package.py')
cloud=json.loads((ROOT/H/'cloud_archive_audit_receipt.json').read_bytes())
external=dict(corrected_raw_archive=cloud['corrected'],cloud_thread_id='6b0451c0-efac-83ec-be67-47117900309d',
              local_copy_status='NOT_RECEIVED',sqlite_rows_locally_audited=False,
              note='The full archive is not included in this review ZIP. Build environment, dependency caches and all earlier stages are not claimed to be bundled.')
(OUT/'EXTERNAL_ARTIFACTS.json').write_text(json.dumps(external,indent=2),encoding='utf-8')
readme='''# EvidenceStream v0.5 审阅包

先读 `01_READ_ALL_FOR_KIMI.md`：当前英文正文加证据范围与审阅任务。正文单文件位于 `paper_draft_v1_20261119/01_Manuscript_EN_v0.5_20261124.md`。

本包用于材料审阅和证据复核。当前Gate仍为HOLD，不是投稿终稿或已完成的可一键重跑环境。

## 本机可独立检查

在本包根目录使用Python 3.11或更新版运行：

```text
python verify_review_package.py
```

脚本只读检查文件hash、原始输入/源码/runtime绑定、四方coverage完整输出、312次正式运行的调度/恢复结果、CSV/metrics一致性和论文表格数据，不运行Feldera、不访问网络、不写原始run。

预期：33,060 coverage检查、52 coverage恢复、312正式job、169,248调度输出、312正式恢复、260有效重复和156个主表统计量通过。`raw_archive=NOT_INCLUDED`、`experiment_reproduction=NOT_RUN`、`gate=HOLD_FOR_B2_OR_EVIDENCE`仍应保留。

## 完整原件

SQLite与逐事件timing等原件仍在云端校正版包中，准确路径/大小/hash见 `EXTERNAL_ARTIFACTS.json`。下载后可额外检查：

```text
python verify_review_package.py --raw-archive "完整校正版tar.xz的实际路径"
```

这仅增加整包hash和3,003成员读取检查，不等于数据库行语义审计或重新实验。完整构建环境、全部旧阶段材料以及原始TIFF不在本ZIP中。

## 路径和旧记录

包内保留项目相对路径，`runs/codex_cloud_handoff_20261123_144725_169483/`为证据中心。`final_matrix_received/`是最终矩阵；`optimized_functional_received/`是最终配置的功能证据。后者原审计的`matrix: NOT_RUN`表示它形成时还没有开始计时，不是最终状态。老Windows结果只在明确标注的历史附录中。SQL文件头的NOT_COMPILED是冻结注释，执行状态由已绑定SQLhash/二进制和运行证据确定。

所有选入文件记录在`PACKAGE_MANIFEST.json`。脚本和manifest本身也需要可信来源；包外ZIP哈希用来核对传输完整性，哈希不构成第三方真实性认证。不要把审阅模型的意见视作独立重现实验。
'''
(OUT/'00_READ_FIRST.md').write_text(readme,encoding='utf-8')
paper=(ROOT/P/'01_Manuscript_EN_v0.5_20261124.md').read_text(encoding='utf-8')
plan=(ROOT/'EVIDENCE_HANDLING_PLAN.md').read_text(encoding='utf-8')
(OUT/'01_READ_ALL_FOR_KIMI.md').write_text('# EvidenceStream v0.5：正文与证据审阅入口\n\n'
    '以下先是完整英文正文，再是中文证据范围及审阅问题。原CSV、冻结输入和验证代码在同一审阅包内。\n\n'
    +paper+'\n\n---\n\n'+plan,encoding='utf-8')
files={}
for path in sorted(OUT.rglob('*')):
    if path.is_file():
        raw=path.read_bytes();files[path.relative_to(OUT).as_posix()]=dict(bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest())
package_manifest=dict(version=1,created_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                      scope='v0.5 manuscript and locally received review evidence; not the complete raw archive',
                      source_project=str(ROOT),external_raw_archive='NOT_INCLUDED',files=files)
(OUT/'PACKAGE_MANIFEST.json').write_text(json.dumps(package_manifest,indent=2,ensure_ascii=False),encoding='utf-8')
result=subprocess.run([sys.executable,'-B',str(OUT/'verify_review_package.py')],capture_output=True,text=True)
receipt_path=OUT.with_suffix('.verification.json')
if result.returncode:
    receipt_path.write_text(json.dumps(dict(status='FAILED',returncode=result.returncode,stdout=result.stdout,stderr=result.stderr),indent=2),encoding='utf-8')
    raise RuntimeError(result.stderr)
verified=json.loads(result.stdout);receipt_path.write_text(json.dumps(verified,indent=2),encoding='utf-8')
archive=OUT.with_suffix('.zip')
with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as z:
    for path in sorted(OUT.rglob('*')):
        if path.is_file():z.write(path,path.relative_to(OUT).as_posix())
with zipfile.ZipFile(archive) as z:
    assert z.testzip() is None
    assert set(z.namelist())==set(files)|{'PACKAGE_MANIFEST.json'}
    for name,entry in files.items():
        raw=z.read(name)
        assert len(raw)==entry['bytes'] and hashlib.sha256(raw).hexdigest()==entry['sha256']
receipt=dict(status='PACKAGE_AND_ZIP_VERIFIED',directory=str(OUT),zip=str(archive),zip_bytes=archive.stat().st_size,
             zip_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),files=len(files)+1,
             verification=str(receipt_path),raw_archive='NOT_INCLUDED',experiments_rerun=False)
OUT.with_suffix('.receipt.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8')
print(json.dumps(receipt,indent=2))
