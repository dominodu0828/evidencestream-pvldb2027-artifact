# r7c 本地原件与独立审计

基础包与增量包完整性、所选文件集合及独立审计全部通过。研究 Gate 仍为 HOLD。

| 阶段 | 作业 | 有效分组 | SQLite 原始行 | 独立完整输出 |
|---|---:|---:|---:|---:|
| cost | 336 | 56 | 215040 | 31920 |
| scale_pilot | 44 | 44 | 2770944 | 1452 |
| scale_formal | 264 | 44 | 16625664 | 8712 |

正式成本与规模共 600 作业（100 暖机、500 有效重复）；另有 44 pilot，pilot 每组 n=1。没有与 r6 拼接重复。

缓存审计：2035 次操作，836 个作业采样区间，重叠违规为 0。采样区间验证不代表完整进程边界或精确内存峰值。

增量包：`D:\PVLDB_2027\EvidenceStream\raw_archives\tencent_20261125T211303Z`；基础包：`D:\PVLDB_2027\EvidenceStream\raw_archives\tencent_20261125T152309Z`；本轮解压原件：`D:\PVLDB_2027\EvidenceStream\raw_archives\received_r7c\session_20261125T172538Z`。

正式统计见 `r7c_audit_cost_20261126/medians.csv` 与 `r7c_audit_scale_20261126/medians.csv`；所有暖机与原始逐次值保留在各自 `all_jobs.csv`。

此次验收不证明算法普遍优势、真实自然修订历史或物理掉电可靠性，也不停止服务器计费。
