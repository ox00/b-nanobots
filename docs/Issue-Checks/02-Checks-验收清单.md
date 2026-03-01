# Phase1 验收清单（Checks）

> 说明：以下为统一验收模板。每个任务完成后，执行并贴结果摘要。

## A. 部署与进程检查（T01）
- 命令建议：
  - `bash deploy/b_nanobot_core_deploy.sh start`
  - `bash deploy/b_nanobot_core_deploy.sh status`
  - `bash deploy/b_nanobot_core_deploy.sh restart`
  - `bash deploy/b_nanobot_core_deploy.sh health`
  - `bash deploy/b_nanobot_core_deploy.sh stop`
- 通过标准：
  - `status` 能看到 PID/日志路径/端口
  - `health` 返回 JSON 且 `ok=true`
  - `stop` 后端口不再监听、无残留进程
  - `restart` 不出现 Telegram `Conflict: terminated by other getUpdates request`

## B. 状态接口与鉴权（T07）
- 前置条件：
  - `gateway.statusToken` 已配置且 gateway 已重启；否则为 loopback-only 模式，`/status` 返回 200 属于预期。
- 命令建议：
  - `TOKEN=$(<LOCAL_PATH> - <<'PY'\nimport json\nfrom pathlib import Path\np=Path('<LOCAL_PATH>')\nd=json.loads(p.read_text(encoding='utf-8'))\nprint((d.get('gateway',{}).get('statusToken') or '').strip())\nPY\n)`
  - `curl -i http://127.0.0.1:28790/health`
  - `curl -i http://127.0.0.1:28790/status`
  - `curl -i -H "X-Status-Token: ${TOKEN}" http://127.0.0.1:28790/status`
- 通过标准：
  - `health` = 200
  - 未授权 `status` = 401（配置 token 时）
  - 授权 `status` = 200 并返回状态 JSON

## C. Toolchain Registry（T02）
- 命令建议：
  - `<LOCAL_PATH> -m nanobot.cli.commands toolchain status`
  - `<LOCAL_PATH> -m nanobot.cli.commands toolchain check --tool codex`
- 检查项：
  - schema 与 registry 可加载
  - 摘要字段完整（enabled/health/authRef）
  - 健康检查结果回写 `registry.json`
- 通过标准：
  - 非法字段被拒绝
  - 合法样例可读取并展示

## D. Tasks + Board（T03）
- 命令建议：
  - `<LOCAL_PATH> -m nanobot.cli.commands taskops list`
  - `<LOCAL_PATH> -m nanobot.cli.commands taskops board`
- 检查项：
  - `b-nanobot-bridge/taskops/tasks.json` 可解析
  - 生成当日看板文件 `b-nanobot-bridge/boards/YYYY-MM-DD.md`
  - 按 ownerType/priority/status 分组正确
- 通过标准：
  - 看板包含 `Todo/In Progress/Blocked/Done`（可包含 `Failed`）

## E. Dispatcher + Notifier（T04/T05）
- 命令建议：
  - 启动 gateway 后观察 taskops 状态变化与日志
  - 为 human 任务配置 Telegram 通道并观测通知
- 检查项：
  - bot 任务自动领取与状态回写
  - human 任务发通知并去重
- 通过标准：
  - 至少 3 条 bot 任务闭环
  - human 任务冷却时间生效

## F. 权限闸门（T06）
- 命令建议：
  - `<LOCAL_PATH> -m nanobot.cli.commands auth list`
  - `<LOCAL_PATH> -m nanobot.cli.commands auth approve <request-id>`
  - `<LOCAL_PATH> -m nanobot.cli.commands auth reject <request-id> --reason "unsafe"`
  - Telegram（移动端）可用：`/approve <request-id>`、`/reject <request-id> unsafe`、`/auth list`
- 检查项：
  - 默认 deny
  - `execPolicy=balanced` 下低风险命令（如 `echo/ping/ls`）可直通
  - 授权后 allow
  - 审计日志可追踪
  - `b-nanobot-bridge/auth/pending_auth.json` 与 `audit_auth.jsonl` 持久化可见
- 通过标准：
  - 高风险工具在未授权下不可执行

## G. 回归测试（T08）
- 命令建议：
  - `bash deploy/b_nanobot_core_test.sh`
- 检查项：
  - 单元/集成测试可运行
  - 关键路径覆盖 deploy、taskops、auth
- 通过标准：
  - 一键命令通过
  - 失败日志可定位

## H. AuthGate v2 P0（T09-P0）
- 命令建议：
  - `bash deploy/b_nanobot_core_deploy.sh restart`
  - `<LOCAL_PATH> -m nanobot.cli.commands auth list`
  - （Telegram）发送 `echo/ping` 低风险命令
  - （Telegram）发送链式/高风险命令（如 `echo hi && whoami`）
- 检查项：
  - `b-nanobot-bridge/auth/policy.json` 生效（`highRiskTools=["exec"]`, `execPolicy=balanced`）
  - 低风险命令不创建 pending
  - 高风险命令创建 pending 并发送审批通知
- 通过标准：
  - P0 降噪可见（低风险命令审批显著减少）
  - 高风险命令仍可阻断并审计

## I. AuthGate v2 P1（T09-P1）
- 命令建议：
  - `<LOCAL_PATH> -m nanobot.cli.commands auth approve <request-id> --scope session`
  - `<LOCAL_PATH> -m nanobot.cli.commands auth approve <request-id> --scope ttl --ttl 15m`
  - `<LOCAL_PATH> -m nanobot.cli.commands auth rules`
  - `<LOCAL_PATH> -m nanobot.cli.commands auth revoke <rule-id>`
  - Telegram：`/approve <request-id> once|session|ttl 15m|always`
- 检查项：
  - 审批作用域（once/session/ttl/always）行为符合预期
  - 审批后自动续跑（无需用户重复发送原消息）
  - approver ACL 生效（非授权审批人拒绝并写审计）
  - `b-nanobot-bridge/auth/rules.json` 可持久化并支持撤销
- 通过标准：
  - `deploy/b_nanobot_core_test.sh` 回归通过（33 tests）
  - 人工 Telegram 联调通过（scope + resume + ACL）

---

## 结果记录模板
- 任务ID:
- 提交Hash:
- 执行命令:
- 结果摘要:
- 结论: PASS / FAIL
- 备注:

## 本轮人工验收结果（2026-02-19）
- A / T01: PASS
- B / T07: PASS（`/status` 未授权 401；授权 200）
- C / T02: PASS（`toolchain status` 与 `toolchain check --tool codex` 通过）
- D / T03: PASS（`taskops list` 与 `taskops board` 通过，board 文件生成正常）
- G / T08: PASS（`bash deploy/b_nanobot_core_test.sh`，14 tests passed）
- F / T06: AUTO PASS（新增 `tests/test_auth_gate.py` 与 `auth` CLI 冒烟通过），待人工联调通知链路
- G / T08: 本地回归已扩展为 33 tests passed
- H/I / T09-P0/P1: 自动验收通过，待人工 Telegram 续跑与 ACL 联调
