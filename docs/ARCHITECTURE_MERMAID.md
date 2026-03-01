# nanobot Mermaid 架构图

> 供 README 或其他文档直接引用的 Mermaid 版本。

---

## 1) 详细时序图（Telegram → Agent → Tool → Reply）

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

---

## 2) 组件依赖图（Component / Dependency Graph）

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

