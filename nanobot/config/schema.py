"""Configuration schema using Pydantic."""

from pathlib import Path
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings


class WhatsAppConfig(BaseModel):
    """WhatsApp channel configuration."""
    enabled: bool = False
    bridge_url: str = "ws://localhost:3001"
    allow_from: list[str] = Field(default_factory=list)  # Allowed phone numbers


class TelegramConfig(BaseModel):
    """Telegram channel configuration."""
    enabled: bool = False
    token: str = ""  # Bot token from @BotFather
    allow_from: list[str] = Field(default_factory=list)  # Allowed user IDs or usernames


class ChannelsConfig(BaseModel):
    """Configuration for chat channels."""
    whatsapp: WhatsAppConfig = Field(default_factory=WhatsAppConfig)
    telegram: TelegramConfig = Field(default_factory=TelegramConfig)


class AgentDefaults(BaseModel):
    """Default agent configuration."""
    workspace: str = "~/.nanobot/workspace"
    model: str = "anthropic/claude-opus-4-5"
    max_tokens: int = 8192
    temperature: float = 0.7
    max_tool_iterations: int = 20


class AgentsConfig(BaseModel):
    """Agent configuration."""
    defaults: AgentDefaults = Field(default_factory=AgentDefaults)


class ProviderConfig(BaseModel):
    """LLM provider configuration."""
    api_key: str = ""
    api_base: str | None = None


class ProvidersConfig(BaseModel):
    """Configuration for LLM providers."""
    anthropic: ProviderConfig = Field(default_factory=ProviderConfig)
    openai: ProviderConfig = Field(default_factory=ProviderConfig)
    openrouter: ProviderConfig = Field(default_factory=ProviderConfig)
    groq: ProviderConfig = Field(default_factory=ProviderConfig)
    zhipu: ProviderConfig = Field(default_factory=ProviderConfig)
    vllm: ProviderConfig = Field(default_factory=ProviderConfig)
    gemini: ProviderConfig = Field(default_factory=ProviderConfig)


class GatewayConfig(BaseModel):
    """Gateway/server configuration."""
    host: str = "0.0.0.0"
    port: int = 18790
    status_token: str = ""


class HumanNotifyConfig(BaseModel):
    """Human collaboration notification config."""
    enabled: bool = False
    channel: str = "telegram"
    to: str = ""
    interval_s: int = 300
    renotify_after_s: int = 4 * 3600


class TaskOpsConfig(BaseModel):
    """Task board and human/bot split execution config."""
    enabled: bool = False
    dispatch_interval_s: int = 120
    board_refresh_interval_s: int = 3600
    max_bot_tasks_per_tick: int = 1
    human_notify: HumanNotifyConfig = Field(default_factory=HumanNotifyConfig)


class AuthNotifyConfig(BaseModel):
    """Authorization gate notification config."""

    enabled: bool = False
    channel: str = "telegram"
    to: str = ""


class AuthExecPolicyConfig(BaseModel):
    """Execution tool risk policy."""

    mode: str = "balanced"  # strict|balanced|off
    safe_prefixes: list[str] = Field(
        default_factory=lambda: [
            "echo",
            "pwd",
            "whoami",
            "date",
            "uname",
            "id",
            "ls",
            "cat",
            "head",
            "tail",
            "wc",
            "ping",
            "git status",
            "git log",
            "git diff",
            "git branch",
            "python -V",
            "python --version",
            "python3 -V",
            "python3 --version",
            "pip --version",
            "pip3 --version",
        ]
    )
    deny_patterns: list[str] = Field(
        default_factory=lambda: [
            r"(^|\s)sudo(\s|$)",
            r"(^|\s)rm(\s|$)",
            r"(^|\s)mv(\s|$)",
            r"(^|\s)chmod(\s|$)",
            r"(^|\s)chown(\s|$)",
            r"(^|\s)kill(\s|$)",
            r"(^|\s)pkill(\s|$)",
            r"(^|\s)shutdown(\s|$)",
            r"(^|\s)reboot(\s|$)",
            r"(^|\s)launchctl(\s|$)",
            r"(^|\s)systemctl(\s|$)",
        ]
    )


class AuthApproversConfig(BaseModel):
    """Approval command ACL config."""

    enabled: bool = False
    allow_from: list[str] = Field(default_factory=list)


class AuthResumeConfig(BaseModel):
    """Auto-resume config after approval."""

    enabled: bool = True


class AuthGateConfig(BaseModel):
    """High-risk tool authorization config."""

    enabled: bool = True
    high_risk_tools: list[str] = Field(
        default_factory=lambda: ["exec"]
    )
    approval_ttl_s: int = 30 * 60
    notify: AuthNotifyConfig = Field(default_factory=AuthNotifyConfig)
    exec_policy: AuthExecPolicyConfig = Field(default_factory=AuthExecPolicyConfig)
    approvers: AuthApproversConfig = Field(default_factory=AuthApproversConfig)
    resume: AuthResumeConfig = Field(default_factory=AuthResumeConfig)
    revoke_deny_ttl_s: int = 120


class WebSearchConfig(BaseModel):
    """Web search tool configuration."""
    api_key: str = ""  # Brave Search API key
    max_results: int = 5


class WebToolsConfig(BaseModel):
    """Web tools configuration."""
    search: WebSearchConfig = Field(default_factory=WebSearchConfig)


class ToolsConfig(BaseModel):
    """Tools configuration."""
    web: WebToolsConfig = Field(default_factory=WebToolsConfig)


class Config(BaseSettings):
    """Root configuration for nanobot."""
    agents: AgentsConfig = Field(default_factory=AgentsConfig)
    channels: ChannelsConfig = Field(default_factory=ChannelsConfig)
    providers: ProvidersConfig = Field(default_factory=ProvidersConfig)
    gateway: GatewayConfig = Field(default_factory=GatewayConfig)
    taskops: TaskOpsConfig = Field(default_factory=TaskOpsConfig)
    auth_gate: AuthGateConfig = Field(default_factory=AuthGateConfig)
    tools: ToolsConfig = Field(default_factory=ToolsConfig)
    
    @property
    def workspace_path(self) -> Path:
        """Get expanded workspace path."""
        return Path(self.agents.defaults.workspace).expanduser()
    
    def get_api_key(self) -> str | None:
        """Get API key in priority order: OpenRouter > Anthropic > OpenAI > Gemini > Zhipu > Groq > vLLM."""
        return (
            self.providers.openrouter.api_key or
            self.providers.anthropic.api_key or
            self.providers.openai.api_key or
            self.providers.gemini.api_key or
            self.providers.zhipu.api_key or
            self.providers.groq.api_key or
            self.providers.vllm.api_key or
            None
        )
    
    def get_api_base(self) -> str | None:
        """Get API base URL if using OpenRouter, Zhipu or vLLM."""
        if self.providers.openrouter.api_key:
            return self.providers.openrouter.api_base or "https://openrouter.ai/api/v1"
        if self.providers.zhipu.api_key:
            return self.providers.zhipu.api_base
        if self.providers.vllm.api_base:
            return self.providers.vllm.api_base
        return None

    def get_provider(self) -> tuple[str, str | None, str | None]:
        """Return (provider_name, api_key, api_base) based on configured providers."""
        ordered = [
            ("openrouter", self.providers.openrouter),
            ("anthropic", self.providers.anthropic),
            ("openai", self.providers.openai),
            ("gemini", self.providers.gemini),
            ("zhipu", self.providers.zhipu),
            ("groq", self.providers.groq),
            ("vllm", self.providers.vllm),
        ]

        for name, cfg in ordered:
            if cfg.api_key or cfg.api_base:
                api_base = cfg.api_base
                if name == "openrouter" and cfg.api_key and not api_base:
                    api_base = "https://openrouter.ai/api/v1"
                return name, cfg.api_key or None, api_base

        return "", None, None
    
    class Config:
        env_prefix = "NANOBOT_"
        env_nested_delimiter = "__"
