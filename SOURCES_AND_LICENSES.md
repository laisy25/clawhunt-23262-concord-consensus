# SOURCES AND LICENSES — CONCORD 题包

## 一、来源：全部原创、全部合成

| 交付物 | 来源 | 说明 |
| --- | --- | --- |
| 题目领域与 4 条验收 | ClawHunt #23262 任务原文（平台 API 实测） | 客户代发 B6 Frontier Code「Performance Optimization·共识算法库·专家」；`GET /api/v1/problems/23262` |
| CONCORD 协议设计、`docs/SPEC.md` | 原创 | Raft 风格共识的独立实现与确定性模拟器；不复制任何现有 Raft 库代码 |
| starter 实现（`concord/*.py`） | 原创 | 为本题新写的"直观正确但昂贵"基线（线性日志查找 + 从头重算提交） |
| 参考解 | 原创 | 同一 starter 的内部算法优化（O(1) 下标/term 索引 + quorum-th match 提交），trace 逐字节一致 |
| 公开测试（20 项）与隐藏场景（12 手写 + 6 随机） | 原创 | 手写边界场景 + 固定 seed 生成的随机场景；无真实业务数据 |
| 命令、工作负载、trace | 原创、合成 | 命令仅 `SET/ADD/DEL` 字符串；工作负载为确定性生成器；`bench/` 公开 seed 23062–23065，隐藏 seed 923062 等 |
| 缺陷副本（3 个）与校准变体 | 原创 | 对 starter 的单点最小改动；见 `scripts/make_manifest.py` 与 `scripts/make_calibration.py` |
| 强模型试做 | DeepSeek V4.1 Flash 隔离试做 | 试做仅见 starter + 题面；记录见 `evidence/model_trial/` |
| 证据、文档、脚本 | 原创 | 由 `scripts/run_local_check.py` 等一键重建 |

**无第三方素材**：没有引入任何第三方代码、数据、图片、字体、语料或商业素材；没有复制其他
`clawhunt-*` 交付的实质内容。`python identify.py --check` 对同级交付逐文件哈希比对，结果为
`0 substantive`（见 `evidence/identify_check.txt`）。

**AI 参与说明**：题目、starter、参考解、隐藏验收、文档与强模型试做由 AI agent（DeepSeek）
在人工设定的验收口径下撰写/运行；参考解与试做均为独立运行记录，可从本仓库复跑。

## 二、合规声明（客户「权利与合规」）

- **无真实生产数据**：所有命令、key/value、日志、trace 均为合成的确定性测试数据；不包含任何真实
  用户、业务、交易或监控数据。
- **无有效凭证**：仓库不含 API key、token、密码、证书、私钥或账号信息；无网络凭据。
- **无个人隐私**：无姓名、邮箱、手机号、地址、设备标识等 PII。
- **无无权对外交付的第三方内容**：除 Python 标准库与开发期工具（pytest/ruff，仅测试/自检用）外无
  第三方依赖；未嵌入任何第三方代码或数据。
- **授权覆盖 AI 模型训练与评测并允许改写加工**：代码 MIT、文档 CC BY 4.0、合成数据/场景 CC0；
  三者均允许复制、修改、再分发与用于模型训练/评测（详见 `LICENSE`、`LICENSE-DOCS.md`）。
- **可追溯**：git 仓库 + tag `v1.0` + `SHA256SUMS`（根文件哈希）+ `evidence/MANIFEST.sha256`
  （证据文件哈希）+ `identify.py` 内容指纹。

## 三、许可证

| 对象 | 许可证 | 文件 |
| --- | --- | --- |
| 代码（`concord/`、`bench/`、`tests/`、`scripts/`、`harbor/tests/` 等） | MIT | `LICENSE` |
| 文档（`README.md`、`TASK.md`、`RUBRIC.md`、`BLOCKING_CRITERIA.md`、`SOURCES_AND_LICENSES.md`、`MODEL_TRIAL.md`、`docs/SPEC.md`、`harbor/instruction.md`） | CC BY 4.0 | `LICENSE-DOCS.md` |
| 合成工作负载、场景与 trace 数据 | CC0 1.0（公共领域贡献） | 声明见 `LICENSE-DOCS.md` 末节 |

## 四、运行/环境来源

- 运行期：Python ≥ 3.10（参考 3.14.0），`concord` 零第三方依赖（仅标准库）。
- 开发/验收期：`pytest==9.2.0`、`ruff==0.17.6`（`harbor/environment/Dockerfile` 固定版本；
  本机 Windows 11 / Python 3.14.0 实测）。
- Harbor 1.4 题包：`harbor/task.toml`、`harbor/environment/`、`harbor/solution/`、`harbor/tests/`。
- **未实跑项（如实）**：本机没有 Docker，`harbor run` 容器内实跑未执行；Harbor 配置按 schema 1.4
  编写，本地用同一 `run_verifier.py` 与 starter 副本做等价验证（`evidence/verifier_*.json`）。
  `tests/test.sh` 为容器入口，未在 Docker 内执行。
- **强模型试做**：单模型（DeepSeek V4.1 Flash）、单次运行；未做多模型横向对比。

## 五、可复跑

```bash
python -m pytest -q                                  # 包级验收（约 10 s）
python scripts/run_local_check.py --with-baseline --with-calibration   # 重建 evidence（约 6 分钟）
python identify.py --check                           # 跨交付去重
python harbor/tests/verifier/run_verifier.py --submission <workspace> --out <rubric.json> --reward-dir <dir>
```
