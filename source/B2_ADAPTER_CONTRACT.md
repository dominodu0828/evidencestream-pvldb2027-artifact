# B2_ADAPTER_CONTRACT — Feldera 接入合同（v2，2026-11-20）

**修订记录**：v1（2026-11-20 早）经 `05_V2复核与B2合同补充_20261120.md` §3 复核，发现四组问题：验收例不可执行、版本占用检查不完整、重试状态机缺失、草案额外成本被固化为强基线限制。本 v2 逐项修正；v1 原文存档于 `B2_ADAPTER_CONTRACT_v1_20261120.archived.md`。**状态：合同冻结；SQL 草案 NOT_COMPILED；部署与运行 NOT_RUN；最小验收 fixture 已交付且经三方法 harness 可执行性验证（不构成 B2 通过）。本合同不得表述为"已就绪可直接验收"——验收在固定版本编译并接入实际引擎之后。**

## 0. 角色与方法名

- 方法名 `B2_feldera`。四方法对照时，B2 与 B0/B1/C 同机、同语义（SEMANTICS_V1）、同耐久制度（D1）、同完整输出（全部 query_id + 五元组）。
- B2 由三部分组成，**全部计入 B2 成本**：
  1. **公共准入适配器**（common admission adapter）：校验、幂等、占用检查、耐久原始日志、重试状态机；
  2. **Feldera pipeline**（固定版本镜像 + digest）：版本选择与聚合维护；
  3. **输出端**（物化视图读取或客户端重建）：完整输出编码。
- 不可把"引擎内核时间"与"适配器+IPC+序列化+输出"拆开只报前者；B2 行必须端到端。

## 1. 语义映射总纲

优先采用**引擎内选版本**：向 Feldera 输入**原始事件流**（obs_events / claim_events），版本选择、tombstone、质量门控、覆盖分母全部在引擎视图链内完成。备选 `shared_resolver` 模式（§6）只在固定版本无法表达所需计划时启用，且必须另标模式名，不得与端到端时间混表。

### 1.1 版本选择

- obs 以 `entity_id` 为版本键；claim 以 `(cell,bucket)` 为版本键。每个键取**最高 version**；抵达顺序只决定可见快照推进，不影响有效状态。
- **先选最高版本，再处理 retract**：最高版本 op='retract' 即 tombstone（该实体无有效位置）；不得先过滤 retract 再选版本（已被负对照 `mut_filter_retract_first` 证伪）。
- **旧版本与占用的区分（v2 修正）**：一个"旧版本"事件只有在**该 (键,版本) 未被占用**时才是合法的审计历史（accepted、输出不变）；若该 (键,版本) 已被任何已接受事件占用，则是**冲突，必须拒绝**（含载荷相同、event_id 不同的情形）。判定依据是占用历史全表，不是当前最高版本。
- 同 event_id 且载荷完全相同：幂等 replay。同 event_id 载荷不同：拒绝。
- 无先验有效位置的 tombstone（首个事件即 retract）是合法 no-op。

### 1.2 移格原子性

- 移格/移桶是**一个逻辑 obs 事件**（更高 version 的 upsert，位置为新城），引擎内选版本自动撤销旧位置；任何快照读取都不得观察到 -old/+new 的中间态。
- `shared_resolver` 模式下一逻辑事件产生多条变更记录，必须满足 §6.3 原子性。

### 1.3 质量与覆盖

- claim 最新版 covered=0 的格：保留观测存储（原始 n/s），数值与覆盖贡献（门控后 g）同时退出；翻转 true 时恢复。缺 claim 视为 false。
- `v(k)=1 ⟺ latest_claim.covered=1 ∧ n(k)>0`；有效零值可覆盖。
- expected_cells = |Uq| 固定分母；空成员查询 `(0,0,0,0,null)`；空 queries 集 `{}`。
- observed_sum 为整数和；比例仅最后一步整数相除得 double；不用浮点 SUM 替代整数（另见 §5.3）。

## 2. 三重确认（ack）模型

每逻辑事件 i 分别记录三个时间戳，三者**不可合并**：

| ack | 定义 | 机制（按固定版本核实后落实现） |
|---|---|---|
| `durable_log_ack(i)` | 原始事件已写入 B2 自己的耐久日志（SQLite WAL+FULL，与其他方法同保证）且 fsync 返回 | SQLite commit 返回 |
| `input_accept_ack(i)` | 引擎已接收该事件进入输入关系 | Feldera ingress 响应；**HTTP 202/200 只是接收回执** |
| `derived_visible_ack(i)` | 该事件的增量已并入派生视图，此后读取可见 | 必须使用所固定版本提供的事务/屏障机制（journaling 事务 ack、input frontier/epoch 等待或等价 API）；**轮询间隔计入 B2**；无屏障机制则本合同判为不可验收 |

规则：

1. HTTP/SDK 接收成功**不是** derived_visible_ack；禁止用 send-then-sleep 代替屏障。
2. 驱动在 derived_visible_ack(i) 后才允许调度 read；read 输出绑定 `arrival_prefix = i`。
3. **进度证据（v2 修正）**：结果恰好不变的事件（replay、旧版本、no-op 修订）同样必须有 derived_visible_ack 或等价进度证明；**不得用"观察到了输出变化"充当屏障**。
4. 任一 ack 缺失或超时：不填零、不沿用旧快照；进入 §4.5 状态机处理。

## 3. 输出契约

- 每次调度读取输出**全部 query_id**（含 empty 成员查询）与五元组 `(observation_count, observed_sum, covered_cells, expected_cells, coverage_ratio)`，按 query_id 规范排序，编码与 B0/B1/C 相同（`json.dumps(sort_keys, separators=(',',':'), ensure_ascii=False)`）。
- 快照绑定 arrival prefix；`coverage_manifest` 的 B0 oracle JSONL 是逐 arrival 期望。
- 物化视图全表读取与"订阅 changelog + 客户端重建"都允许，但后者把重建、序列化、内存全部计入 B2。
- 缺失/错误/超时不得填零。

## 4. 准入适配器规范（common admission adapter）

与 B0/B1/C 共享同一 `validate()` 语义（字段集合精确匹配、bool 不算整数、值域、universe 边界、实体数上限、2^31 界）。

### 4.1 判定规则（v2 修正：占用全史检查）

1. `validate` 失败 → `rejected`：不产生 engine 输入，accepted 日志不变。
2. event_id 已存在且载荷相同 → 判定 `replay`（进入 §4.5 状态机，见下）。
3. event_id 已存在且载荷不同 → `rejected`。
4. **(键,版本) 占用检查必须覆盖占用历史中的每一个 `(entity_id,version)` 与 `((cell,bucket),version)`**，不只是当前最高版本：新 event_id 占用任何已被占用的 (键,版本) → `rejected`，即使该版本低于该键当前最高版本、即使载荷相同。实现允许直接依赖耐久日志的部分唯一索引（与 B0/B1/C 的 `obs_versions`/`claim_versions` 同构），无需另造内存结构。
5. 其余 → `accepted`：进入 §4.5 状态机。
6. 适配器登记表从耐久日志可重建；恢复后占用索引仍完整。

### 4.2 原子准入事务（v2 修正）

event_id 幂等检查、(键,版本) 占用检查、accepted 日志写入必须处于**同一原子事务**：三者要么一起生效，要么一起不生效。禁止"先查后插"的无事务窗口（并发或崩溃下会出现占用判定与日志不一致）。SQLite 路径即 `Log.append` 的现有事务边界。

### 4.3 判定与可见性的分离（v2 修正：replay ≠ derived-visible）

准入判定（accepted/replay/rejected）**不自动等于**该事件已 derived-visible。replay 只说明"该 event_id 已在耐久日志中"，不说明引擎已处理或输出已可见——日志已提交而引擎未派生的事件重试时，直接返回完成会留下陈旧输出。

### 4.4 状态机（v2 新增）

每 accepted/replay 事件维护状态：

```text
logged_pending   已入耐久日志，未确认引擎接收
engine_accepted  引擎已接收（input_accept_ack）
derived_visible  屏障确认，输出可见（derived_visible_ack）
```

状态绑定 `pipeline_generation`（见 §4.6）与**可证明的处理前缀/事务标识**（固定版本的进度机制给出的 input frontier / transaction id / epoch），不得以猜测或输出对照代替。

### 4.5 重试与故障注入点（计划，全部标 PLAN 直到实际 B2 验证通过）

四个注入点及计划行为（每例需记录：重试 action、日志条数、派生输出、恢复行为）：

| # | 注入点 | 状态 | 计划重试行为 |
|---|---|---|---|
| I1 | 日志提交后、发送前崩溃 | logged_pending | 重启后重建 generation（§4.6），日志事件完整重放；不产生重复（同代去重） |
| I2 | 发送后、input_accept_ack 前崩溃 | logged_pending | 同 I1：不能确定引擎是否已收，按"未确认"处理，重建 generation 后重放；旧 pipeline 不得盲目续写 |
| I3 | input_accept_ack 后、derived_visible_ack 前崩溃 | engine_accepted | 先按固定版本进度机制核实该事件是否已并入；可证明已并入→补发 derived_visible；无法判定→进入不可服务状态，重建新 generation，从耐久日志有序重放一次 |
| I4 | derived_visible 后、客户端确认丢失重试 | derived_visible | 不再次输入；返回其完成状态（含绑定前缀） |

- **可见事件重试**：不再次输入，返回其完成状态。
- **已记日志但未确认可见**：先核实（§4.4 的进度证据）；无法判定时适配器进入**不可服务状态**，重建新的派生 generation 后再恢复服务。**不向状态不明的旧 pipeline 盲目追加**。
- 所有注入行为在 B2 实际验证通过前保持 PLAN；验证时逐一执行并保存证据。

### 4.6 pipeline_generation 与重建（v2 新增）

- 每次新建/重编译 pipeline 分配递增 `generation` 号；事件状态只在其所属 generation 内有效。
- **新 generation 重建**：把耐久 accepted 日志**有序输入一次**。此路径不能被普通客户端 event_id 去重分支全部拦下——去重针对"日志新增"与"**同一 generation 内**的重复投递"；跨 generation 的全量重建重放必须绕过同代去重（例如以日志 seq 为准的重建通道）。
- 重建输入同样按 §1.1 版本语义生效（引擎从原始事件重算，天然幂等）。

## 5. SQL 草案（NOT_COMPILED）

> 实现者必须先固定镜像版本与 digest，核对 SQL 支持范围，再编译验证。**v2 修正：草案不是强基线上限——下述形式允许按固定版本的证明能力做等价优化，前提是完整输出与屏障语义不变。**

### 5.1 中间视图的物化策略（v2 修正）

- v1 草案把全部中间视图写成 MATERIALIZED，并把"每次恢复重编译"写死。这不证明是同等语义与 D1 保证所必需。
- 实现时按固定版本验证：哪些内部状态由引擎自动增量维护；哪些完整物化仅因输出 API 需要。**只物化输出读取所必需的关系**（如 `query_output`）；`latest_obs`/`latest_claim`/`cell_state` 若引擎可作为增量内部计划节点，则不强制 MATERIALIZED。
- **冷编译/部署与恢复分列（v2 修正）**：正常重建派生状态不等同于重新编译。若实测环境支持加载已编译程序（persistent program/collection），恢复必须走该路径并单列 `recovery_ms`；只有实测证明必须重编译时才允许，且单列编译分量并说明原因。
- 不得强制不必要的中间完整物化，再把额外成本解释成成熟引擎劣势（§3.4 强基线公平性）。

### 5.2 首选：引擎内选版本（SQL 草案， NOT_COMPILED）

```sql
-- 静态配置（启动时一次性装入；四方法同源）
CREATE TABLE universe(cell INTEGER NOT NULL, bucket INTEGER NOT NULL, PRIMARY KEY(cell,bucket));
CREATE TABLE queries(query_id VARCHAR NOT NULL PRIMARY KEY);
CREATE TABLE membership(query_id VARCHAR NOT NULL, cell INTEGER NOT NULL,
                        bucket INTEGER NOT NULL, PRIMARY KEY(query_id,cell,bucket));

-- 原始事件流（驱动按 arrival 顺序插入；字段与 SEMANTICS_V1 一致）
CREATE TABLE obs_events(seq BIGINT NOT NULL, event_id VARCHAR NOT NULL,
  entity_id VARCHAR NOT NULL, version INTEGER NOT NULL, op VARCHAR NOT NULL,
  cell INTEGER NOT NULL, bucket INTEGER NOT NULL, value INTEGER NOT NULL);
CREATE TABLE claim_events(seq BIGINT NOT NULL, event_id VARCHAR NOT NULL,
  entity_id VARCHAR NOT NULL, version INTEGER NOT NULL, op VARCHAR NOT NULL,
  cell INTEGER NOT NULL, bucket INTEGER NOT NULL, covered INTEGER NOT NULL);

-- 每 entity 最高版本且为 upsert 的有效观测（先选版本再滤撤回）
-- 物化策略按 §5.1：本视图是否 MATERIALIZED 由固定版本能力决定
CREATE VIEW latest_obs AS
SELECT entity_id, version, op, cell, bucket, value FROM (
  SELECT *, ROW_NUMBER() OVER (PARTITION BY entity_id ORDER BY version DESC) AS rn
  FROM obs_events
) WHERE rn = 1 AND op = 'upsert';

-- 每 (cell,bucket) 最高版本声明（同上，物化策略按 §5.1）
CREATE VIEW latest_claim AS
SELECT cell, bucket, version, covered FROM (
  SELECT *, ROW_NUMBER() OVER (PARTITION BY cell, bucket ORDER BY version DESC) AS rn
  FROM claim_events
) WHERE rn = 1;

-- 格状态：质量接受且有观测才贡献（整数精确计算）
CREATE VIEW cell_state AS
SELECT u.cell, u.bucket,
  CASE WHEN c.covered = 1 AND o.n > 0 THEN o.n ELSE 0 END AS n,
  CASE WHEN c.covered = 1 AND o.n > 0 THEN o.s ELSE 0 END AS s,
  CASE WHEN c.covered = 1 AND o.n > 0 THEN 1 ELSE 0 END AS covered
FROM universe u
LEFT JOIN latest_claim c ON c.cell = u.cell AND c.bucket = u.bucket
LEFT JOIN (SELECT cell, bucket, COUNT(*) AS n, SUM(value) AS s
           FROM latest_obs GROUP BY cell, bucket) o
  ON o.cell = u.cell AND o.bucket = u.bucket;

-- 每查询五元组：输出读取所必需的完整关系（物化与否按输出 API 决定）
CREATE VIEW query_output AS
SELECT q.query_id,
  COALESCE(SUM(cs.n), 0) AS observation_count,
  COALESCE(SUM(cs.s), 0) AS observed_sum,
  COALESCE(SUM(cs.covered), 0) AS covered_cells,
  COALESCE(m.expected, 0) AS expected_cells,
  CASE WHEN COALESCE(m.expected, 0) > 0
       THEN CAST(COALESCE(SUM(cs.covered), 0) AS DOUBLE) / m.expected
       ELSE NULL END AS coverage_ratio
FROM queries q
LEFT JOIN (SELECT query_id, COUNT(*) AS expected FROM membership GROUP BY query_id) m
  ON m.query_id = q.query_id
LEFT JOIN membership mem ON mem.query_id = q.query_id
LEFT JOIN cell_state cs ON cs.cell = mem.cell AND cs.bucket = mem.bucket
GROUP BY q.query_id, m.expected;
```

要点与风险（实现者逐项核对）：

- `ROW_NUMBER()` 的增量化支持以固定版本文档为准；不支持则用 §5.3 MAX-join 形或 §6。
- 同键同版本在准入层已拒绝，视图层无 tie 处理。
- **SUM 的整数语义（v2 修正）**：`SUM(value)` 必须以经固定版本验证的**至少 64 位整数运算**实现——显式 cast 的写法在编译时确定，不假定类型推导正确。编译后执行**正负极值抵消与大和测试**（例如 ±10^9×10^6 界内的组合），确认无溢出/浮点降级。
- expected 用 `COUNT(*)` 聚合，避免依赖外连接行数；等价性由 fixture 与 coverage 覆盖（空成员、重叠成员）。

### 5.3 备选：MAX-join 形（若窗口函数不可增量化）

```sql
CREATE VIEW latest_obs AS
SELECT o.entity_id, o.version, o.op, o.cell, o.bucket, o.value
FROM obs_events o
JOIN (SELECT entity_id, MAX(version) AS mv FROM obs_events GROUP BY entity_id) mx
  ON mx.entity_id = o.entity_id AND mx.mv = o.version
WHERE o.op = 'upsert';
-- latest_claim 同构（PARTITION BY cell,bucket）
```

同键同版本已被准入层拒绝，MAX 唯一，join 不产生重复行；等价性写入实现报告。物化策略同样按 §5.1。

## 6. 备选模式：shared_resolver（仅当 §5 均不可编译为增量化计划）

1. 公共 version resolver 把每个逻辑事件解析为**有效实体/声明的 -old/+new 变更**（不做覆盖、join、查询聚合）；B1/B2/C 各挂独立 resolver 实例与日志，B0 仍从原始日志重建作为判据。
2. -old/+new 必须在同一引擎事务/批次内生效：写全两组变更后放行 derived_visible_ack；禁止中间快照被读。
3. resolver 处理：移格、tombstone（-old /+none）、旧版本晚到（**未占用**的旧版本不产生变更；已占用的 (键,版本) 冲突拒绝，与 §4.1 一致）、同 ID 冲突拒绝。
4. 所有方法支付 resolver 成本；结果表另标 `shared_resolver`。
5. resolver 正确性由 frozen verifier 的 -old/+new 逐 arrival 对齐 B0 检查。

## 7. 恢复规则（v2 修正）

| 情形 | 规则 |
|---|---|
| 正常重开 | 优先**加载已编译程序**（若固定版本支持）→ 新 generation 按序重放耐久 accepted 日志 → 等屏障 → 首个完整输出 = 关机前输出 = 冻结 oracle；只有实测证明必须重编译时才重编译，编译分量单列（§5.1） |
| 已提交未派生（I1/I2/I3） | 按 §4.5 状态机：可证明已并入→补 visible；无法判定→不可服务，重建新 generation，从耐久日志有序重放一次（§4.6 绕过同代去重） |
| 确认丢失重试（I4） | derived_visible 事件不再次输入；返回完成状态与绑定前缀 |
| 引擎自身 checkpoint/持久化（若启用） | 属附加持久化，不得暗中取消 D1 原始日志；附加成本单独记账并说明保证差异 |
| 屏障 API 不支持崩溃恢复语义 | 记为不可验收，保持 NOT_RUN |

## 8. 最小验收集（v2 修正：机器可读 fixture）

验收例已从"13 行叙述表"改为**机器可读 fixture**：`experiments/b2_fixtures_v1/`（6 例，manifest 含 SHA-256），每例含 reset、完整 universe/queries、有序事件、逐步 action、accepted 日志计数与**全部查询的完整期望输出**（无省略号或文字性期望）。六例覆盖：最后实体撤回（同格双实体不误删）、真正未占用旧版本迟到（accepted、日志增长、输出不变）、tombstone 不复活、移格到接受/未接受位置（a_only/c_only 反向变化捕获"未移动"，all 不变不等于正确）、占用旧版本冲突（低于当前最高版本仍拒绝）与同 ID 重放（日志不增长）。

执行方式：

```text
python tests/verify_b2_fixtures.py --harness B0_full_sql,B1_indexed_partition,C_delta   # 已执行，87 条检查 PASSED
python tests/verify_b2_fixtures.py --adapter <module.Class>                             # B2 验收入口（当前 NOT_RUN）
```

adapter 必须实现 `update(event) → True | 'replay' | 'rejected'`、`read() → {query_id: (n,s,c,d,ratio)}`、`log_count() → int`、`close()`。harness 运行只证明 fixture 可执行且期望与现有三方法一致；**B2 验收以 --adapter 运行全过为准**，当前状态 NOT_RUN。

fixture 通过后接 `tests/verify_frozen_workloads.py` 扩展 B2 的六份冻结文件逐 arrival 对齐（同 B0 oracle），再谈四方矩阵。

## 9. 环境记录

- 2026-11-20 复核探测（`runs/b2_env_probe_20261120_031200_000000/probe_results.json`）：docker exit 127、WSL exit 50——与 2026-11-18 一致。**部署 NOT_RUN**。启用路径：(a) 用户授权本机安装 WSL2+Docker（需重启）；(b) 迁移 Linux 主机，四方法一并迁移重验。届时记录：镜像名+digest、Feldera 版本、CPU/内存/worker/存储限制、持久化配置、编译 profile、SQL/适配器哈希、客户端与服务端版本。
- 远程 B2 只可用于语义对齐（§8/§10），不得与本机 Python 微秒计时计算倍速。

## 10. 成本入账清单（B2 行必填，缺失标 null 并注明原因）

冷启动/编译（与恢复重编译分列，§5.1）、静态配置装载、准入适配器（校验+幂等+占用检查+日志，含状态机开销）、引擎转发、屏障等待、调度读取（物化读或客户端重建）、排序与规范序列化、关机、恢复（程序加载/重编译分列 + 重放 + 首正确快照）、恢复关机；peak RSS（pipeline+客户端+控制面分别列基线与增量）；持久化字节（B2 日志 + 任何 checkpoint 物化，分列）。
