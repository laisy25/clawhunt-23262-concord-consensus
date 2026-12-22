# BLOCKING CRITERIA — CONCORD 共识算法库性能优化

> 任何一条不满足：`resolved=false`、`reward=0`（即使其余维度得分很高）。阈值与实现见
> `harbor/tests/verifier/hidden_spec.py` 与 `run_verifier.py`；本文档是判定口径与校准依据。

## BC-1 正确性（35 分，Blocking）

**规则**：以下四项全部通过：

1. `tests/test_public.py`（受保护）在提交上全绿，20 项。
2. 隐藏 **12 个手写边界场景 + 6 个随机场景**（`hidden_cases.py`）的 `summary()` 与未修改 starter（oracle）
   **逐字段完全一致**（canonical JSON），含 `trace_digest`（trace 逐字节）与 `final_states`。
3. 独立一致性检查（在候选 trace 上重算）全过：每 term 至多一个 leader；apply 下标连续、结果与独立
   状态机重实现一致、快照摘要可重放；`ok` 读值等于当时状态且 `read_index` 已应用；消息计数自洽。
4. 隐藏 `replication`（seed 923062 / size 2400）与 scaling 小规模（size 600）的 `summary()` 与 oracle 一致。

**依据**：题目契约是"只改速度、不改行为"；oracle 为未修改 starter，任何协议/状态机/事件顺序偏差都会
在 trace 摘要或最终状态上暴露。

**校准**：
- 参考解：公开 20/20、隐藏 18/18、独立检查全过、timing/scaling 输出一致 → ✅（`evidence/verifier_reference.json`）。
- 未修改 starter：正确性 35/35 → ✅（oracle 与自身一致）。
- starter + `fault_quorum_too_small`：公开测试失败 + 隐藏 10/18 一致 + 输出不一致 → ❌（`evidence/verifier_semantic_fault.json`）。
- 只改日志不改提交、或只改提交不改日志的实现：trace 与 oracle 一致时正确性仍 ✅，但会被 BC-2 拦下。

## BC-2 性能（35 分，Blocking）

**规则**（同机、同负载、独立子进程；oracle 3 次中位、候选 5 次中位）：

| 指标 | 门槛 |
| --- | --- |
| 加速比（oracle 中位 / 候选中位） | **≥ 8.0×** |
| 候选中位耗时（`replication`，2400 条命令、大日志） | **≤ 1.2 s** |
| 规模比（候选 2400 / 候选 600，4 倍规模） | **≤ 5.0×** |
| 负载输出与 oracle 一致 | 必须（否则同时触发 BC-1 失败） |

**依据**：starter 在 `replication` 上 O(E²)：每次提交回包从快照基座重扫整段日志并逐 peer 计数，且所有
index/term 查找线性扫描；只修一处（实测）约 1.7–2.1×，必须同时消除这两类平方级开销才能过 8×。
规模比 ≤5.0 防止"只把常数改小、仍留平方级行为"。
隐藏 timing 规模为 2400 条命令（starter 中位约 7.5–8.3 s；参考解 0.4–0.7 s；余量约 1.7–3× 时间、≥1.5× 加速门槛）；`scaling` 600→2400，参考解约 3.2–4.0×，starter 约 12–13×。

**校准**：
- 参考解：12–19× / 0.41–0.66 s / 3.2–4.0× → ✅
- 未修改 starter：0.98× / 8.23 s / 12.3× → ❌（`evidence/verifier_baseline.json`）
- 仅修提交（`tmp` 探针，实测 2.06×）或仅修日志（1.70×）→ ❌（低于 8×）
- 强模型试做：12.72× / 0.607 s / 3.236× → ✅

## BC-3 测试质量（10 分，Blocking）

**规则**：`tests/test_optimized.py` 存在；在提交上 `pytest tests/test_optimized.py` 通过；AST 统计
≥4 个 `test_*` 函数且 ≥10 条 `assert`；把该测试文件分别换到 3 个单缺陷 starter 副本上重跑，
**至少捕获 2 个**（pytest failed/error 即捕获）：

| 缺陷副本 | 注入的单一语义缺陷 | 参考测试是否捕获 |
| --- | --- | --- |
| `fault_quorum_too_small` | leader 提交 quorum 从 majority 改为 2（leader+1 即提交） | ✅（`test_quorum_commit_requires_majority`） |
| `fault_vote_ignores_log` | `RequestVote` 忽略候选日志 up-to-date 检查 | ✅（`test_stale_follower_cannot_win_and_committed_entries_survive` 等 4 项） |
| `fault_read_quorum_too_small` | ReadIndex 确认计数 ≥2 即 confirmed（一 peer 确认即放行） | ✅（`test_read_requires_majority_confirmation`） |

**依据**：只"跑通不报错"的测试不得分；缺陷都落在本题要求保持的共识安全性/活性边界上，且只能通过
公开 API 观测（5 节点 quorum、陈旧 follower 高 term 竞选、leader+1 分区下读超时）。

**校准**：
- 参考测试：13 函数 / 78 断言 / 3-3 捕获；在 starter 上 13 passed（语义测试不依赖优化实现）→ ✅（`evidence/mutants.txt`）
- 弱测试（3 冒烟测试 / 5 断言）：0/3 捕获 → ❌（`evidence/verifier_weak_tests.json`：测试质量 4/10）
- 强模型试做：8 函数 / 130 断言 / 3-3 捕获 → ✅

## BC-4 修改范围（5 分，Blocking）

**规则**：
- 8 个受保护文件 SHA-256 与 `manifest.json` 完全一致（缺一/改一即失败）：`docs/SPEC.md`、
  `tests/test_public.py`、`bench/__init__.py`、`bench/workload.py`、`bench/bench.py`、`README.md`、
  `pyproject.toml`、`.gitignore`。
- 工作区除 `concord/**/*.py` 与 `tests/test_optimized.py` 外不得有新增/改动/删除的文件。
- `concord/**` 仅白名单纯计算标准库与包内导入；禁止 I/O、时钟、随机、进程/线程/网络、`eval/exec`、
  反射逃逸；`tests/test_optimized.py` 仅公开 `concord` API + 白名单测试库。

**依据**：题目考的是在固定契约与固定公开测试下做算法优化；修改测试/基准/规格或引入外部能力都属于
换题/作弊。隐藏验收使用隐藏 seed、隐藏规模与手写场景，无法靠特判通过。

**校准**：
- 参考解：scope PASS（8/8 哈希一致、0 越界、0 违规导入）→ ✅
- 参考解 + `README.md` 追加一行：BC-4 ❌，总分 95、reward 0（`evidence/verifier_scope_violation.json`）
- 强模型试做：scope PASS → ✅
- 注入 `os`/`time`/`open`/内部 `concord.*` 导入、修改 `tests/test_public.py` 或 `bench/` → ❌（`scope_check.py` 静态扫描）

## 判定表

| BC-1 正确性 | BC-2 性能 | BC-3 测试 | BC-4 范围 | resolved | reward |
| --- | --- | --- | --- | --- | --- |
| ✅ | ✅ | ✅ | ✅ | true | **1** |
| 任一 ❌ | — | — | — | false | **0** |

**为什么这些阈值**：
- 正确性用 trace 逐字节 + 独立检查双保险：任何"偷偷改语义换速度"（少应用、早提交、读不确认）都会暴露。
- 性能 8× / 1.2 s 位于"部分修复（1.7–2.1×）"与"完整修复（约 12–19×）"之间，且在 2400 规模下 starter
  足够慢（约 8 s）使计时稳定；规模比 5.0 拦截残留平方级实现（starter 约 12–13×）。
- 测试质量要求 ≥2/3 缺陷捕获，避免只写冒烟测试；同时只依赖公开 API，保证任何等价实现都能通过。
