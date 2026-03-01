# nanobot 使用与调试指南（补充说明）

> 本文件是对 README 与 ARCHITECTURE_REPORT 的使用补充，覆盖：
> - 快速使用与调试路径
> - 本地模型是否已下载、如何下载、下载后做什么
> - 分步骤深入了解项目：启动、持久化、接入模型与通道

---

## 1. 快速使用与调试（最短路径）

**初始化与基础验证**
```bash
nanobot onboard
nanobot status
nanobot agent -m "Hello"
```

**常驻服务（含 Channels/Cron/Heartbeat）**
```bash
nanobot gateway --verbose
```

**常见调试点**
- 配置是否生效：`nanobot status`
- 启动日志：`nanobot gateway --verbose`
- 通道是否启用：`nanobot channels status`

---

## 2. 本地模型（Llama-3.1）是否已下载？如何操作？

**判断是否已下载**（示例）
```bash
ls ~/.cache/huggingface/hub | grep -i llama
ls ~/.cache/vllm 2>/dev/null
```

**没有下载时如何获取**
- 使用 vLLM 启动时通常会自动下载（前提是你有访问权限与网络）：
```bash
vllm serve meta-llama/Llama-3.1-8B-Instruct --port 8000
```

**下载后要做什么**
1) 启动本地模型服务（vLLM 或其他 OpenAI-compatible 服务器）
2) 配置 nanobot 指向本地模型服务
3) 运行 `nanobot agent` 或 `nanobot gateway`

**是否需要训练/微调？**
- 不需要。默认可直接使用预训练模型。
- 训练/微调属于进阶优化（可选）。

---

## 3. 分步骤深入了解：我接下来应该做什么？

### 3.1 启动服务
- 单次对话：
```bash
nanobot agent -m "Hello"
```
- 常驻网关：
```bash
nanobot gateway
```

### 3.2 检查持久化数据 & 可以持久化什么
**持久化位置**
- 配置：`~/.nanobot/config.json`
- Workspace 与记忆：`~/.nanobot/workspace/`
- 会话历史：`~/.nanobot/sessions/*.jsonl`
- Cron 任务：`~/.nanobot/cron/jobs.json`
- 媒体文件（Telegram）：`~/.nanobot/media/`

**检查方式示例**
```bash
ls ~/.nanobot
ls ~/.nanobot/workspace
cat ~/.nanobot/workspace/memory/MEMORY.md
ls ~/.nanobot/sessions
cat ~/.nanobot/cron/jobs.json
```

### 3.3 接入不同第三方模型（LLM Provider）

修改 `~/.nanobot/config.json`：

- OpenRouter / OpenAI / Anthropic / Gemini / Zhipu：
  - 在 `providers` 下填对应 `apiKey`
  - 在 `agents.defaults.model` 指定模型名

- 本地 vLLM：
```json
{
  "providers": {
    "vllm": {
      "apiKey": "dummy",
      "apiBase": "http://localhost:8000/v1"
    }
  },
  "agents": {
    "defaults": {
      "model": "meta-llama/Llama-3.1-8B-Instruct"
    }
  }
}
```

修改后可运行 `nanobot status` 验证。

### 3.4 接入不同第三方信息通道（Telegram / WhatsApp）

**Telegram**
```json
{
  "channels": {
    "telegram": {
      "enabled": true,
      "token": "YOUR_BOT_TOKEN",
      "allowFrom": ["YOUR_USER_ID"]
    }
  }
}
```
然后运行：
```bash
nanobot gateway
```

**WhatsApp**
```json
{
  "channels": {
    "whatsapp": {
      "enabled": true,
      "allowFrom": ["+1234567890"]
    }
  }
}
```
流程：
1) `nanobot channels login`（扫码）
2) `nanobot gateway`

---

## 4. 进一步深入（建议路线）

1) 先用 CLI 验证模型与工具可用性。
2) 再启用 Telegram 通道做多轮对话。
3) 按需启用 Cron/Heartbeat。
4) 需要本地模型时再接入 vLLM。

