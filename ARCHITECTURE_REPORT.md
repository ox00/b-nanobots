# nanobot 项目完整说明文档

> 本文基于当前仓库代码与文档（README/源码/bridge）整理，包含业务目的、技术架构、模块协作与数据流，并补充三项产物：
> 1) 详细时序图（sequence），2) 组件依赖图（component/dependency graph），3) 关键子系统深度解读。

---

## 1. 项目业务目的

nanobot 的核心目标是**超轻量个人 AI 助手框架**，强调代码体量小、可读性强、易扩展，支持多模型与多通道对话。其设计定位适合研究与快速原型迭代，同时提供生产可用的聊天通道与定时任务能力。

业务能力侧重点：
- 个人 AI 助手的通用能力（对话、工具调用、记忆、计划任务）。
- 多渠道接入（Telegram/WhatsApp）与多 LLM Provider（OpenRouter、OpenAI、Anthropic、Gemini、vLLM 等）。
- 研究友好的可扩展结构（skills、tools、subagent）。

---

## 2. 技术架构概览

### 2.1 语言与技术栈
- **Python**：主应用与 Agent 核心。
- **Node.js / TypeScript**：WhatsApp Bridge（与 WhatsApp Web 协议交互）。
- **LiteLLM**：统一对接多 LLM Provider。
- **Pydantic**：配置建模。
- **Telegram SDK**：Telegram 机器人通道。
- **WebSocket**：Python ↔ Node Bridge 通信。

### 2.2 运行模式
- **CLI**：`nanobot agent`（单次/交互式对话）。
- **Gateway**：`nanobot gateway`（常驻服务，支持 channels、cron、heartbeat）。

---

## 3. 模块划分与职责

### 3.1 核心模块
- `nanobot/agent/`：Agent 核心逻辑（循环、上下文、工具、子代理）。
- `nanobot/providers/`：LLM 接入与转发（LiteLLM）。
- `nanobot/bus/`：消息总线（入站/出站队列）。
- `nanobot/channels/`：对接 Telegram/WhatsApp。
- `nanobot/cron/`：定时任务。
- `nanobot/heartbeat/`：周期心跳任务。
- `nanobot/session/`：对话历史持久化。
- `nanobot/config/`：配置加载与 schema。

### 3.2 辅助模块
- `nanobot/skills/`：技能体系（可按需加载 SKILL.md）。
- `bridge/`：WhatsApp Bridge（Node/TS）。

---

## 4. 模块协作与数据流（概要）

### 4.1 入站消息流
1. 渠道接收消息（Telegram/WhatsApp）。
2. BaseChannel 校验 allowlist 后投递到 MessageBus.inbound。
3. AgentLoop 消费 inbound，构建 context，调用 LLM。
4. LLM 若有 tool calls → ToolRegistry 执行 → 返回结果给 LLM。
5. 最终响应写回 MessageBus.outbound。
6. ChannelManager 消费 outbound → 具体 channel `send`。

### 4.2 定时任务流（Cron）
1. CronService 根据 schedule 触发。
2. 回调 `on_cron_job` 调用 `agent.process_direct()`。
3. 如设置 deliver，则通过 MessageBus 发出到渠道。

### 4.3 心跳任务流（Heartbeat）
1. HeartbeatService 定时读取 workspace/HEARTBEAT.md。
2. 若存在任务，构造 prompt → `agent.process_direct()`。
3. 若无任务，忽略或返回 HEARTBEAT_OK。

---

# 产物 1：详细时序图（Sequence Diagram）

以下以 **Telegram 消息 → Agent → LLM → 工具 → 回复** 为例，并包含 Media 转写与 Web 工具调用路径。

```mermaid
sequenceDiagram
    autonumber
    participant U as User (Telegram)
    participant TG as TelegramChannel
    participant BUS as MessageBus
    participant AG as AgentLoop
    participant CTX as ContextBuilder
    participant LLM as LiteLLM Provider
    participant TR as ToolRegistry
    participant FS as File/Exec/Web Tools
    participant CM as ChannelManager

    U->>TG: 发送消息/图片/语音
    TG->>TG: 下载媒体并可选转写(Groq Whisper)
    TG->>BUS: publish_inbound(InboundMessage)

    BUS->>AG: consume_inbound()
    AG->>CTX: build_messages(history, memory, skills, media)
    AG->>LLM: chat(messages, tools)

    alt LLM 触发 tool calls
        LLM->>AG: tool_calls
        AG->>TR: execute(tool, args)
        TR->>FS: read/write/exec/web_fetch/web_search
        FS-->>TR: result
        TR-->>AG: tool_result
        AG->>LLM: continue chat with tool_result
    end

    LLM-->>AG: final response
    AG->>BUS: publish_outbound(OutboundMessage)
    BUS->>CM: consume_outbound()
    CM->>TG: send(response)
    TG->>U: 回复用户
```

补充：WhatsApp 流程区别在于 **WhatsAppChannel → WebSocket Bridge**：
- Node Bridge 与 WhatsApp Web 建连并向 Python 广播消息。
- Python 通过 WebSocket 向 Bridge 发送回复。

---

# 产物 2：组件依赖图（Component / Dependency Graph）

```mermaid
graph TD
    CLI[nanobot CLI] -->|gateway| BUS[MessageBus]
    CLI --> AG[AgentLoop]
    CLI --> CRON[CronService]
    CLI --> HB[HeartbeatService]
    CLI --> CM[ChannelManager]

    CM --> TG[TelegramChannel]
    CM --> WA[WhatsAppChannel]

    WA -->|ws connect| BR[Node Bridge]
    BR --> WWEB[WhatsApp Web (Baileys)]

    AG --> CTX[ContextBuilder]
    AG --> SR[SessionManager]
    AG --> TR[ToolRegistry]
    AG --> SUB[SubagentManager]
    AG --> LLM[LiteLLM Provider]

    CTX --> MEM[MemoryStore]
    CTX --> SK[SkillsLoader]

    TR --> FS[File Tools]
    TR --> EX[Exec Tool]
    TR --> WEB[Web Tools]
    TR --> MSG[Message Tool]
    TR --> SP[Spawn Tool]

    SUB --> LLM
    SUB --> TRS[ToolRegistry (Subagent)]

    CRON --> AG
    HB --> AG

    TG --> BUS
    WA --> BUS
    BUS --> CM
```

说明：
- AgentLoop 是核心，调度 LLM 与工具。
- Channel 与 Agent 通过 MessageBus 解耦。
- WhatsApp 通过 Node Bridge 与 Python 侧 WebSocket 通信。

**Mermaid 同步说明**：上述两张图已单独整理到 `docs/ARCHITECTURE_MERMAID.md`，便于直接复制到 README 或其他文档中复用。

---

# 产物 3：关键子系统深度解读

此处给出 **三类关键子系统**的深度解读（可按需扩展）：

## 3.1 CronService（定时任务）

**职责**：管理计划任务（cron/interval/at），定时触发 Agent 执行。

**核心机制**：
- Job 存储在 `~/.nanobot/cron/jobs.json`。
- Scheduler 计算 next_run_at_ms，创建 asyncio timer。
- 触发时调用 `on_job` 回调，并根据配置决定是否向 Channel 投递。

**数据流关键点**：
1) `nanobot cron add` → 写入 jobs.json。
2) `CronService.start()` 计算下一次触发时间。
3) `_on_timer()` 执行 due_jobs → `_execute_job()`。
4) `_execute_job()` 触发 `on_job` → `agent.process_direct()`。

**扩展点**：
- 支持 `payload.kind` 不同任务类型（目前仅 agent_turn）。
- 可扩展到外部事件触发或重试策略。

---

## 3.2 HeartbeatService（周期性主动任务）

**职责**：定时读取 workspace/HEARTBEAT.md，触发 Agent 执行其中的任务。

**核心机制**：
- 通过 `_is_heartbeat_empty` 判定是否存在可执行内容。
- `HEARTBEAT_PROMPT` 指示 Agent 读取 HEARTBEAT.md 并处理。
- 若返回 HEARTBEAT_OK 则表示无任务。

**典型用途**：
- 周期性的提醒、检查任务、日程扫描等。

**扩展点**：
- 增强为多任务队列（每行一任务）。
- 引入任务完成记录或最小间隔策略。

---

## 3.3 Skills System（技能体系）

**职责**：以 SKILL.md 形式扩展 Agent 行为指令，支持按需加载。

**核心机制**：
- `SkillsLoader` 读取内置/用户自定义技能。
- `always` 标记的技能可直接加载进 system prompt。
- 其他技能仅以 summary 列出，由 Agent 通过 read_file 按需加载。

**价值**：
- 保持 system prompt 精简但可扩展。
- 便于实现“能力插件化”。

**扩展点**：
- skill 安装/依赖检查。
- 动态下载/更新技能包。

---

## 3.4 Channels（Telegram / WhatsApp）

**职责**：对接外部聊天平台，负责消息接入与发送，并将消息转交给 MessageBus。

**Telegram 特点**：
- 直接由 Python 侧 `TelegramChannel` 使用 `python-telegram-bot` 轮询。
- 支持文本/图片/语音/文件，媒体下载后可触发 Groq Whisper 转写。

**WhatsApp 特点**：
- 通过 Node.js Bridge（Baileys）连接 WhatsApp Web，再以 WebSocket 与 Python 通信。
- Python 侧 `WhatsAppChannel` 负责与 Bridge 建连并转发消息。

**扩展点**：
- 增加 Discord/Slack/Email 等通道实现。
- 抽象统一的富媒体处理管线。

---

## 3.5 Providers（LLM 接入层）

**职责**：为 AgentLoop 提供统一的 LLM 调用接口，屏蔽不同厂商 API 差异。

**核心机制**：
- 使用 LiteLLM，将模型名与 api_base 归一化。
- 支持 OpenRouter、Anthropic、OpenAI、Gemini、Zhipu、vLLM 等。

**扩展点**：
- 支持流式输出与断点续传。
- 针对不同模型做 Prompt 适配或工具调用约束。

---

## 5. 运行与部署

### 5.1 本地开发（CLI）
```bash
nanobot onboard
nanobot agent -m "Hello!"
```

### 5.2 常驻网关（含 Channels/Cron/Heartbeat）
```bash
nanobot gateway
```

### 5.3 本地模型（vLLM / OpenAI-compatible）
```bash
vllm serve meta-llama/Llama-3.1-8B-Instruct --port 8000
```
配置 `~/.nanobot/config.json` 指向 `apiBase` 与本地模型名后即可使用。

### 5.4 Docker 部署
```bash
docker build -t nanobot .
docker run -v ~/.nanobot:/root/.nanobot --rm nanobot onboard
docker run -v ~/.nanobot:/root/.nanobot -p 18790:18790 nanobot gateway
```

### 5.5 WhatsApp Bridge（Node）
```bash
cd bridge
npm install
npm run build
npm start
```
Bridge 启动后 Python 侧 `WhatsAppChannel` 会通过 WebSocket 连接。

---

## 6. 关键数据存储位置

- `~/.nanobot/config.json`：配置
- `~/.nanobot/workspace/`：workspace + memory + heartbeat
- `~/.nanobot/sessions/*.jsonl`：对话历史
- `~/.nanobot/cron/jobs.json`：定时任务
- `~/.nanobot/media/`：Telegram 媒体下载

---

## 7. 潜在注意事项（实现与文档差异）

- `workspace/TOOLS.md` 标注的 web_search/web_fetch 实现与实际代码不一致（文档写 DuckDuckGo + trafilatura，代码为 Brave + Readability）。建议补充说明或同步更新。
- 版本号不一致：`pyproject.toml` 与 `nanobot/__init__.py` 的 version 字段不同。

---

## 8. 后续可扩展方向（建议）

- 统一文档与实现，减少配置/工具说明差异。
- 增加对多模态（图像/音频）与更丰富通道（Discord/Slack）支持。
- 完善技能生态，支持热更新或市场机制。
