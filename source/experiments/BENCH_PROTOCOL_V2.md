# BENCH_PROTOCOL_V2：精确输入门禁与完整在线成本

日期：2026-11-19。V1、旧输入和旧 run 保留作历史诊断；V2 不复用旧 E2E，也不通过减去 recovery 构造新指标。

## 1. 运行前置条件

1. 先运行 `tests/verify_gate_ab.py` 完成当前源码的通用回归，再运行 `tests/verify_frozen_workloads.py` 验证计时要用的每一份冻结文件。
2. 每份输入绑定原始文件 SHA-256、有序事件序列 SHA-256、universe+queries SHA-256、语义 SHA-256 和实现 SHA-256。
3. B0/B1/C 在每个 arrival 上比较完整五元组输出；保存 B0 独立 SQL oracle 和各方法完整 JSONL 输出。coverage 中的 B0 自比较不是独立证据。
4. `coverage_manifest.json` 必须为 PASSED。计时器逐项复查输入、语义和实现哈希；缺方法、缺输入或哈希变化立即失败。
5. B2 未接入前仍为 PENDING。三方 V2 结果不得写成四方结论或成熟引擎倍速。

## 2. 存储与输出制度

主表保持 D1：每个新逻辑事件使用 SQLite WAL + synchronous=FULL 提交原始日志；B0 读取时全量重构，B1/C 的派生状态可重放恢复。不得将这一保证简称为派生结果独立持久化。

每次调度读取必须包含所有 query_id 和五列结果，按 query_id 规范排序，并编码为同一种紧凑 JSON 字节串。排序与编码计入 read；证据文件写盘和 oracle 对照不计入 stream。缺失、错误和超时不得填零或沿用旧快照。

## 3. 不重叠的时间边界

- `setup_ms`：创建引擎、日志、静态配置、索引及打开时的历史重建；正式重复必须使用不存在的新数据库。
- `stream_e2e_ms`：第一条输入的 update 开始前，到最后一次所需完整输出编码结束后的独立墙钟。
- `update_total_ms`、`read_total_ms`：stream 的子项，不与 stream 相加；`stream_unallocated_ms` 报告闭合差额。
- `shutdown_ms`：在线实例第一次干净关闭。
- `recovery_ms`：新实例打开、重建并完成首个完整输出编码；恢复输出必须等于关闭前输出及冻结 oracle。
- `recovery_shutdown_ms`：恢复实例关闭，单独记录。
- `lifecycle_total_ms`：setup、stream、证据处理、shutdown、recovery 和恢复关闭的子进程内总范围，单独命名，不冒充在线 E2E。

V1 六份输入各 640 次抵达。r1 应恰好读取 640 次，r16 应恰好读取 40 次；只有最后事件尚未读取时才补结尾读取。`last_read_arrival` 和实际读取次数必须落盘。

## 4. 原始证据与失败规则

每 `(scenario,method,warmup,repeat)` 独立目录保存：argv、cwd、stdout、stderr、退出码、开始/结束时间、metrics、逐事件 timing samples、每次调度输出的完整内容与 SHA-256、数据库及 WAL/SHM。运行器不得无声删除这些材料。

以下情况必须非零退出且 run 不得标为 PASSED：输入/语义/实现哈希不匹配；coverage 缺失；事件未按预期新接受；调度输出或最终输出不匹配；恢复不一致；读取次数错误；子进程异常或超时。失败证据同样保留。

## 5. 矩阵、统计与资源账目

正式首轮仍用 V1 的六份冻结文件，不同时改生成器。每负载每方法 1 次暖机 + 5 次有效重复；暖机保留但不进主汇总；方法按 repeat 轮转。开发 smoke test 可减少场景/方法/重复，但必须标为 smoke，不能导出正式结论。

分位数使用 nearest-rank：排序后第 `ceil(p*n)` 个值，重复级汇总使用中位数并同时保留每次原始值。5 次重复只用于开发比较，不用于稳定尾延迟主张。

RSS 以 10ms 采样为阶段峰值下界，另记录 Windows OS PeakWorkingSetSize（若可用）。setup/stream/evidence/shutdown/recovery 分开；证据处理峰值不得命名为在线状态 RAM。数据库主文件、WAL、SHM 分别保留明细和合计。OS 页面缓存未清理时，只声明受控顺序和独立进程，不声称冷缓存。

## 6. 结果解释与后续扩展

首轮只支持这些小输入、当前 Python/SQLite 实现和 D1 边界的成本描述。初始化与后续修订的拆分必须依据事件 provenance；乱序场景不得按位置强行命名初始化阶段。

B2 接入时必须另验版本解析、逻辑事件原子性、derived-visible 屏障、重试与恢复。完整输出物化、客户端重建、IPC、版本解析和序列化均计入 B2。迁移到 Linux 后四方法同机重验，Windows 历史只作开发证据。

## 7. 原生 Linux 四方扩展

旧六份和 fix1 七份各自使用独立运行目录与各自原始 workload manifest，默认每方法每场景 1 次暖机、5 次计入重复。每轮轮转顺序，串行运行子进程。四方模式取得同一 VM 的执行锁。每次子进程的命令、退出码、日志与已写出的原始证据均保留。

四方计时要求通过 Linux 通用回归和与当前执行环境相同的四方 exact-input coverage。覆盖和计时共同绑定 B2 adapter、SQL、Feldera 发布版本、实际二进制 SHA-256、`optimized` Cargo profile、完整 runtime/program 配置、CPU/内存 cgroup、CPU affinity 与屏障配置。构建器的默认 `optimized` profile 继承 Cargo release。工作副本新增 `--runtime-binding` 保存这个绑定。可使用 `--preflight-only` 检查门禁，预检不产生计时。

服务器与编译产物预置。每次重复的 setup 包括专用 dataflow 的启动、静态配置、SQLite 初始化。单 host、1 个 dataflow worker，独立登记 manager HTTP workers、实际进程线程数及公共 CPU 配额。D1 为 SQLite WAL + FULL。Feldera fault tolerance 为 none，恢复使用同一编译产物在新 deployment 重放原始日志。完整输出包含所有 query ID 和五元组，调度频率沿用 V2。编译与控制面启动成本分别在构建证据中。

B2 的单事件路径包含 SQLite 准入事务与确认状态提交、Feldera ingress、前后部署检查和等待完成令牌。固定版 completion_status 的公开查询只接受 token，并立即返回当前状态。工程基线固定 `FELDERA_COMPLETION_POLL_SECONDS=0.01`，运行绑定保存该值。逐事件和汇总记录查询次数、sleep 次数、实际 sleep 时间和完整 barrier 等待时间，包含在 adapter 的 update 耗时内。该结果适用于此完整 HTTP 客户端配置。轮询等待、HTTP 和 FULL 提交不能归因于 Feldera 内核计算。更改轮询、workers、profile、SQL 或二进制后重新绑定并重新覆盖。

RSS 采样使用同一组 setup、stream、证据、shutdown、recovery、恢复证据与恢复 shutdown 阶段。分列子进程、Feldera pipeline、manager、嵌入式 PostgreSQL 的采样峰值与线程数，保存控制面启动后的空闲基线。采样间隔目标 10 ms。PostgreSQL 进程 RSS 之和可能重复计算共享页。各组件各自的峰值发生时间可能不同，不能直接相加为同一时刻占用。SQLite DB/WAL/SHM 与 B2 派生目录分列，派生目录记录实际分配与表观字节。资源比较不推断每核效率。

The launcher verifies the current semantics bytes and the hash-linked Linux regression manifest results before creating a timing run. Each timing child independently verifies its covered output and oracle bytes before timing. Report stream RSS from samples tagged as stream.
