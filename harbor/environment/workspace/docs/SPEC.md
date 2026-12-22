# CONCORD — 行为、Trace 与性能契约（唯一权威）

本文档是本题的**唯一权威语义定义**。任何优化都必须让 `concord/` 的公开 API 返回值、
canonical trace（逐字节）、`summary()` 与 `docs/SPEC.md` 描述的语义**完全一致**；
隐藏验收会用未修改的 starter 作为 oracle 逐场景比对 trace 摘要与最终状态，任何差异都失败。
允许改变实现结构、内部数据结构与算法；不允许改变可观察行为。

> 版本：CONCORD 1.0.0 ｜ 运行期纯 Python 标准库、单线程、无网络、无文件/环境变量访问。

---

## 1. 公开 API

包名 `concord`，公开符号（`concord/__init__.py` 的 `__all__`）：

`Cluster`、`ClusterConfig`、`CommandError`、`ConfigError`、`NodeNotFoundError`、
`PartitionError`、`NOP_COMMAND`、`PROTOCOL_VERSION`、`Entry`、`ReplicatedLog`、
`Replica`、`Trace`、`apply_command`、`stable_hash`、`state_digest`、`validate_command`、`__version__`。

做题者新增的 `tests/test_optimized.py` **只能**通过公开 API（`import concord` /
`from concord import <公开符号>`）使用库，不得 import `concord.*` 内部模块或读取 trace
以外的内部属性。

### 1.1 `ClusterConfig`（frozen dataclass）

| 字段 | 默认 | 约束 |
| --- | --- | --- |
| `node_ids` | `("n1","n2","n3","n4","n5")` | 非空、唯一、非空字符串的 tuple/list；顺序用于 tie-break |
| `seed` | `1` | int |
| `election_timeout` | `(15, 30)` | `(low, high)` int，`1 <= low <= high` |
| `heartbeat_interval` | `10` | int `>= 1` |
| `max_entries_per_append` | `64` | int `>= 1` |
| `snapshot_interval` | `100` | int `>= 0`；`0` 关闭自动快照 |
| `latency` | `2` | int `>= 1`；固定单向消息延迟（tick） |
| `read_timeout` | `60` | int `>= 1`；ReadIndex 等待上限（tick） |

构造时即校验（`__post_init__` → `validate()`）；非法值抛 `ConfigError`（`ValueError` 子类）。
`Cluster(config)` 也会再校验一次，并创建所有节点（tick 0，全部 follower，term 0，空日志/空状态）。

### 1.2 `Cluster` 方法

| 方法 | 行为 |
| --- | --- |
| `Cluster(config)` | 校验配置并创建节点；`tick_value = 0`；初始全连通、无 trace 事件 |
| `tick() -> int` | 虚拟时钟 +1 并执行该 tick 的三阶段（见 §2）；返回新 tick |
| `run(ticks: int) -> int` | 连续调用 `tick()` `ticks` 次；返回当前 tick |
| `propose(node_id: str, command: str) -> dict` | 校验节点与命令；提交命令；返回 client result（见 §1.4） |
| `request_read(node_id: str, key: str) -> int` | 发起线性一致读；返回全局 read seq（从 1 递增）；`key` 必须为 str |
| `read_result(seq: int) -> dict \| None` | 已终结的读结果（副本）；未终结返回 `None` |
| `leader() -> str \| None` | 返回 `role == "leader"` 中 `term` 最大者；同 term 取 `node_ids` 中靠前者；无则 `None` |
| `state(node_id: str) -> dict` | 该节点可观察状态快照（见 §1.3） |
| `partition(groups)` | 把网络切成若干互不相通的组；`groups` 必须把 `node_ids` 覆盖且仅覆盖一次、每组非空；否则 `PartitionError` |
| `heal()` | 恢复全连通；每次调用都发一条 `heal` trace 事件（即使本来未分区） |
| `trace_lines() -> list[str]` | 所有 canonical trace 行的副本（发送顺序） |
| `trace_digest() -> str` | trace 的 SHA-256（见 §3.2） |
| `summary() -> dict` | 场景终态摘要（见 §1.5） |

未知节点：`propose` / `request_read` / `state` 抛 `NodeNotFoundError`。
命令非法：`propose` 抛 `CommandError`（不产生 trace 事件、不计入 `client_results`）。
`partition` 的组会被规范化：组内按 `node_ids` 顺序、组间按首元素在 `node_ids` 中的顺序。

### 1.3 `state(node_id)` 字段

`node, role ("follower"|"candidate"|"leader"), term, leader, voted_for, commit_index,
last_applied, last_log_index, last_log_term, snapshot_index, snapshot_term, kv`。
`kv` 是当前已应用状态机的副本。

### 1.4 客户端结果与命令

命令是**单空格分隔**的 token 串（不得含空 token），仅支持：

| 命令 | 语义（`apply_command(kv, cmd)` 原地修改 `kv` 并返回结果） |
| --- | --- |
| `SET k v` | `kv[k] = v`（字符串）；返回旧值或 `None` |
| `ADD k n` | `n` 为 int；旧值非 int 视为 `0`；`kv[k] = old + n`；返回新值 |
| `DEL k` | 删除并返回旧值或 `None` |
| `NOP` | 保留命令，仅由 leader 在当选时追加；客户端提交 `NOP` 抛 `CommandError`；`kv` 不变，返回 `None` |

`propose(node, cmd)` 返回并记录到 `client_results` 的字典：

- leader 接受：`{"tick", "node", "command", "ok": true, "index", "term"}`（`index = 追加后的日志下标`，`term = 当前任期`）。
- 非 leader：`{"tick", "node", "command", "ok": false, "error": "not_leader", "leader": <leader_id 或 null>}`。
- 非法命令/节点直接抛异常，不产生事件。

### 1.5 `summary()` 字段

```
config, ticks, trace_digest, trace_events, messages_sent, messages_delivered,
messages_dropped, client_results, read_results, pending_reads, final_states
```

- `trace_events = len(trace_lines())`；`trace_digest` 见 §3.2。
- `messages_sent`：所有 `_send` 次数（含被分区丢弃的）；`messages_dropped`：发送时不可达的次数
  （trace 中 `due: null`）；`messages_delivered`：实际投递次数。
- `client_results`：按调用顺序的 `propose` 结果。
- `read_results`：所有已终结读结果，按 `seq` 升序。
- `pending_reads`：场景结束时仍未终结的读，按 `seq` 升序；每项
  `{"seq","node","key","read_index","request_tick","confirmed"}`。
- `final_states`：`{node_id: state(node_id)}`，按 `node_ids` 顺序。

---

## 2. 时间、网络与事件顺序

- 时间单位是整数 tick。初始 `tick = 0`；调用 `tick()` 后 `tick = 1, 2, ...`。
- **网络**：`latency` 固定。`_send(src, dst, msg)` 在 `tick` 时：
  1. 分配全局 `seq`（从 1 递增，**即使丢弃也占用 seq**）；
  2. 若 `src`、`dst` 当前在同一分区组则 `due = tick + latency`，否则 `due = null`；
  3. 发 `send` trace 事件；`due != null` 时入待投递队列，否则丢弃计数。
- **每 tick 三阶段**（顺序固定）：
  1. **投递**：投递 `due == tick` 的消息，按 `seq` 升序，逐条调用目标节点 `on_message(tick, src, msg)`。
     投递期间产生的新消息 `due >= tick + 1`，不会在同一 tick 内级联。
  2. **计时器**：按 `node_ids` 顺序逐节点：leader 先检查读超时（`tick - request_tick >= read_timeout`
     的 pending read 依次以 `timeout` 终结），再在 `tick >= heartbeat_deadline` 时把
     `heartbeat_deadline` 设为 `tick + heartbeat_interval` 并向每个 peer（`node_ids` 顺序）发一次
     `_send_append`；非 leader 在 `tick >= election_deadline` 时发起选举。
  3. **调用方操作**：驱动脚本在本阶段调用 `propose` / `request_read` / `partition` / `heal`。
- 选举超时：`timeout(node, term) = low + stable_hash(seed, node, term) % (high - low + 1)`。
  初始 `election_deadline = 0 + timeout(node, 0)`。
- 每次收到当前任期 leader 的合法 `AppendEntries` / `InstallSnapshot` / `ConfirmLeader`（`term >= current_term`），
  follower 把 `election_deadline` 重置为 `tick + timeout(node, current_term)`；投给候选人也重置。
- `leader()` 可能同时看到旧 term 的孤立 leader 与新 term 的新 leader，返回 term 更高者。

---

## 3. Trace 契约

### 3.1 事件与字段

每行是一条 compact JSON（`sort_keys=True, separators=(",", ":"), ensure_ascii=False`，无多余空格），
`ev` 字段标识类型。事件在发生的时刻立即追加；顺序即下文与 §4 描述的处理顺序。

| `ev` | 字段 | 何时发出 |
| --- | --- | --- |
| `send` | `tick, seq, src, dst, due, msg` | 每次 `_send`（`msg` 为完整 RPC 字典，`due` 为 int 或 null） |
| `role` | `tick, node, role, term, leader` | `(role, term, leader)` 三元组发生变化时（含 leader 字段变化）；初始状态不发出 |
| `apply` | `tick, node, index, term, command, result` | 应用一条日志（含 `NOP`）后 |
| `snapshot` | `tick, node, last_index, last_term, state_digest` | 自动快照压缩后 |
| `install` | `tick, node, last_index, last_term, state_digest` | follower 安装快照后 |
| `read` | `tick, node, seq, key, status, leader`（`ok` 另有 `value, read_index`；`timeout` 另有 `read_index`） | 读终结时 |
| `client` | `tick, node, command, ok`（成功另有 `index, term`；失败另有 `error, leader`） | 每次 `propose` |
| `partition` | `tick, groups`（规范化后的组列表） | 每次 `partition` |
| `heal` | `tick` | 每次 `heal` |

读状态：`ok`（`leader = 本节点`，带 `value` 与 `read_index`）、`not_leader`（`leader = 当前已知 leader`）、
`not_ready`（`leader = 本节点`）、`timeout`（`leader = 本节点`，带 `read_index`）。
`read` 事件与 `read_result(seq)` 返回的字典同构（`read_result` 的字典不含 `ev`）。

### 3.2 摘要

```
trace_digest = sha256( "\n".join(trace_lines) + ("\n" if trace_lines else "") ).hexdigest()
```

`summary()` 是可 JSON 序列化的字典；隐藏验收用 canonical JSON（`sort_keys=True`、compact）逐字段比对
oracle 与提交的 `summary()`。`trace_digest` 与 `final_states` 必须完全相等。

---

## 4. 协议语义（逐事件）

节点持久态：`current_term, voted_for, log, snapshot_last_index, snapshot_last_term, snapshot_state`；
易失态：`role, leader_id, commit_index, last_applied, kv, election_deadline, heartbeat_deadline,
next_index, match_index, votes, noop_index, pending_reads`。

`quorum = (len(peers) + 1) // 2 + 1`（含本节点；5 节点为 3，3 节点为 2）。
`majority` 的判定永远按**集群节点总数**，不随分区变化。

### 4.1 计时器与角色迁移

- **发起选举**：`term += 1`；`role = candidate`；`voted_for = self`；`leader = None`；`votes = {self}`；
  `heartbeat_deadline = 0`；`election_deadline = tick + timeout`；发 `role` 事件；向每个 peer 发 `RequestVote`。
- **当选 leader**：`role = leader`；`leader = self`；`next_index[peer] = last_index + 1`；
  `match_index[peer] = 0`；`noop_index = last_index + 1`；`heartbeat_deadline = tick + heartbeat_interval`；
  发 `role` 事件；追加 `Entry(noop_index, current_term, "NOP")`；向每个 peer 发一次 `_send_append`。
- **`_step_down(tick, new_term, leader_id)`**（由更高 term 消息、同 term 的另一 leader 消息等触发）：
  若 `new_term > current_term` 则 `current_term = new_term` 且 `voted_for = None`；
  `role = follower`；`leader = leader_id`；`heartbeat_deadline = 0`；
  `election_deadline = tick + timeout`；清空 `votes/next_index/match_index`；发 `role` 事件；
  若降级前是 leader，则把 pending reads 按 `seq` 顺序以 `not_leader`（`leader = leader_id`）终结（发 `read` 事件）。
  注意事件顺序：**先 `role` 事件，再读失败事件**。

### 4.2 `RequestVote`

处理（收到 `(term, candidate, last_log_index, last_log_term)`）：

1. `term > current_term` → `_step_down(tick, term, None)`；然后按 `term == current_term` 继续。
2. `term < current_term` → 回 `RequestVoteReply(current_term, false)`，不改任何计时器。
3. 否则判断：
   - `up_to_date = (cand_last_term > my_last_term) or (cand_last_term == my_last_term and cand_last_index >= my_last_index)`；
   - `can_vote = (voted_for in (None, candidate)) and (leader_id in (None, candidate))`；
   - `granted = up_to_date and can_vote`；若 `granted`：`voted_for = candidate`，`election_deadline = tick + timeout`；
   - 回 `RequestVoteReply(current_term, granted)`（`term` 为处理后的当前 term）。

收到 `RequestVoteReply(term, vote_granted)`：`term > current_term` → `_step_down(tick, term, None)` 并返回；
否则仅当 `role == candidate and term == current_term and vote_granted` 时把 `src` 加入 `votes`，
`len(votes) >= quorum` 时当选 leader（§4.1）。

### 4.3 `AppendEntries`（follower 侧）

收到 `(term, leader, prev_log_index, prev_log_term, entries, leader_commit)`：

1. `term < current_term` → `_reply_append(tick, src, success=False)`（`term=current_term`，其余 0），重置计时器**不**发生。
2. 否则：`term > current_term` → `_step_down(tick, term, leader)`；`term == current_term` 且
   `role != follower` → `_step_down(tick, term, leader)`；`role == follower` 且 `leader_id != leader` →
   更新 `leader_id` 并发 `role` 事件（若三元组变化）。然后 `election_deadline = tick + timeout`。
3. 前置检查：
   - `prev > last_index` → 拒绝：`conflict_index = last_index + 1, conflict_term = 0`；
   - `prev < snapshot_last_index` → 拒绝：`conflict_index = snapshot_last_index + 1, conflict_term = 0`；
   - `prev == snapshot_last_index` → 实际 term 取 `snapshot_last_term`；`prev == 0` → 实际 term 取 `0`；
     否则取日志中 `prev` 的 term；
   - 实际 term != `prev_log_term` 时拒绝：
     - `prev == snapshot_last_index`：`conflict_index = snapshot_last_index + 1, conflict_term = snapshot_last_term`；
     - `prev == 0`：`conflict_index = 1, conflict_term = 0`；
     - 否则：`conflict_term = 该处实际 term`，`conflict_index = 该 term 在本地日志中的首个下标`
       （若该 term 只存在于快照基座，则为 `snapshot_last_index`）。
4. 条目必须与 `prev_log_index` 连续：`entries[k][0] == prev + 1 + k`；否则先拒绝
   （`conflict_index = last_index + 1, conflict_term = 0`，不应用任何条目）。
5. 合并条目（按消息顺序）：下标 `<= snapshot_last_index` 的条目忽略；下标 `<= last_index` 时，
   若本地该下标 term 与消息不同：从该下标截断（含）后追加；若 term 相同：保留本地条目（不比较命令）；
   下标 `> last_index`：直接追加（必须连续）。`match_index = prev + len(entries)`。
6. 提交推进：`new_commit = min(leader_commit, 合并后的 last_index)`；
   若 `new_commit > commit_index`：`commit_index = new_commit` 并应用（§4.7）。
7. 回 `AppendEntriesReply(term=current_term, success=True, match_index=match_index)`。
   成功路径事件顺序：`apply` / `snapshot` 事件 → `send` 回复；拒绝路径只发回复。
8. 回包发给 `src`。

### 4.4 `AppendEntriesReply`（leader 侧）

收到 `(term, success, match_index, conflict_index, conflict_term)`：

1. `term > current_term` → `_step_down(tick, term, None)` 并返回。
2. 若 `role != leader` 或 `term != current_term` → 忽略。
3. `success == True`：
   - 若 `match_index > match_index[peer]`：更新 `match_index[peer] = match_index`，
     `next_index[peer] = max(next_index[peer], match_index + 1)`，推进提交（§4.6）；
   - 若本次 match 确实前进且 `next_index[peer] <= last_log_index`：立即再发一次 `_send_append(peer)`（追赶）。
4. `success == False`：按冲突提示回退并立即重试：
   - 若 `conflict_term != 0`：在 leader 日志（含快照基座：若 `snapshot_last_term == conflict_term` 则基座下标也算）
     找 `conflict_term` 的最后下标 `L`；`L` 存在 → `next_index = L + 1`，否则 `next_index = conflict_index`；
   - 否则 `next_index = conflict_index`；
   - `next_index = max(1, min(next_index, last_log_index + 1))`；发 `_send_append(peer)`。

### 4.5 `_send_append` 与复制

`nxt = next_index.get(peer, 1)`；`snap = snapshot_last_index`：

- 若 `nxt <= snap`：发 `InstallSnapshot(term, leader, snap, snapshot_last_term, state=dict(snapshot_state), state_digest=state_digest(state))`。
- 否则：`prev = nxt - 1`；`prev_term`：`prev == 0 → 0`；`prev == snap → snapshot_last_term`；否则日志 `prev` 的 term。
  `end = min(last_log_index, nxt + max_entries_per_append - 1)`；若 `nxt <= last_log_index`，
  `entries = [[index, term, command], ...]`（日志 `nxt..end`，按序），否则 `entries = []`。
  发 `AppendEntries(term, leader, prev, prev_term, entries, commit_index)`。
- **心跳**就是对本节点每个 peer 调一次 `_send_append`（若 `next_index` 落后则顺带补条目）。
- 新 leader 当选后第一次复制、`propose` 追加后、成功回包后的追赶、拒绝后的重试都调用 `_send_append`。

### 4.6 leader 提交推进

定义：对 `i > commit_index` 且 `i` 在日志中，若 `entry(i).term == current_term` 且
「leader 自身 + `match_index[peer] >= i` 的 peer 数」`>= quorum`，则 `i` 是候选；
`new_commit = max(commit_index, 所有候选 i)`。若 `new_commit > commit_index`：
`commit_index = new_commit` 并应用（§4.7）。

等价表述（日志 term 单调不减、当前任期条目从 `noop_index` 起连续到末尾）：
`q = 把 {match_index[peer]} ∪ {last_log_index} 降序排列后的第 quorum 个值`；
若 `q > commit_index`、`q > snapshot_last_index` 且 `entry(q).term == current_term`，则 `commit_index = q`。
实现必须与上述**定义**逐事件等价（提交发生的 tick 与提交值都不允许变化）。

### 4.7 应用与快照

- 应用：`while last_applied < commit_index: index = last_applied + 1; entry = log[index]; result = apply_command(kv, entry.command); last_applied = index; 发 apply 事件`。
- 快照：若 `snapshot_interval > 0` 且 `last_applied - snapshot_last_index >= snapshot_interval`：
  `state = dict(kv)`；`snapshot_last_index = last_applied`；`snapshot_last_term = entry.term`；
  `snapshot_state = state`；日志压缩到 `last_applied`（丢弃 `<= last_applied` 的条目、基座移到 `last_applied`）；
  发 `snapshot(tick, node, last_index, last_term, state_digest(state))`。
- 每轮应用结束后（含未应用任何条目时）解析 pending reads（§4.9）。

### 4.8 `InstallSnapshot`

follower 收到 `(term, leader, last_included_index, last_included_term, state, state_digest)`：

1. `term < current_term` → 回 `InstallSnapshotReply(current_term, success=False, match_index=0)`，不重置计时器。
2. 否则按 §4.3 第 2 步做 term/leader/role 迁移并重置 `election_deadline`。
3. `included = last_included_index`：
   - `included <= snapshot_last_index`：忽略，`match = snapshot_last_index`；
   - `elif included <= commit_index`：忽略，`match = commit_index`；
   - 否则安装：`snapshot_state = dict(state)`；`kv = dict(state)`；`snapshot_last_index/term = included/term`；
     `last_applied = included`；`commit_index = max(commit_index, included)`；日志清空并把基座设为 `included`；
     发 `install(tick, node, last_index, last_term, state_digest(state))`；`match = included`。
4. 回 `InstallSnapshotReply(current_term, success=True, match_index=match)`。

leader 收到 `InstallSnapshotReply`：`term > current_term` → `_step_down(tick, term, None)`；
否则仅当 `role == leader and term == current_term and success` 时按 §4.4 第 3 步处理
（`match` 前进→更新、推进提交；若 `next_index[peer] <= last_log_index` 则追赶）。

### 4.9 线性一致读（ReadIndex）

`request_read(tick, key)`：

1. 分配全局 `seq`。
2. 非 leader → 立即以 `not_leader`（`leader = 当前 leader_id`）终结并返回 `seq`。
3. leader 但 `commit_index < noop_index` → 立即以 `not_ready`（`leader = 本节点`）终结并返回 `seq`。
4. 否则：`pending = {seq, key, read_index: commit_index, request_tick: tick, confirmations: {self}, confirmed: False}`；
   依次向每个 peer 发一次 `ConfirmLeader(current_term, self, seq)`（**只发一次，不重试**）。返回 `seq`。

收到 `ConfirmLeader(term, leader, read_seq)`：

- `term < current_term` → 回 `ConfirmLeaderReply(current_term, False, read_seq)`。
- 否则按 §4.3 第 2 步做 term/leader/role 迁移，重置 `election_deadline`，回
  `ConfirmLeaderReply(current_term, True, read_seq)`。

收到 `ConfirmLeaderReply(term, ok, read_seq)`（leader 侧）：

- `term > current_term` → `_step_down(tick, term, None)` 并返回。
- 仅当 `role == leader and term == current_term and ok`：在该 `read_seq` 的 pending 里加入 `src`；
  `len(confirmations) >= quorum` 时置 `confirmed = True`；随后解析 pending。
- 解析：按 pending 顺序（即 `seq` 升序）处理，`confirmed and last_applied >= read_index` 的依次以
  `ok`（`value = kv.get(key)`、`read_index`、`leader = 本节点`）终结；其余保留。
- 超时：在计时器阶段（leader），`tick - request_tick >= read_timeout` 的 pending 按 `seq` 顺序以 `timeout`
  （`read_index`、`leader = 本节点`）终结。
- 降级：`_step_down` 时 pending 按 `seq` 顺序以 `not_leader`（`leader = 新 leader_id`，可为 `null`）终结。
- 读事件发出即写入 `read_results`；`read_event` 的 `tick` 是终结时刻的 tick。

---

## 5. 确定性

给定同一 `ClusterConfig`、同样的 `tick`/`propose`/`request_read`/`partition`/`heal` 调用序列，
trace 与 `summary()` 必须逐字节相同。禁止依赖：`random`、`time`、`id()`、dict/set 的偶然顺序
（凡涉及顺序的遍历必须按 `node_ids` / `peer` 顺序或 `seq` 顺序）、进程/环境/文件系统状态。

---

## 6. 基准与隐藏验收

公开基准（`bench/bench.py`，受保护）使用 `bench/workload.py` 的确定性场景生成器：

| profile | 说明 |
| --- | --- |
| `replication` | 5 节点健康复制：每 2 tick 在 leader 提交一条命令，周期性读；`snapshot_interval=10000`（大日志，不压缩） |
| `scaling` | 与 `replication` 同构，`--size` 控制规模；隐藏验收比较 4 倍规模耗时比 |
| `failover` | 5 节点，周期性隔离当前 leader 90 tick 再恢复；`snapshot_interval=40` |
| `mixed` | 5 节点，更频繁的读写与 70 tick 分区；`snapshot_interval=30` |

公开默认 seed = `23062`；隐藏验收使用**隐藏 seed 与隐藏规模**（同一生成器语义），并额外包含手写
边界场景与随机场景（见 `TASK.md` 与 `RUBRIC.md`）。隐藏验收还会对 trace 做独立一致性检查
（每个 term 至多一个 leader、apply 重放结果与 `kv` 一致、`ok` 读值与当时 `kv` 一致等）。

**性能门槛（Blocking）**：隐藏 `replication` 规模（大日志）同机实测：
- 相对未修改 starter：中位加速 **≥ 8×**；
- 优化后中位耗时 **≤ 1.2 s**；
- `scaling` 从小规模增至 4 倍规模：中位耗时比 **≤ 5.0**（不得有平方级/超线性残留）。

性能与扩展性负载的 `summary()` 必须与 oracle 完全一致（防止"少干活"式作弊）。

---

## 7. 修改范围、导入白名单与质量要求

- **可修改/新增**：`concord/**/*.py`（可新增模块）；`tests/test_optimized.py`（唯一允许新增的文件）。
- **受保护（SHA-256 校验，不得修改/删除/新增其他文件）**：`docs/SPEC.md`、`tests/test_public.py`、
  `bench/__init__.py`、`bench/workload.py`、`bench/bench.py`、`README.md`、`pyproject.toml`、`.gitignore`。
- `concord/**` 只允许纯计算标准库：`__future__`, `abc`, `bisect`, `collections`, `copy`,
  `dataclasses`, `enum`, `functools`, `hashlib`, `heapq`, `itertools`, `json`, `math`, `operator`,
  `typing`（以及包内 `concord` 导入）。禁止：`os`, `sys`, `time`, `random`, `threading`,
  `subprocess`, `socket`, `pathlib`, `io`, `pickle`, `inspect`, `importlib`, `ctypes`、文件 I/O、
  `open()`、`eval`/`exec`/`compile`/`__import__`、环境变量、导入 `bench`/`tests`。
- `tests/test_optimized.py` 只允许导入：`pytest`, `concord`（仅公开符号）, `__future__`, `math`,
  `random`, `statistics`, `collections`, `itertools`, `json`, `hashlib`；禁止内部模块 `concord.*`、
  文件/进程/环境访问、`eval`/`exec`/`open` 等。
- **代码质量**：函数 ≤ 80 行、模块 ≤ 800 行、嵌套 ≤ 4 层；无 `print`/调试输出/`TODO`/裸 `except`/
  `eval`/`exec`/可变全局状态；公开 API 有 docstring 与类型标注；不得 `except Exception: pass` 吞错。
- **代码规范**：行宽 ≤ 100、无行尾空白/Tab、文件以换行结尾、模块有 docstring、
  snake_case/PascalCase 命名、导入位于文件顶部且无通配导入。

---

## 8. 参考实现提示（非契约）

starter 的慢是**透明**的：它逐条事件都正确，只是每次提交都从快照基座重扫整段日志、按 index 线性查找
日志条目、按 term 线性扫描冲突提示，并复制整段后缀。参考解只改 `concord/log.py` 与
`concord/replica.py` 内部算法（O(1) 下标/term 索引、基于 quorum match index 的提交推进），
公开行为与 trace 不变。可以完全重写内部实现，只要 §1–§9 的契约成立。
