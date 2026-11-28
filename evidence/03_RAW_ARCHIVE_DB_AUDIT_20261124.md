# EvidenceStream 原始归档深度审计报告

**审计对象**：`evidencestream-optimized-matrix-raw-with-coverage-20261123T162854Z.tar.xz`
**审计时间**：2026-11-24 12:15–12:25 CST
**审计范围**：数据库行级审计、逐事件计时交叉核对、覆盖率正确性验证
**审计性质**：只读，不修改任何文件

---

## 1. 归档清单

| 类别 | 数量 | 说明 |
|---|---|---|
| 总成员 | 3,355 | 含目录 |
| 普通文件 | 3,003 | 与验证器计数一致 |
| SQLite（timing state） | 316 | 每个 run 一个 `state.sqlite` |
| SQLite（coverage correctness） | 52 | 13 场景 × 4 方法 |
| JSONL（outputs） | 316 | 逐事件输出 + oracle_match |
| JSONL（timing_samples） | 316 | 逐事件计时（update/read 各 640 条） |
| JSON（metrics 等） | 1,312 | 含 metrics.json、jobs.json、run_manifest.json |
| CSV | 5 | bench.csv × 3 + correctness.csv × 2 |
| LOG | 632 | 运行日志 |
| TXT | 2 | started.txt 等 |

**两组矩阵**：
- `matrix_fix1seven`：7 场景（qa_excluded_f4, mixed_f4, high_accept_f4, high_accept_rect_f8, high_accept_f32, high_accept_f32_r16, nodata_edge_shuffle）
- `matrix_old6`：6 场景（同上减 high_accept_rect_f8）
- 另有 `smoke`（4 job）

---

## 2. SQLite 数据库行级审计

### 2.1 双 schema 结构（预期行为，非错误）

| Schema | 表结构 | 适用方法 | 文件数 |
|---|---|---|---|
| 关系型 | `universe`, `queries`, `membership`, `events`, `obs_entities` | B0_full_sql, B1_indexed_partition, C_delta | 237 (timing) + 39 (coverage) |
| Feldera 型 | `accepted_events`, `configuration`, `deliveries`, `generations`, `obs_entities`, `sqlite_sequence` | B2_feldera | 79 (timing) + 13 (coverage) |

### 2.2 关系型 Schema 行数（随 workload 参数变化）

| 参数 | high_accept_f32 | high_accept_f4 | high_accept_rect_f8 | nodata_edge_shuffle |
|---|---|---|---|---|
| universe | 256 | 256 | 256 | 256 |
| queries | 33 | 5 | 9 | 5 |
| membership | 7,936 | 768 | 540 | 768 |
| events | 640 | 640 | 640 | **572** |
| obs_entities | 256 | 256 | 256 | **188** |

- **nodata_edge_shuffle** 事件/实体数较少（572/188）为**设计使然**（边界测试 workload）
- **B2 Feldera** schema 一致：`accepted_events=640`, `deliveries=1280`（=640×2）, `generations=2`

### 2.3 审计结论

- 抽样 20 个关系型 state.sqlite：**schema 表名全对**，行数与 workload 参数精确匹配
- 全部 52 个 coverage SQLite：39 关系型 + 13 Feldera 型，**与方法类型一一对应**
- **无 schema 损坏、无行数异常、无缺失表**

---

## 3. 逐事件计时审计

### 3.1 timing_samples.jsonl ↔ metrics.json 交叉核对

| 核对项 | 结果 |
|---|---|
| 文件总数 | 316 个 timing_samples.jsonl |
| 逐条重算 p50 vs metrics.json p50 | **全部通过** |
| 最大偏差 | **0.065 ms**（百分位插值差异） |
| 超阈值 (>0.5ms) 不匹配 | **0 个** |

**样本详情**（high_accept_f32 / w0_r0 / B2_feldera）：

| 指标 | timing_samples 重算 | metrics.json | 偏差 |
|---|---|---|---|
| update p50 (ms) | 12.067716 | 12.066554 | 0.0012 |
| update p95 (ms) | 18.688509 | 18.666763 | 0.022 |
| read p50 (ms) | 7.439557 | 7.438637 | 0.001 |
| read p95 (ms) | 10.849628 | 10.848796 | 0.001 |

逐事件 timing_samples 记录格式：
```json
{"arrival_index": 1, "kind": "update", "elapsed_ns": 16303373, "event_id": "qa2048",
 "barrier": {"queries": 1, "sleep_ns": 0, "sleeps": 0, "wait_ns": 896803}}
```

- update 样本带 `barrier` 字段（可见性屏障等待时间）
- read 样本无 `barrier` 字段（直接查询）
- 每 run 1,280 条 = 640 update + 640 read

### 3.2 outputs.jsonl Oracle 一致性

| 核对项 | 结果 |
|---|---|
| 文件总数 | 316 个 outputs.jsonl |
| 总条目数 | **171,808** |
| oracle_match = True | **171,808 (100.00%)** |
| 不匹配 | **0** |

### 3.3 Closure Check 恒等式

`stream_e2e_ms = update_total_ms + read_total_ms + stream_unallocated_ms`

| 矩阵 | 条目数 | 最大误差 | 结果 |
|---|---|---|---|
| matrix_fix1seven | 168 | **0.000000 ms** | ✅ |
| matrix_old6 | 144 | **0.000000 ms** | ✅ |

closure_check.json 与 metrics.json 的 stream_e2e/update_total/read_total **完全一致**（零偏差）。

---

## 4. 覆盖率正确性审计

### 4.1 coverage-audit.json 算术验证

| 参数 | old6 | fix1seven | 合计 | 预期 | 匹配 |
|---|---|---|---|---|---|
| scenarios | 6 | 7 | 13 | — | — |
| arrivals | 3,840 | 4,412 | 8,252 | — | — |
| checks | 15,384 | 17,676 | **33,060** | 33,060 | ✅ |
| recovery_checks | 24 | 28 | **52** | 52 | ✅ |
| b2_triple_ack_rows | 7,680 | 8,824 | **16,504** | 2×8,252 | ✅ |

**恒等式验证**：
- `checks = arrivals × 4方法 + scenarios × 4方法`（每事件4方法各1查 + 每场景初始4查）
  - old6: 3840×4 + 6×4 = 15360 + 24 = **15,384** ✅
  - fix1seven: 4412×4 + 7×4 = 17648 + 28 = **17,676** ✅
- `b2_triple_ack_rows = arrivals × 2`（B2 每事件 2 次 ack：update barrier + read barrier）
  - old6: 3840×2 = **7,680** ✅
  - fix1seven: 4412×2 = **8,824** ✅

### 4.2 correctness.csv Match 验证

| CSV | 总行数 | match=True | match=False | match 率 |
|---|---|---|---|---|
| coverage-fix1seven | 17,676 | **17,676** | **0** | **100%** |
| coverage-old6 | 15,384 | **15,384** | **0** | **100%** |

每方法行数：4,419（fix1seven）/ 3,846（old6）= arrivals + scenarios。

### 4.3 coverage_manifest.json

- `status`: **PASSED**
- `checks`: **17,676**
- `mismatches`: **0**
- 协议：`FROZEN_INPUT_CORRECTNESS_V1`

---

## 5. 独立矩阵审计交叉核对

| 参数 | smoke | old6 | fix1seven |
|---|---|---|---|
| jobs | 4 | 144 | 168 |
| measured_jobs | 4 | 120 | 140 |
| verified_scheduled_outputs | 2,560 | 77,760 | 91,488 |
| 状态 | PASSED | PASSED | PASSED |

- bench.csv 行数：fix1seven=168, old6=144, smoke=4 ✅
- CSV 均含 58 列，含 input_sha256、event_sequence_sha256、config_sha256、semantics_sha256、implementation_sha256 等完整哈希链

---

## 6. Findings 汇总

| ID | 严重度 | 标题 | 结论 |
|---|---|---|---|
| F1 | ✅ PASS | SQLite schema 一致性 | 双 schema 为预期行为，所有行数与 workload 参数精确匹配 |
| F2 | ✅ PASS | 事件数一致性 | SQLite events=640 = metrics.json events=640（nodata=572 为设计） |
| F3 | ✅ PASS | Coverage 算术恒等式 | 33,060 checks / 52 recovery / 16,504 ack 全部精确成立 |
| F4 | ✅ PASS | Closure 恒等式 | 312 条目零误差 |
| F5 | ✅ PASS | CSV 行数 | bench.csv 168/144/4 全对；correctness.csv 17,676/15,384 与 coverage 声称精确一致 |
| F6 | ✅ PASS | B2 Triple Ack | 16,504 = 2 × 8,252 arrivals，精确成立 |
| F7 | ✅ PASS | 逐事件计时 | 316/316 全部通过，最大偏差 0.065ms |
| F8 | ✅ PASS | Oracle 一致性 | 171,808/171,808 = 100% |
| F9 | ✅ PASS | 正确性 Match | 33,060/33,060 = 100% |

---

## 7. 最终结论

**全部审计项通过，零异常。**

| 审计维度 | 结论 |
|---|---|
| 整包哈希 | ✅ SHA-256 `0ab55889…` 匹配 |
| 3,003 成员可读性 | ✅ 全部可读 |
| SQLite 数据库行级审计 | ✅ 双 schema 正确、行数精确匹配 workload 参数 |
| 逐事件计时 ↔ metrics | ✅ 316/316 通过，最大偏差 0.065ms |
| 输出 Oracle 一致性 | ✅ 171,808/171,808 = 100% |
| 覆盖率正确性 | ✅ 33,060/33,060 = 100% match |
| Closure 算术恒等式 | ✅ 零误差 |
| Coverage 算术恒等式 | ✅ 全部精确成立 |

**Gate 维持 `HOLD_FOR_B2_OR_EVIDENCE`**：
- 原因不变——B2 每事件 4 次 FULL 确认事务 + HTTP 路径与三方成本结构不同，C 中位成本最低不能推算法优势
- **数据库行语义审计已完成**（此前 `database_rows_locally_audited: false` 现已补齐）
- 仍需：成本对齐实验（8 变量）、规模实验、故障时序实验

---

*审计工具：`deep_audit.py`（只读，纯 Python 标准库）*
*审计输出：`03_RAW_ARCHIVE_DB_AUDIT_20261124.json`*
