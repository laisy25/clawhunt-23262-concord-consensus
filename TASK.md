# CONCORD 共识算法库：日志复制、提交与快照性能优化（专家）

## 背景

`/app` 里是一个可以正确运行的、纯 Python 的确定性共识算法库 **CONCORD**（Raft 风格的复制日志与集群模拟器）：它实现了 leader 选举、日志复制与冲突截断、多数派提交、快照压缩与 InstallSnapshot、线性一致 ReadIndex 读取，并自带虚拟时钟 + 固定延迟网络 + 分区 + canonical 事件 trace 的确定性模拟器。

当前实现为了直观正确，每次提交推进都从快照基座重扫整段日志并逐 peer 计数，日志的 index/term 查找也是线性扫描；在大日志复制场景（隐藏 timing 规模）下，starter 的中位耗时约 **7–8.5 秒**，且随日志长度呈平方级增长。你的任务是：**在不改变任何可观察行为（trace 逐字节一致、`summary()` 一致）的前提下，把库优化到可用的水平**，并补齐能抓住语义回归的测试。

## 工作区

工作目录 `/app`（本仓库根）：

- `docs/SPEC.md` —— **行为与 trace 契约的唯一权威定义**（公开 API、异常、状态机、RPC 字段与冲突提示、事件顺序、trace 格式与摘要、快照/读取语义、性能与范围约束）。任何改动都必须与它逐条、逐事件一致。
- `concord/` —— 库实现（`model.py`、`messages.py`、`trace.py`、`log.py`、`readbarrier.py`、`replica.py`、`cluster.py`）。这是你**唯一可以改代码**的地方，可新增模块。
- `tests/test_public.py` —— 公开验收测试（**受保护，不得修改**）。
- `bench/workload.py`、`bench/bench.py` —— 确定性场景生成器与基准脚本（**受保护，不得修改**）。隐藏验收使用同一生成器的**隐藏 seed、隐藏规模**与额外的手写场景/随机场景。
- `README.md`、`pyproject.toml`、`.gitignore` —— 受保护，不得修改。

## 交付物

1. **优化后的 `concord/`**：保持公开 API（`Cluster`、`ClusterConfig`、`propose`、`request_read`、`read_result`、`tick`/`run`、`leader`、`state`、`partition`、`heal`、`summary`、`trace_lines`、`trace_digest` 等）的签名、默认值、异常与返回类型不变；可新增内部模块，但不引入任何第三方依赖或非标准库能力。**trace 必须与 starter 逐字节一致**。
2. **新增 `tests/test_optimized.py`**：你为本次优化补充的回归测试（唯一允许新增的文件；不得修改既有测试）。测试须能独立通过，并真正覆盖你改动涉及的语义边界（quorum 提交、选举限制/leader 完备性、冲突截断、快照与 InstallSnapshot、ReadIndex、命令与状态机等），不能只是"跑通不报错"。

## 硬性验收（任一不满足即 0 分）

1. **正确性**：隐藏验收用**未修改的 starter** 作为 oracle，在隐藏手写边界场景、隐藏随机场景（不同节点数/延迟/超时/快照间隔/分区模式）与公开测试上比对；`summary()`（含 `trace_digest`、`final_states`、`read_results`、`client_results`）必须与 oracle **完全一致**；性能/扩展性负载的输出也必须与 oracle 一致（防止"少干活"式作弊）。公开测试必须全绿。
2. **性能**：在隐藏 `replication` 负载（5 节点、大日志、隐藏 seed 与隐藏规模）上（同机、同负载实测）：
   - 相对未修改 starter **中位加速 ≥ 8×**；
   - 优化后中位耗时 **≤ 1.2 s**；
   - `scaling` 负载从小规模增至 4 倍规模时，中位耗时比 **≤ 5.0×**（不得残留平方级/超线性行为）。
3. **测试质量**：`tests/test_optimized.py` 存在、在提交上全绿；≥ 4 个 `test_*` 函数且 ≥ 10 条 `assert`；把你提交的测试分别跑在 **3 个注入语义缺陷的 starter 副本**上时，至少捕获 2 个（pytest 出现 `failed` 即算捕获）。
4. **修改范围**：只允许改动 `concord/**`（仅 `.py`）并新增 `tests/test_optimized.py`。其余文件按 SHA-256 校验，任何改动/删除/新增其他文件均失败。`concord/` 内只允许纯计算标准库模块（白名单见 `docs/SPEC.md` §7；禁止 `os`、`time`、`random`、`sys`、`subprocess`、`threading`、`multiprocessing`、`socket`、`ctypes`、`inspect`、`importlib`、文件 I/O、`open()`、`eval`/`exec` 以及导入 `bench`/`tests` 等）。

## 评分 Rubric（100 分，Blocking 全过才计分）

| 维度 | 分值 | 判定 |
| --- | --- | --- |
| 正确性 | 35 | 公开测试 + 隐藏手写场景 + 隐藏随机场景 + 性能/扩展性输出全部与 oracle 一致（Blocking）；并做独立一致性检查（每 term 至多一个 leader、apply 重放与 `kv` 一致、`ok` 读值与当时 `kv` 一致） |
| 性能 | 35 | 三项 Blocking 门槛（加速 ≥8×、中位 ≤1.2 s、规模比 ≤5.0）过则得 22；加速 ≥9× 再 +5；≥11× 再 +5；规模比 ≤4.9 再 +3 |
| 代码质量 | 10 | 函数 ≤80 行、模块 ≤800 行、嵌套 ≤4；无 print/调试/TODO/bare except/eval/global 可变状态；公开 API 有文档与类型标注；无吞错 |
| 测试质量 | 10 | `tests/test_optimized.py` 存在且通过（4）；≥4 个测试函数且 ≥10 条断言（2）；3 个注入缺陷捕获 ≥2 个（4，1 个得 2） |
| 修改范围 | 5 | 受保护文件哈希不变、无越界新增/删除、无禁用导入与逃逸调用（Blocking） |
| 代码规范 | 5 | 行宽 ≤100、无行尾空白/Tab、文件以换行结尾、模块有 docstring、命名 snake_case/PascalCase、导入置于文件顶部且无通配导入 |

参考解在隐藏 timing 负载上约 **12–19×、0.4–0.7 s、规模比约 3.2–4.0×**；`tests/test_public.py`（20 项）在参考解上全绿；参考回归测试捕获 3/3 缺陷；未修改 starter 约 **55/100、reward=0**（被性能与测试质量 Blocking 拦下）。

## 自检命令（在 `/app` 下）

```bash
python -m pytest -q
python -m ruff check concord tests
python bench/bench.py --profile replication --seed 23062 --repeat 3
python bench/bench.py --profile scaling --size 600 --seed 23064 --repeat 3
python bench/bench.py --profile scaling --size 2400 --seed 23064 --repeat 3
python bench/bench.py --profile failover --seed 23063 --repeat 1
python bench/bench.py --profile mixed --seed 23065 --repeat 1
```

公开种子（23062–23065）只用于本地开发；隐藏验收使用同一场景生成器的隐藏种子、隐藏规模及手写/随机场景。先记录 starter 的 `median_s` 与 `trace_digest`，优化后 `trace_digest` 必须完全相同。

## 约束

- 不联网、不安装依赖、不修改受保护文件、不读取工作区外的文件或环境变量；不针对 seed、规模或场景做特判。
- 不要求也不允许改 `bench/`、`tests/test_public.py`（`test_optimized.py` 除外）、`docs/`、`pyproject.toml`、`README.md`、`.gitignore`。
- `tests/test_optimized.py` 只允许导入 `pytest`、`concord`（公开符号）与白名单标准库（见 `docs/SPEC.md` §7）；它会被换到参考实现与缺陷副本上重跑，只能使用公开 API。
- 完成后简述你的优化思路、实测加速与规模比、以及 `test_optimized.py` 覆盖了哪些语义边界。
