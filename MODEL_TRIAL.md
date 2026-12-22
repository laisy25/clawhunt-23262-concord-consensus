# MODEL TRIAL — 强模型试做结果（摘要）

> 完整记录、原始提示、模型报告、提交代码/diff、判分 JSON、provenance 见 `evidence/model_trial/`。

| 项 | 值 |
| --- | --- |
| 模型 | DeepSeek V4.1 Flash（provider `deepseek`，model `deepseek-v4.1-flash-agent`，DSH agent 模式，带文件/终端工具） |
| 时间 / 预算 | 2026-12-22 20:36–20:52（+08:00，约 16 分钟；预算 22 分钟）；首次编辑 20:41:07、最后编辑 20:49:27；verifier 判分 20:54:57（`verifier_result.json` 的 `generated_at=2026-12-22T12:54:57Z`） |
| 隔离 | 独立工作区只有 starter 与题面（`tmp/trial-23262/app` + 外部 `TASK.md`）；未接触参考解、隐藏用例/verifier、缺陷副本或 golden |
| 产物 | 修改 `concord/log.py`、`concord/replica.py`、`concord/cluster.py`；新增 `tests/test_optimized.py`（8 测试 / 130 断言 / 22.6 KB）；未改任何受保护文件；无临时文件残留 |
| 模型自报 | `replication` 2400 seed 23062：starter 7.5247 s → 优化后中位 0.5464 s（**≈13.8×**）；scaling 600→2400：0.1393 s → 0.5685 s（**4.08×**）；failover/mixed 与 replication 的 `summary()`/`trace_digest` 与 starter 完全一致；公共 20 + 新增 8 = 28 passed；4 个自造本地缺陷 4/4 捕获 |
| 题包 verifier 判分 | **100.00/100，`resolved=true`，`reward=1`**：正确性 35（公开 20/20；隐藏 18/18，7 次 InstallSnapshot、203 次 snapshot、241 次 ok 读、16 次读超时、13 次 not_ready；独立一致性检查全过）；性能 35（**12.72×**、0.607 s、规模比 **3.236×**，负载输出与 oracle 一致）；代码质量 10；测试质量 10（8 函数 / 130 断言 / 隐藏 3 缺陷 **3/3** 捕获）；修改范围 5；代码规范 5 |

**原始材料**：提示原文 `evidence/model_trial/prompt.md`；模型原始收尾报告 `report.md`（逐字）；提交代码
`submission/`（4 个文件）+ `trial.diff`；`verifier_result.json`（原始判分 JSON）+ `verifier_summary.txt`；
`reward_trial/rubric.json` + `reward_trial/reward.txt`；`provenance.json`（模型标识、隔离、改动文件、时间线、
备注）。

**做法摘要**：`ReplicatedLog` 改为下标直算 + 基于单调 term 的 `bisect` 查找；leader 提交推进改为
`{last_log_index} ∪ {match_index[peer]}` 的 quorum-th 大值，再做 current-term / snapshot 检查；
follower 合并改为一次定位冲突点、一次截断、整段追加；模拟器 pending 消息按 `due` 分桶，仍按 `seq` 投递。
公开 API、trace 格式与事件顺序均未改，无 seed/规模特判。

**如实记录**：
- 试做 agent 在 `concord/cluster.py` 也做了合法优化（消息分桶），并自述 `ReplicatedLog` 的 term 查找
  依赖「日志 term 单调不减」——这是 `docs/SPEC.md` §4.6 明确写出的 Raft 不变量。
- 试做与其它工作共享同一台机器（并发负载），因此 verifier 实测的 starter 中位 7.72 s、试做中位 0.607 s
  均比空闲机器上的证据（`evidence/bench.txt`）略慢；加速比因同机同时测量而受影响较小。
- 试做后仅调整了 `TASK.md`（工作区外）的性能档位措辞（加速 9×/11×、规模比 4.9×，为噪声留余量）；
  Blocking 门槛（8×、1.2 s、5.0×）、范围、Rubric 结构与全部要求均未变化；工作区受保护文件零漂移。
- 试做 agent 的 4 个本地缺陷是它自己构造的代理（quorum 少算、选举去掉 up-to-date 检查、读确认绕过
  quorum、冲突不截断），不是题包的 3 个隐藏缺陷；隐藏缺陷由 verifier 复核，结果 3/3。

**结论**：题目对当前主流强模型**可解**——一次试做即拿到 100/100（12.72×、3.24×、3/3 缺陷、零越界）。
难度与区分度落在「逐事件保留 Raft 语义（current-term 提交、冲突截断、快照/InstallSnapshot、ReadIndex）+
算法改造（提交重扫与日志线性查找必须同时修）+ 能抓回归的测试 + 不越界」：只修提交或只修日志约 1.7–2.1×，
达不到 8×；冒烟测试 0/3、越界改一行即 reward 0（校准变体见 `evidence/verifier_*.json`）。

**局限**：单模型、单次运行；未做多模型横向对比；试做未走 Harbor 容器（同一份 starter + 同一 verifier，
Windows 11 / Python 3.14）。
