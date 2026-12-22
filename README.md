# ClawHunt #23262 · CONCORD 共识算法库 · Performance Optimization（专家）题包

> 客户代发「数据采集试点」B6 Frontier Code 高难代码题。一单交一件：**一道完整的题**（任务 / 环境 / 参考解 / Rubric / Blocking Criteria / 强模型试做 / 来源授权），不是业务系统。
>
> 说明：任务标题中的 `#14249` 是客户原始需求编号；ClawHunt 平台任务号为 **#23262**（API 路径、交付编号与本文档均用 23262）。

**一句话选题**：优化自研确定性 Raft 风格共识库 **CONCORD**（leader 选举、日志复制与冲突截断、多数派提交、快照/InstallSnapshot、线性一致 ReadIndex + 确定性集群模拟器）——把"每次提交从快照基座重扫整段日志 × 逐 peer 计数"和"日志按 index/term 线性查找"的平方级热点改成 O(1) 下标/term 索引与 quorum-th match 提交，在 **canonical trace 逐字节不变**的前提下把大日志复制从 ~8 s 压到 ~0.6 s（加速 12–19×，门槛 8×、规模比 3.2–4.0×），并补齐能抓住 3 类语义缺陷的回归测试；交付 Harbor 1.4 题包、100 分可执行 Rubric、4 条 Blocking Criteria、12 手写 + 6 随机隐藏场景、3 个注入缺陷与强模型试做判分。

- **交付仓库**：https://github.com/laisy25/clawhunt-23262-concord-consensus （public；代码 MIT + 文档 CC BY 4.0 + 合成数据 CC0）
- **交付形式**：一道完整的「共识算法库 · Performance Optimization · 专家」题（Harbor 格式），不是业务系统
- **交付状态**：已实做并本地验证；中标后 24 小时内可验收（含 1 轮免费小改）
- **相关作品**（同系列 B6 高难题包）：`clawhunt-23240-vellum-renderer`（渲染引擎优化）、`clawhunt-23266-eddy-stream`（流处理引擎优化）、`clawhunt-23220-ember-autodiff`（自动微分框架优化）、`clawhunt-23100-kestrel-generators`（虚拟机/运行时）、`clawhunt-22908-lumen-interpreter`（解释器优化）
- **来源授权**：全原创、全合成；无第三方代码/数据/素材、无真实数据/凭证/隐私；`identify.py --check` 与同级交付逐文件哈希比对 0 实质重复（`evidence/identify_check.txt`）

## 一、验收对照（客户 4 条）

| 验收原文 | 交付物 | 可执行证据 |
| --- | --- | --- |
| 1. 一道完整的「共识算法库·Performance Optimization」题：任务、环境、参考解、Rubric、Blocking Criteria 齐全 | `TASK.md`/`harbor/instruction.md`（任务）；`harbor/environment/`（Dockerfile + starter 慢基线 + `docs/SPEC.md` 权威契约 + 20 公开测试 + `bench/` 确定性负载）；`harbor/solution/`（优化 `concord/log.py`、`concord/replica.py`、13 项回归测试、`solve.sh`）；`RUBRIC.md`；`BLOCKING_CRITERIA.md`；`harbor/tests/`（`test.sh` + 隐藏 verifier） | 包级测试 `test_four_parts_present`、`test_harbor_task_definition`、`test_reference_runs_and_matches_starter`；参考解 **100.00/100、resolved=true**（`evidence/verifier_reference.json`），未修改 starter **55.00/100、reward=0**（`evidence/verifier_baseline.json`）；参考解 `evidence/tests.txt` **33 passed**（20 公开 + 13 回归）；18/18 隐藏场景 trace 摘要与最终状态完全一致 |
| 2. Rubric 准确可执行，覆盖代码质量、测试质量、修改范围、代码规范 | `RUBRIC.md` 6 维 100 分：正确性 35 / 性能 35 / **代码质量 10** / **测试质量 10** / **修改范围 5** / **代码规范 5**；每维写明执行函数、规则、阈值；`harbor/tests/verifier/` 的 `scope_check.py`、`quality_check.py`、`style_check.py`、`scenario_runner.py`、`run_verifier.py`、`faults/` 全部可执行 | `test_rubric_and_blocking`、`test_calibration_variants`；`evidence/mutants.txt`：参考测试对 3 个隐藏缺陷 **3/3 捕获**；校准变体：越界 95 / 弱测试 94 / 语义缺陷 26 均 `reward=0`（`evidence/verifier_*.json`） |
| 3. 附至少一个主流强模型试做结果（输出与判分） | `MODEL_TRIAL.md`、`evidence/model_trial/`（提示原文、试做报告、提交代码/diff、判分 JSON、provenance、reward） | DeepSeek V4.1 Flash（`deepseek-v4.1-flash-agent`）隔离试做约 16 分钟：改 `concord/log.py`、`replica.py`、`cluster.py`，新增 `tests/test_optimized.py`（8 测试 / 130 断言）；verifier 判分 **100.00/100、resolved=true、reward=1**（12.72×、0.607 s、规模比 3.236×、3/3 缺陷、零越界）；`test_model_trial_artifacts_and_scores` |
| 4. 附来源与授权说明 | `SOURCES_AND_LICENSES.md`、`LICENSE`（MIT）、`LICENSE-DOCS.md`（CC BY 4.0 + 合成数据 CC0）、`identify.py`、`evidence/identify*.txt` | `test_sources_license_and_originality`、`test_checksums_cover_deliverables`；全原创、全合成、无真实数据/凭证/隐私/第三方素材；MIT + CC BY 4.0 + CC0 明确覆盖 AI 训练/评测/改写；`identify.py --check` 0 实质重复 |

## 二、结果一览

| 对象 | 正确性/35 | 性能/35 | 质量/10 | 测试/10 | 范围/5 | 规范/5 | 总分 | Blocking | reward |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 参考解（`harbor/solution/`） | 35 | 35（12–19×、0.41–0.66 s、3.2–4.0×） | 10 | 10（13 测试 / 78 断言 / 3-3） | 5 | 5 | **100.00** | 全过 | **1** |
| 未修改 starter | 35 | 0（0.98×、8.23 s、12.3×） | 10 | 0（无回归测试） | 5 | 5 | **55.00** | BC-2/BC-3 ❌ | 0 |
| 参考解 + 越界改 `README.md` 一行 | 35 | 35 | 10 | 10 | 0 | 5 | **95.00** | BC-4 ❌ | 0 |
| 参考解 + 弱测试（3 冒烟测试、0 缺陷捕获） | 35 | 35 | 10 | 4 | 5 | 5 | **94.00** | BC-3 ❌ | 0 |
| starter + quorum 缺陷 + 参考测试 | 0 | 0 | 10 | 6 | 5 | 5 | **26.00** | BC-1/2/3 ❌ | 0 |
| 强模型试做（DeepSeek V4.1 Flash，约 16 分钟） | 35 | 35（12.72×、0.607 s、3.236×） | 10 | 10（8 测试 / 130 断言 / 3-3） | 5 | 5 | **100.00** | 全过 | **1** |

> 参考解 `evidence/tests.txt`：20 公开 + 13 回归 = **33 passed**；`evidence/golden_crosscheck.txt`：18/18 隐藏场景 + 2 个性能负载与 oracle **完全一致**；`evidence/mutants.txt`：参考测试对 3 个隐藏缺陷 **3/3 捕获**。所有数字可用 `python scripts/run_local_check.py --with-baseline --with-calibration` 复跑重建。计时为同一台 Windows 11 / Python 3.14 机器上的 wall-clock 中位数，随机器负载在所列区间内波动。

## 三、题目设计：难在哪

**CONCORD** 是一个确定性、纯 Python、单线程的 Raft 风格复制日志库 + 集群模拟器：5 个节点在虚拟时钟上跑
leader 选举（确定性超时 `hash(seed,node,term)`）、日志复制（`prev_log_index/term` 一致性检查、冲突提示
`conflict_index/conflict_term`、后缀截断）、多数派提交（current-term 规则 + `noop`）、自动快照与
`InstallSnapshot`、线性一致 `ReadIndex`（`ConfirmLeader` 多数派确认、`not_ready`、`timeout`、降级失败）。
每次运行产生 canonical JSON trace（`send/role/apply/snapshot/install/read/client/partition/heal`），
`summary()` 含 `trace_digest`、`final_states`、读/客户端结果；**trace 逐字节一致**是硬契约。

难点不在"写个 Raft"，而在**整套相互制约的共识语义必须逐事件保持**，同时把平方级开销真正降下来：

1. **提交推进**：starter 每次成功回包都从快照基座重扫整段日志并逐 peer 计数（O(长度×peer)/回包）；
   正确优化必须保持 current-term 规则（只能直接提交当前任期条目，旧任期条目随 noop 间接提交）、
   提交单调、快照基座与 `noop_index` 边界——等价于取 `{last_log_index} ∪ {match_index[peer]}` 的
   quorum-th 大值再校验 term/snapshot。
2. **日志查找**：starter 的 `entry_at / term_at / first_index_of_term / last_index_of_term / suffix`
   全部线性扫描；apply、构包、冲突提示、截断/压缩都在调用。改为下标直算 + term 首末索引/`bisect`。
3. **冲突合并**：一次定位冲突点、一次截断、整段追加；冲突提示公式（`prev` 越界/落后快照/term 不匹配/
   条目不连续）必须与 SPEC 逐条一致。
4. **快照与安装**：`snapshot_interval` 触发压缩、`state_digest` 落 trace、落后 follower 在
   `next_index <= snapshot_last_index` 时走 `InstallSnapshot`（含 stale/已提交边界的忽略规则），
   安装后 apply/read 语义与日志基座必须一致。
5. **ReadIndex**：`not_leader`/`not_ready`/`timeout`/`ok` 四种终结、`ConfirmLeader` 只发一次不重试、
   降级时 pending 读按 seq 顺序 `not_leader`、确认需多数派（含 leader 自身）——都必须在 trace 中逐字节复现。
6. **写能抓回归的测试**：隐藏 verifier 会把 `tests/test_optimized.py` 换到 3 个单缺陷 starter 副本上重跑
   （quorum 少算、投票忽略日志 up-to-date、读确认少算），至少抓 2 个，且只能走公开 API。

**反作弊与判分**：8 个受保护文件 SHA-256 锁定；只允许改/加 `concord/**/*.py` 与新增
`tests/test_optimized.py`；`concord/**` 导入白名单 + 禁 I/O/时钟/随机/进程/反射；隐藏 seed、
隐藏规模、12 手写 + 6 随机场景与 3 缺陷不随工作区下发；性能负载输出必须与 oracle 一致（防"少干活"）；
隐藏场景另做独立一致性检查（每 term 至多一个 leader、apply 重放与 `kv` 一致、快照摘要可重放、
`ok` 读值与当时状态一致、消息计数自洽）。

## 四、目录结构

```
clawhunt-23262/
├── README.md / TASK.md / RUBRIC.md / BLOCKING_CRITERIA.md / MODEL_TRIAL.md
├── SOURCES_AND_LICENSES.md / LICENSE / LICENSE-DOCS.md / .gitignore / .gitattributes / pytest.ini
├── identify.py                 内容指纹 + 跨交付去重（--check）
├── tests/test_package.py       包级验收测试（四部分/Manifest/Rubric/证据/试做/授权/校准）
├── scripts/
│   ├── run_local_check.py      一键重建 evidence/（tests/bench/golden/mutants/verifier/identify/checksums）
│   ├── make_golden_crosscheck.py  baseline 与参考解在 18 隐藏场景 + 2 性能负载上逐字段对拍
│   ├── make_mutants.py         参考测试 vs starter 与 3 个注入缺陷（3/3）
│   ├── make_calibration.py     越界 / 弱测试 / 语义缺陷 3 个校准变体
│   ├── make_manifest.py        重建受保护文件 manifest、oracle baseline 与 3 个缺陷副本
│   ├── score_trial.py          用隐藏 verifier 给强模型试做工作区判分并导出 diff/证据
│   └── common.py               脚本共用（隐藏窗口子进程、临时工作区、runner 调用）
├── evidence/                   原始输出与证据（INDEX.md + MANIFEST.sha256）
│   ├── tests.txt               参考解 20+13=33 passed + ruff + starter 20 passed
│   ├── bench.txt               参考解 vs starter（replication/scaling 600/2400/failover/mixed）
│   ├── golden_crosscheck.txt   18 隐藏场景 + 2 性能负载：oracle 与参考解完全一致
│   ├── mutants.txt             3 缺陷 → 参考测试 3/3 捕获
│   ├── verifier_{reference,baseline,scope_violation,weak_tests,semantic_fault}.json/.txt
│   ├── reward_*/reward.txt     reward 0/1 落盘
│   ├── identify.txt / identify_check.txt
│   └── model_trial/            prompt、report、submission、trial.diff、verifier_result、provenance、reward_trial
└── harbor/                     Harbor 1.4 题包（schema_version = "1.4"）
    ├── task.toml / instruction.md
    ├── environment/Dockerfile + workspace/   starter：concord/、docs/SPEC.md、tests/test_public.py、bench/、README、pyproject
    ├── solution/solve.sh + concord/（优化 log.py/replica.py）+ tests/test_optimized.py
    └── tests/test.sh + verifier/
        ├── run_verifier.py / scenario_runner.py / hidden_cases.py / hidden_spec.py
        ├── scope_check.py / quality_check.py / style_check.py / manifest.json
        ├── baseline/concord/（oracle）与 faults/（3 个单缺陷副本）
```

## 五、复跑

```bash
# 0) 包级验收（四部分/Harbor/Manifest/Rubric/证据/试做/授权/校准；约 10–20 s）
python -m pytest -q

# 1) 一键重建证据（参考解 tests/bench/golden/mutants/verifier + identify/checksums；约 2 分钟）
python scripts/run_local_check.py
#    追加 starter verifier 与 3 个校准变体（约 +4 分钟）
python scripts/run_local_check.py --with-baseline --with-calibration

# 2) 单独看参考解（在临时副本里）
cp -r harbor/environment/workspace /tmp/concord-ref && cp harbor/solution/concord/*.py /tmp/concord-ref/concord/ \
  && cp harbor/solution/tests/test_optimized.py /tmp/concord-ref/tests/
cd /tmp/concord-ref && python -m pytest -q            # 33 passed
python bench/bench.py --profile replication --seed 23062 --repeat 3

# 3) 隐藏 verifier（对任意工作区副本；与 Harbor 中 tests/test.sh 同一入口）
python harbor/tests/verifier/run_verifier.py --submission /tmp/concord-ref \
  --out /tmp/rubric.json --reward-dir /tmp/reward

# 4) Harbor（需 Docker；本机未实跑，见下）
harbor run -p harbor -a oracle        # 参考解应 reward=1
harbor run -p harbor -a <agent> -m <model>
```

依赖：Python ≥3.10、pytest、ruff（可选，自检用）；运行期零第三方依赖。Harbor 环境为
`python:3.12-slim` + `pytest==9.2.0` + `ruff==0.17.6`，`environment.network_mode = "no-network"`，
`workdir = "/app"`。

### 验收方一步判定（4 条验收各一条命令 + 期望输出）

| 验收 | 一步命令 | 期望输出（本机实测） |
| --- | --- | --- |
| 1. 完整题（任务/环境/参考解/Rubric/Blocking） | `python -m pytest -q` | `9 passed`（`tests/test_package.py`）；`evidence/verifier_reference.json`：`rubric_score=100.0`、`resolved=true`、`reward=1` |
| 2. Rubric 可执行（代码质量/测试质量/修改范围/代码规范） | `python scripts/run_local_check.py --with-baseline --with-calibration`（约 6 分钟） | 末尾：`tests.txt` 33 passed、`golden_crosscheck` all traces identical、`mutants` 3/3、`verifier reference` 100/100、`verifier baseline` 55/100、校准 95/94/26 均 reward 0 |
| 3. 强模型试做（输出+判分） | `python -m pytest -q -k "model_trial or trial"` | `passed`；`evidence/model_trial/verifier_summary.txt`：`score=100.0 resolved=True reward=1 ... speedup=12.718 ... faults=3/3`；原始输出/提示/报告/diff/provenance 均在 `evidence/model_trial/` |
| 4. 来源与授权 | `python identify.py --check` 与 `python -m pytest -q -k "sources or checksums"` | `identical-content matches: 0 (substantive: 0)`、`no substantive overlap`；`passed`；`SHA256SUMS` 全量校验 |

**版本锁定**：本仓库以 tag **`v1.0`** 标识本次交付（`git rev-parse v1.0` 得 commit hash；`SHA256SUMS`
为根文件 SHA-256 清单，`evidence/MANIFEST.sha256` 为 evidence 清单）。

## 六、Harbor 打包与未实跑项（如实）

- Harbor 1.4 题包结构齐全：`task.toml`（schema 1.4）、`instruction.md`、`environment/Dockerfile` +
  `workspace/`、`solution/solve.sh` + 参考解、`tests/test.sh` + `verifier/`。
- **未实跑**：本机没有 Docker，`harbor build/run` 容器内实跑与 `tests/test.sh` 容器入口未执行；本地以
  starter 副本 + 同一 `run_verifier.py` 做等价验证（参考解 100/100、starter 55/100、3 校准变体、
  强模型试做 100/100）。容器内唯一的额外依赖是 `pytest`/`ruff`（Dockerfile 已固定版本）。
- **口径对齐（Dockerfile 交付 ≠ 本机已构建）**：①交付的是可直接构建的 `Dockerfile` + Harbor 1.4 结构，
  不是容器构建产物或实跑日志。验收方在有 Docker 的机器上可执行：
  `docker build -t concord-23262 harbor/environment` 与 `harbor run -p harbor -a oracle`（期望 `reward=1`）；
  本机因无 Docker 守护进程未执行这两条命令，也没有容器内日志；等价验证用同一 `run_verifier.py`。
- **验收方独立复算（无 Docker）**：`python -m pytest -q` → `9 passed`；
  `python scripts/run_local_check.py --with-baseline --with-calibration` → 约 6 分钟后重建全部证据；
  `python harbor/tests/verifier/run_verifier.py --submission <starter 副本> --out r.json --reward-dir rd` →
  `TOTAL: 55.00/100 | resolved=False | reward=0`；对参考解副本 → `TOTAL: 100.00/100 | resolved=True | reward=1`。
- **强模型试做**：单模型（DeepSeek V4.1 Flash，`deepseek-v4.1-flash-agent`，DSH agent 模式）、单次运行、
  Windows/Python 3.14 本地环境；2026-12-22 约 20:36–20:52（+08:00），20:54:57 由 verifier 判分
  （`evidence/model_trial/verifier_result.json` 的 `generated_at=2026-12-22T12:54:57Z`）；未做多模型横向对比，
  未走 Harbor 容器。
- **授权与合规**：全原创、全合成；无真实生产数据/凭证/隐私/第三方素材；MIT + CC BY 4.0 + CC0 覆盖
  AI 训练、评测与改写加工（`SOURCES_AND_LICENSES.md`）。
