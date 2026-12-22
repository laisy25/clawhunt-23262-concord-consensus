# CONCORD — 确定性 Raft 风格共识日志库与模拟器

`concord/` 是一个纯 Python、单线程、确定性的共识算法库：它实现了 Raft 风格的
**leader 选举、日志复制与冲突截断、多数派提交、快照压缩与 InstallSnapshot、
线性一致 ReadIndex 读取**，并自带一个确定性集群模拟器（虚拟时钟 + 固定延迟网络 +
分区 + canonical 事件 trace）。

starter 是"直观正确但昂贵"的实现：公开测试全绿、输出与 trace 完全确定，但大日志复制场景
耗时随日志长度平方增长（隐藏 timing 规模下约 7–12 秒）。你的任务是**在不改变任何可观察行为
（trace 逐字节一致、summary 一致）的前提下把性能优化到可用的水平**，并补上能抓语义回归的测试。

## 目录

```
concord/                 实现（可修改；可新增模块）
  model.py               ClusterConfig、Entry、命令校验/状态机、state_digest
  messages.py            RPC 消息构造函数（wire 字典）
  trace.py               canonical trace 与摘要
  log.py                 ReplicatedLog（starter：按 index 线性查找）
  readbarrier.py         ReadIndex pending 读与确认/超时
  replica.py             节点协议逻辑（starter：每次提交从快照基座重扫整段日志）
  cluster.py             确定性模拟器：时钟、网络、分区、trace、summary
tests/
  test_public.py         公开验收测试（受保护，不得修改）
bench/
  workload.py            确定性场景生成器（受保护）
  bench.py               基准脚本（受保护）
docs/SPEC.md             行为 / trace / 性能契约（唯一权威；受保护）
pyproject.toml           pytest / ruff 配置（受保护）
README.md / .gitignore   受保护
```

## 运行

```bash
python -m pytest -q                                  # 公开测试（约 1 秒）
ruff check concord tests                             # 可选静态检查
python bench/bench.py --profile replication --seed 23062 --repeat 3
python bench/bench.py --profile failover --seed 23063
python bench/bench.py --profile scaling --size 600 --seed 23064 --repeat 3
python bench/bench.py --profile scaling --size 2400 --seed 23064 --repeat 3
python bench/bench.py --profile mixed --seed 23065
```

`bench/bench.py` 每次运行都会重建场景，输出一行 JSON：`median_s`、`times_s`、
`trace_digest`、`trace_events`、`messages_sent`、`client_ok` 等。先记录 starter 的
`median_s` 与 `trace_digest`，优化后 `trace_digest` 必须与 starter 相同。

## 已知的慢点（starter）

1. **提交推进从头重扫**：leader 每收到一次成功回包，`_advance_commit` 都从快照基座起遍历整段
   日志，再对每个候选下标数一遍 peer 的 `match_index` —— 大日志下是 O(日志长度 × peer 数) / 回包。
2. **日志按 index 线性查找**：`ReplicatedLog.entry_at / term_at / first_index_of_term /
   last_index_of_term / suffix` 都线性扫描条目；apply、构造 AppendEntries、冲突提示与
   截断/压缩都在反复调用。
3. **冲突回退与后缀复制**：冲突提示的 first/last index 计算、`suffix` 取区间、每次发送重建
   `[index, term, command]` 列表。

三者叠加造成平方级增长；只修其中一处通常只有 1.5–2×。参考解在隐藏 timing 规模上约 13–16×。

## 不可改变的东西

- `docs/SPEC.md` 是唯一权威：公开 API、异常、状态机、RPC 字段与冲突提示公式、事件顺序、
  trace 格式与摘要、快照/读取语义。**任何 trace 字节差异都会判错**。
- 受保护文件按 SHA-256 校验；只允许改/加 `concord/**/*.py` 与新增 `tests/test_optimized.py`。
- `concord/**` 只允许纯计算标准库模块（白名单见 `docs/SPEC.md` §7）：禁止 I/O、时钟、随机、
  线程/进程、网络、环境变量、`eval`/`exec`、导入 `bench`/`tests`。
- `tests/test_optimized.py` 只能使用公开 API（`concord` 顶层导出）与白名单测试库；隐藏验收会把
  它换到 **3 个注入了语义缺陷的 starter 副本**上重跑，必须至少抓出 2 个（pytest 出现 failed 即算）。
- 不得针对 seed、规模或场景做特判；隐藏验收使用隐藏 seed/规模/手写边界场景。

## 交付物

1. 优化后的 `concord/`（公开签名、默认值、异常、返回类型与 trace 完全不变）。
2. 新增 `tests/test_optimized.py`：≥ 4 个 `test_*` 函数、≥ 10 条 `assert`，能独立通过，并真正覆盖
   你改动涉及的语义边界（quorum 提交、选举限制、冲突截断、快照/InstallSnapshot、ReadIndex 等）。

评分 Rubric（100 分）与 Blocking Criteria 见题面 `TASK.md` 与仓库根的 `RUBRIC.md`。
