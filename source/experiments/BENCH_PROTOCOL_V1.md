# BENCH_PROTOCOL_V1（冻结于计时之前）

日期：2026-11-18。本协议在 `runs/bench_matrix_*` 任何计时开始前冻结。修改协议必须产生 V2 并另建 run。

## 1. 存储制度

主表只测 **D1**：所有方法每个逻辑事件具有相同的耐久原始日志边界（SQLite WAL + synchronous=FULL，每事件提交），派生状态可从日志重建。

- B0：派生无（read 时全量 SQL 重算）。
- B1：TEMP 表派生状态（RAM/TEMP 账目）。
- C：Python 内存派生状态。
- B2：本协议先写明 B2 = PENDING（本机无 Docker/WSL，无法运行 Feldera；见 `runs/a0_takeover_20261118_033349_635247/takeover_manifest.json`）。B2 行全部字段为 null，理由列 `b2_unavailable_no_docker_wsl`，不得填 0。

D0（引擎内存制度）本轮不做，原因：无 B2 可比内存配置，单独报 B0/B1/C 的 D0 无决策价值。

## 2. 工作负载（最小矩阵，6 项）

基础：真实切片内窗 16×16 = 256 格（`data/hls_l30_slices_20261118_033833_832361`，patch 语义见清单）。事件 = 真实冻结初始分布（每像素 claim；present 像素 obs）+ 确定性合成修订（翻转/订正/撤回/移格/晚到，种子固定并先冻结事件文件再计时）。修订比例按 §9.2：每负载目标 500–700 次抵达。

| # | 名称 | 切片/质量 | 查询扇出 | 读取调度 |
|---|---|---|---|---|
| 1 | qa_excluded_f4 | patch0（QA 全排除） | 4 查询 + empty | 每事件全读 |
| 2 | mixed_f4 | patch3（混合） | 4 + empty | 每事件全读 |
| 3 | high_accept_f4 | patch2（高接受） | 4 + empty | 每事件全读 |
| 4 | high_accept_f32 | patch2 | 32 + empty | 每事件全读 |
| 5 | high_accept_f32_r16 | patch2（与 #4 同事件同成员） | 32 + empty | 每 16 事件读 + 结尾强制读 |
| 6 | nodata_edge_shuffle | patch4（NoData 边缘） | 4 + empty | 每事件全读；事件乱序（固定种子）+ 结尾全读 |

真实扇出 F 以 reverse_membership 统计（mean/p95/max）随结果报告，不以 query_count 冒充。成员构造：查询 q_i = 与起点错位 (j+i) mod F != 0 的格集合（与 workloads.real 一致的确定性构造），保证非空重叠与空查询边界。

事件文件先由 `experiments/gen_bench_workloads.py` 生成并冻结（JSON + SHA-256），计时脚本只读取冻结文件。

## 3. 计时与交错

- 同机、同盘（D:）、同输入文件、同 Python 线程配置（默认单线程）。
- 每负载每方法 **1 次暖机 + 5 次有效重复**；暖机记录保留但不进主汇总（`warmup` 列区分）。
- 方法顺序固定轮转交错：repeat r 的顺序 = [B0,B1,C] 向左旋转 (r mod 3)，暖机单独先做。
- 每次重复使用**独立子进程 + 全新数据库文件**（无前序方法缓存污染）。
- 稳定屏障：SQLite 提交返回即屏障（WAL+FULL 同步完成）；无异步引擎，无需 epoch 等待。B2 若未来接入，必须用其输入处理完成条件并在本协议 V2 中写明。

## 4. 度量字段（bench.csv）

每行 = (workload, method, repeat)；字段：

- `scenario`, `input_sha256`（冻结事件文件）, `config_sha256`（universe+queries 规范 JSON）
- `method`, `engine_version`（B0/B1/C=sqlite 3.50.4; B2=null）
- `durability_mode`（D1）, `warmup`（0/1）, `repeat`（0-4）, `method_order`
- `events`, `reads`, `output_bytes`（最终全输出的规范 JSON 字节数）
- `setup_ms`（建库+DDL+索引+成员装载）, `recovery_ms`（关库→重开→重放→首个正确全快照）
- `update_p50_ms/p95_ms/p99_ms`（每事件：校验+去重+提交+派生+屏障）
- `read_p50_ms/p95_ms/p99_ms`（全查询读取+排序+规范序列化）
- `update_total_ms`, `read_total_ms`, `e2e_ms`（独立墙钟：首输入前→末完整输出后）
- `peak_memory_bytes`（子进程 RSS 采样峰值，**采样下界**，10ms 间隔）
- `db_bytes_wal_included`（最后一次提交后的 db+wal 文件字节）, `db_bytes_closed`（干净关闭后）
- `correctness_run_id`（B3 正确性 run 编号）
- 未采集字段写 null 并在 `notes` 说明；禁止用 0 表示未测。

派生项包含关系：`update_total_ms` 包含每次事件的提交与派生；`e2e_ms` 由独立墙钟测得，不等于分项之和；分项闭合检查随结果保存（`closure_check.json`：|e2e - (setup+update_total+read_total) | 与未分配开销一并报告）。

## 5. 内存与持久化口径

- Python 方法：子进程全工作集（含解释器）；B2 若接入需另列常驻服务基线。
- 峰值为 10ms 采样下界；OS 高水位接口（GetProcessMemoryInfo PeakWorkingSetSize）若可用则并行记录并标注接口名。
- 磁盘：`db_bytes_wal_included` 与 `db_bytes_closed` 分列；TEMP 表占用计入内存账（B1 TEMP 表在 SQLite MEMORY temp_store 下占进程 RSS）。
- 输入原文件、依赖、实验输出分开，不进 bench 数值。

## 6. 恢复口径

recovery = 正常关闭后重开并重建派生状态到首个正确全快照的墙钟时间（正确性以与关闭前最终输出相等为准）。**进程异常退出恢复与断电恢复不在本表**：前者已由 B3 的 crash_recovery 检查单独覆盖，后者未测，报告中明确"未测"。

## 7. 结果使用限制

第一轮结论只适用于这些 ≤256 格、≤700 抵达的小负载；微秒级差异不得解释为算法优越（§10）；B2 缺席时四方性能结论不成立，只能报告三方分阶段成本。
