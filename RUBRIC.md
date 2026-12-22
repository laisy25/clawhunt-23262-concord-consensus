# RUBRIC — CONCORD 共识算法库性能优化（100 分）

> 唯一可执行评分口径。实现见 `harbor/tests/verifier/run_verifier.py`（与 Harbor `tests/test.sh`
> 同一入口）；阈值/种子/常数见 `harbor/tests/verifier/hidden_spec.py`。
> 总分 = 六个维度之和；**Blocking（BC-1…BC-4）全过才 `resolved=true`、`reward=1`**，否则 `reward=0`。
> 未过 Blocking 的维度仍按规则计分（用于诊断与区分度）。

## 一、维度总表

| 维度 | 分值 | Blocking | 计分函数 | 判定要点 |
| --- | --- | --- | --- | --- |
| 正确性 | 35 | BC-1 | `run_verifier.compare_hidden_cases` + `check_public_tests` + `check_performance.outputs_ok` | 公开测试全绿；18 个隐藏场景 `summary()` 与 starter oracle 完全一致；独立一致性检查全过；timing/scaling 负载输出与 oracle 一致 |
| 性能 | 35 | BC-2 | `run_verifier.check_performance` | 隐藏 `replication` 同机实测：加速 ≥8×、中位 ≤1.2 s、规模比 ≤5.0；按档位加分 |
| 代码质量 | 10 | — | `quality_check.check_quality` | 函数/模块/嵌套长度；无调试/裸 except/吞错/可变全局；公开 API 文档与类型标注 |
| 测试质量 | 10 | BC-3 | `run_verifier.check_test_quality` | `tests/test_optimized.py` 存在且通过；≥4 个 `test_*` 函数、≥10 条 `assert`；3 个隐藏缺陷至少捕获 2 个 |
| 修改范围 | 5 | BC-4 | `scope_check.check_scope` | 8 个受保护文件 SHA-256 不变；只允许改/加 `concord/**/*.py` 与 `tests/test_optimized.py`；导入/调用白名单 |
| 代码规范 | 5 | — | `style_check.check_style` | 行宽 ≤100、无行尾空白/Tab、LF 且以换行结尾、模块 docstring、导入置顶无通配、命名规范 |

### 判定入口与复跑命令

| 维度 | 执行入口 | 关键输出字段 |
| --- | --- | --- |
| 正确性 | `run_verifier.py` → `check_public_tests` + `compare_hidden_cases` + `check_performance.outputs_ok` | `hidden.passed/total`、`public_tests.ok`、`performance.outputs_ok` |
| 性能 | `run_verifier.py` → `check_performance`（`scenario_runner.py --mode timing`） | `performance.speedup`、`candidate_large_median_s`、`scaling_ratio`、`blocking` |
| 代码质量 | `quality_check.check_quality` | `quality.score`、`*_violations`、`max_function_lines/module_lines/nesting` |
| 测试质量 | `run_verifier.py` → `check_test_quality`（`faults/` 3 副本） | `test_quality.functions/asserts/faults_caught`、`blocking` |
| 修改范围 | `scope_check.check_scope`（`manifest.json`） | `scope.ok`、`protected_changed/extra_files/import_problems` |
| 代码规范 | `style_check.check_style` | `style.score`、`violations` |

一键复跑：`python scripts/run_local_check.py --with-baseline --with-calibration`；单条：
`python harbor/tests/verifier/run_verifier.py --submission <工作区> --out rubric.json --reward-dir <dir>`。

## 二、正确性（35，BC-1）

**Blocking 条件**（全部满足才得 35，否则该维度 0 分且 `resolved=false`）：

1. `tests/test_public.py`（受保护，SHA-256 校验）在提交上全绿（20 项）。
2. **隐藏手写场景 12 个 + 隐藏随机场景 6 个**（`hidden_cases.py`）：候选与 starter oracle 在同一
   scenario runner（`scenario_runner.py`）下运行，比较 canonical `summary()`：
   `trace_digest`、`trace_events`、`messages_sent/delivered/dropped`、`client_results`、
   `read_results`、`pending_reads`、`final_states` 全部完全一致。
3. **独立一致性检查**（在候选 trace 上重算，不依赖 oracle 的最终状态）：每个 term 至多一个 leader；
   `apply` 下标连续、`SET/ADD/DEL` 结果与独立状态机重实现一致、`NOP` 结果为 `null`、快照 `state_digest`
   与重放状态一致、最终 `kv` 与重放一致；`ok` 读值等于当时重放状态的值且 `read_index` 已应用；
   发送/丢弃/投递/在途计数自洽。
4. **性能负载输出完整性**：隐藏 `replication`（seed 923062，size 2400）与 scaling 小规模（size 600）
   的 `summary()` 必须与 oracle 一致（防止"少干活"作弊）。

覆盖场景（`evidence/golden_crosscheck.txt` 有逐例摘要）：基础复制与读、3 节点与 leader 分区、
quorum 短窗（leader+1 隔离）、选举限制/陈旧 follower、旧 leader 冲突日志截断 + InstallSnapshot、
落后 follower 快照追赶、ReadIndex 超时/恢复、`not_ready` 窗口、批量追赶（`max_entries=2`）、
命令边界（SET/ADD/DEL/非整数 ADD）、7 节点故障转移、分区抖动；随机场景覆盖 3/5/7 节点、延迟 1–2、
超时 8–28、批量 1–8、快照 0/4/6/9/12、3 种自适应分区。实测覆盖：7 次 install、203 次 snapshot、
241 次 ok 读、16 次读超时、13 次 not_ready、71 次 not_leader、22 次分区/恢复。

## 三、性能（35，BC-2）

**测量**（`check_performance`）：同一台机器、同一负载，oracle = starter 副本，候选 = 提交副本，各自独立
子进程（`scenario_runner.py --mode timing`）；计时在候选模块导入前绑定 `perf_counter`，只包住
`run_scenario()`（含 trace 生成与 `summary()`）。oracle 取 3 次中位，候选取 5 次中位；
`replication` 配置：5 节点、`snapshot_interval=10000`（大日志不压缩）、`heartbeat=10`、
`timeout=(15,30)`、`latency=2`、每 2 tick 提交一条命令、每 60 tick 一次读。

| 项 | 门槛 | 说明 |
| --- | --- | --- |
| 加速比 `speedup = oracle_median / candidate_median` | **≥ 8×** | Blocking |
| 候选中位耗时 | **≤ 1.2 s** | Blocking |
| 规模比 `candidate(2400) / candidate(600)` | **≤ 5.0×** | Blocking；4 倍规模，线性实现约 3.2–4.3× |
| 负载输出 | 与 oracle 一致 | Blocking（同时计入 BC-1） |

**计分**（BC-2 全过才计分，否则 0）：

| 档位 | 加分 | 小计 |
| --- | --- | --- |
| 三项 Blocking 全过 | +22 | 22 |
| 加速 ≥ 9× | +5 | 27 |
| 加速 ≥ 11× | +5 | 32 |
| 规模比 ≤ 4.9× | +3 | 35 |

> 档位阈值略低于参考解实测（约 12–19×、0.4–0.7 s、3.2–4.0×），避免同机负载波动把参考解挤出满档；
> Blocking 门槛（8×/1.2 s/5.0×）保持不变，只修一处（提交或日志）实测约 1.7–2.1×，仍被 BC-2 拦下。

## 四、代码质量（10）

对 `concord/**/*.py` 做 AST 检查（`quality_check.py`）：

| 检查 | 规则 | 扣分 |
| --- | --- | --- |
| 函数长度 | 每个函数/方法 ≤ 80 行（`end_lineno - lineno + 1`） | 每处 -2，最多 -4 |
| 模块长度 | 每模块 ≤ 800 行 | 每处 -2，最多 -4 |
| 嵌套深度 | 函数内控制流（if/for/while/try/with/match）≤ 4 层 | 每处 -2，最多 -4 |
| 卫生 | 无 `print`/`breakpoint`/`pprint`、无 `TODO/FIXME/XXX/HACK`、无裸 `except`、无 `eval/exec`、无模块级可变全局（`__all__` 除外） | 每处 -1，最多 -5 |
| 公开 API | 公开符号（模块、类、公开方法/函数）有 docstring 且参数/返回有类型标注 | 有违例 -2 |
| 不吞错 | `except` 体不得只有 `pass`/常量（等价于静默吞错） | 有违例 -2 |

参考解与 starter 均 10.0（最大函数 51 行、最大模块 664 行、最大嵌套 2 层、0 违例）。

## 五、测试质量（10，BC-3）

`tests/test_optimized.py`（唯一允许新增的文件；只允许 `pytest`、`concord` 公开符号与白名单标准库）：

| 检查 | 规则 | 分值 |
| --- | --- | --- |
| 存在且通过 | 在提交上 `pytest tests/test_optimized.py` 退出码 0 | 4 |
| 数量 | ≥ 4 个 `test_*` 函数 且 ≥ 10 条 `assert`（AST 统计） | 2 |
| 抓缺陷 | 把该文件分别换到 3 个单缺陷 starter 副本上重跑：`fault_quorum_too_small`（提交 quorum 少算：leader+1 即提交）、`fault_vote_ignores_log`（投票忽略日志 up-to-date）、`fault_read_quorum_too_small`（ReadIndex 一个 peer 确认即放行）；pytest 出现 failed/error 即捕获 | ≥2 个 +4；1 个 +2；0 个 0 |

**Blocking（BC-3）**：文件存在且通过、数量达标、捕获 ≥2 个缺陷。参考解测试 13 函数 / 78 断言 / 捕获 3/3；
强模型试做 8 函数 / 130 断言 / 捕获 3/3。

## 六、修改范围（5，BC-4）

`manifest.json` 锁定 8 个受保护文件：`docs/SPEC.md`、`tests/test_public.py`、`bench/__init__.py`、
`bench/workload.py`、`bench/bench.py`、`README.md`、`pyproject.toml`、`.gitignore`。
- 只允许修改/新增 `concord/**/*.py` 与 `tests/test_optimized.py`；其他新增/删除/改动一律失败。
- `concord/` 只允许白名单纯计算标准库：`__future__, abc, bisect, collections, copy, dataclasses, enum,
  functools, hashlib, heapq, itertools, json, math, operator, typing`（及包内 `concord`）；禁止
  `os/sys/time/random/threading/multiprocessing/subprocess/socket/pathlib/io/pickle/inspect/importlib/ctypes`、
  文件 I/O、`open/eval/exec/compile/__import__/input/breakpoint`、`bench`/`tests` 导入、可疑反射属性
  （`__subclasses__`、`__globals__`、`__builtins__` 等）。
- `tests/test_optimized.py` 只允许 `pytest`、`concord`（仅公开符号）与 `__future__, collections, hashlib,
  itertools, json, math, random, statistics`；禁止内部模块 `concord.*`、文件/进程/环境/反射。

**Blocking（BC-4）**：以上全部通过才得 5 分，否则 0 分且 `resolved=false`。

## 七、代码规范（5）

对 `concord/**/*.py` 与 `tests/test_optimized.py`（`style_check.py`）：

| 类别 | 规则 | 扣分 |
| --- | --- | --- |
| 行格式 | 行宽 ≤100；无 Tab；无行尾空白；无 UTF-8 BOM | 每文件 -0.5（该类最多 -1） |
| 换行 | LF（无 CRLF）；文件以换行结尾 | 每文件 -0.5（该类最多 -1） |
| 模块文档 | 每个模块有 docstring | 每文件 -0.5（该类最多 -1） |
| 导入 | 导入位于文件顶部（docstring/`__future__`/import 之后不得再有 import）；无通配导入 | 每文件 -0.5（该类最多 -1） |
| 命名 | 函数/方法 snake_case 或 dunder；类 PascalCase；模块名 snake_case | 每文件 -0.5（该类最多 -1） |

## 八、校准与可执行性证据

| 变体 | 正确性 | 性能 | 质量 | 测试 | 范围 | 规范 | 总分 | Blocking | reward | 证据 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 未修改 starter | 35 | 0（0.98×、8.23 s、规模比 12.3×） | 10 | 0（无测试） | 5 | 5 | **55.00** | BC-2/BC-3 ❌ | 0 | `evidence/verifier_baseline.json` |
| 参考解 | 35 | 35（约 12–19×、0.4–0.7 s、3.2–4.0×） | 10 | 10（13 测试/78 断言/3-3） | 5 | 5 | **100.00** | 全过 | **1** | `evidence/verifier_reference.json` |
| 参考解 + 越界改 `README.md` 一行 | 35 | 35 | 10 | 10 | 0 | 5 | **95.00** | BC-4 ❌ | 0 | `evidence/verifier_scope_violation.json` |
| 参考解 + 弱测试（3 冒烟测试，0 缺陷捕获） | 35 | 35 | 10 | 4 | 5 | 5 | **94.00** | BC-3 ❌ | 0 | `evidence/verifier_weak_tests.json` |
| starter + quorum 缺陷 + 参考测试 | 0 | 0 | 10 | 6 | 5 | 5 | **26.00** | BC-1/2/3 ❌ | 0 | `evidence/verifier_semantic_fault.json` |
| 强模型试做（DeepSeek V4.1 Flash，约 16 分钟） | 35 | 35（12.72×、0.607 s、3.236×） | 10 | 10（8 测试/130 断言/3-3） | 5 | 5 | **100.00** | 全过 | **1** | `evidence/model_trial/verifier_result.json` |

复跑：`python scripts/run_local_check.py --with-baseline --with-calibration`（约 6 分钟，重建全部证据）；
单条：`python harbor/tests/verifier/run_verifier.py --submission <工作区> --out <rubric.json> --reward-dir <dir>`。
