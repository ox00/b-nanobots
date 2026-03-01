# Phase1 Issue Backlog（实施任务池）

状态枚举：`TODO` / `DOING` / `CHECK` / `DONE` / `BLOCKED`

---

## T01 部署脚本生命周期补全（P0）
- 状态: DONE
- 负责人: codex
- 优先级: P0
- 目标:
  - 为 `deploy/b_nanobot_core_deploy.sh` 增加 `stop/restart/logs/health`。
  - 增加 PID 与日志约定（`.runtime/run/b-nanobot-gateway.pid`, `.runtime/logs/b-nanobot-gateway.log`）。
- 现状证据:
  - `deploy/b_nanobot_core_deploy.sh` 已支持 `deploy/start/stop/restart/logs/health/status`。
  - 已支持独立 runtime HOME 与默认隔离端口 `28790`。
  - `start/stop/restart` 已加入同项目 gateway 进程扫描与残留清理，避免重复轮询实例并发。
- 验收结果（2026-02-19）:
  - 人工验收 A 已通过（部署链路完整通过）。

## T02 Toolchain Registry（P0）
- 状态: DONE
- 负责人: codex
- 优先级: P0
- 目标:
  - 提供 `b-nanobot-bridge/toolchain/registry.json` 与 `registry.schema.json`。
  - 提供工具链清单（Tavily/GitHub/Feishu/Codex/Claude 等）的可用性字段。
- 现状证据:
  - 注册表与 schema 已落地。
  - CLI 已支持 `nanobot toolchain status` 与 `nanobot toolchain check`。
- 验收结果（2026-02-19）:
  - 人工验收 C 已通过（`toolchain status/check --tool codex` 正常，`codex` 健康检查为 `ok`）。

## T03 Tasks Pool + Daily Board（P1）
- 状态: DONE
- 负责人: codex
- 优先级: P1
- 目标:
  - 新增 `b-nanobot-bridge/taskops/tasks.json` + schema。
  - 新增看板生成器，输出 `b-nanobot-bridge/boards/YYYY-MM-DD.md`。
- 现状证据:
  - TaskHub 已落地，支持读取/写入/加锁/原子写入/看板生成。
  - CLI 已支持 `nanobot taskops list/add/update/board`。
- 验收结果（2026-02-19）:
  - 人工验收 D（T03）已通过（`taskops list/board` 正常，`b-nanobot-bridge/boards/2026-02-19.md` 可用）。

## T04 Bot Dispatcher（P1）
- 状态: CHECK
- 负责人: codex
- 优先级: P1
- 目标:
  - 自动领取 `ownerType=bot` 且依赖满足的任务。
- 现状证据:
  - 已在 `nanobot/taskops/services.py` 实现 `TaskDispatcherService`。
  - 已接入 gateway 生命周期，按配置周期调度。
- 待确认:
  - 以真实任务集验证“至少 3 条 bot 任务自动推进（doing/done/failed）”。

## T05 Human Notifier（P1）
- 状态: CHECK
- 负责人: codex
- 优先级: P1
- 目标:
  - 将 `ownerType=human` 任务推送 Telegram，并记录通知状态。
- 现状证据:
  - 已在 `nanobot/taskops/services.py` 实现 `HumanTaskNotifierService`。
  - 已支持冷却时间（`renotify_after_s`）与 `lastNotifiedAt` 去重。
- 待确认:
  - 配置真实 Telegram 通道后验证“新任务触发 + 冷却生效”。

## T06 高风险工具权限闸门（P1）
- 状态: CHECK
- 负责人: codex
- 优先级: P1
- 目标:
  - 对 `exec/write/message` 增加最小权限控制（默认 deny）。
- 现状证据:
  - 已实现 `AuthGate` 执行前拦截（高风险工具默认需授权）。
  - 已实现 `execPolicy=balanced`：低风险命令白名单直通，高风险/链式命令继续审批。
  - 已实现持久化审批队列：`b-nanobot-bridge/auth/pending_auth.json`。
  - 已实现审计日志：`b-nanobot-bridge/auth/audit_auth.jsonl`。
  - 已新增审批命令：`nanobot auth list/approve/reject`。
  - 已支持 Telegram 内联审批命令：`/approve <request-id>`、`/reject <request-id> [reason]`、`/auth list`。
- 测试结果（2026-02-19）:
  - 自动化测试通过（`tests/test_auth_gate.py`）。
  - `bash deploy/b_nanobot_core_test.sh` 全量通过（26 tests）。
- 待确认:
  - 人工联调 Telegram 审批通知链路（AuthGate notify）与“消息内审批 + 高风险任务执行放行”闭环体验。

## T07 Status API 最小鉴权（P1）
- 状态: DONE
- 负责人: codex
- 优先级: P1
- 目标:
  - `/status` 增加 token 或 loopback-only 限制。
- 现状证据:
  - 状态服务已支持 `X-Status-Token`。
  - 若未配置 token 且 host 为 `0.0.0.0/::`，gateway 启动时自动回退到 `127.0.0.1`。
- 验收结果（2026-02-19）:
  - 人工验收 B 已通过（未授权 `/status` 返回 401；携带 `X-Status-Token` 返回 200）。

## T08 测试与回归（P1）
- 状态: DONE
- 负责人: codex
- 优先级: P1
- 目标:
  - 建立最小测试集（deploy 生命周期、schema、dispatcher/notifier、status 鉴权）。
- 现状证据:
  - 已新增 `tests/` 最小回归集，覆盖 deploy/toolchain/taskops/status/dispatcher/notifier。
  - 已新增一键命令脚本 `deploy/b_nanobot_core_test.sh`。
  - 本地执行 `bash deploy/b_nanobot_core_test.sh`：26 tests passed。
- 验收结果（2026-02-19）:
  - 人工验收 G（T08）已通过（`Ran 14 tests ... OK`）。

## T09 AuthGate v2 设计与实施（P0/P1）
- 状态: CHECK
- 负责人: b-nanobot-codex
- 优先级: P0/P1
- 目标:
  - 引入分层策略（security + ask）与审批作用域（once/session/ttl/always）。
  - 支持审批后自动续跑，移动端审批链路闭环。
  - 引入 approver ACL，强化 `/approve` 安全边界。
- 现状证据:
  - 设计文档已完成：`docs/Issue-Checks/06-AuthGate-v2-设计方案-2026-02-20.md`。
  - 任务卡已创建：`docs/Issue-Checks/2026-02/06-TaskCard-AuthGate-v2-2026-02-20.md`。
  - 验收清单已创建：`docs/Issue-Checks/2026-02/06-Checks-AuthGate-v2-2026-02-20.md`。
  - P0 已落地：`highRiskTools` 默认收敛为 `["exec"]`，`execPolicy=balanced`，支持 `policy.json` 覆盖。
  - P1 已落地：
    - 审批作用域：`once/session/ttl/always`（CLI + Telegram）。
    - 自动续跑：审批后自动投递原始消息回队列（无需重发）。
    - 审批 ACL：`authGate.approvers` 独立校验 + 审计事件 `approver_denied`。
    - 规则持久化：`b-nanobot-bridge/auth/rules.json`（含 `rules.schema.json`）。
  - P0/P1 代码：`nanobot/auth/gate.py`、`nanobot/agent/loop.py`、`nanobot/cli/commands.py`、`nanobot/config/schema.py`、`b-nanobot-bridge/auth/policy.json`、`b-nanobot-bridge/auth/policy.schema.json`、`b-nanobot-bridge/auth/rules.schema.json`。
  - 本地回归：`bash deploy/b_nanobot_core_test.sh` 通过（33 tests）。
- 待确认:
  - 人工验收 P1（C03-C09）：作用域命中、自动续跑、ACL 拒绝、审计链完整。

---

## 全局 DoD（Definition of Done）
- 全部 T01-T09 到达 `DONE`。
- 连续运行 24h 无崩溃、无僵尸进程。
- 看板每日自动更新可用。
- 人机分流任务可闭环推进。
