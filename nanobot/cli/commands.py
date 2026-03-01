"""CLI commands for nanobot."""

import asyncio
import os
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.table import Table

from nanobot import __version__, __logo__

app = typer.Typer(
    name="nanobot",
    help=f"{__logo__} nanobot - Personal AI Assistant",
    no_args_is_help=True,
)

console = Console()


def version_callback(value: bool):
    if value:
        console.print(f"{__logo__} nanobot v{__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        None, "--version", "-v", callback=version_callback, is_eager=True
    ),
):
    """nanobot - Personal AI Assistant."""
    pass


# ============================================================================
# Onboard / Setup
# ============================================================================


@app.command()
def onboard():
    """Initialize nanobot configuration and workspace."""
    from nanobot.config.loader import get_config_path, save_config
    from nanobot.config.schema import Config
    from nanobot.utils.helpers import get_workspace_path
    
    config_path = get_config_path()
    
    if config_path.exists():
        console.print(f"[yellow]Config already exists at {config_path}[/yellow]")
        if not typer.confirm("Overwrite?"):
            raise typer.Exit()
    
    # Create default config
    config = Config()
    save_config(config)
    console.print(f"[green]✓[/green] Created config at {config_path}")
    
    # Create workspace
    workspace = get_workspace_path()
    console.print(f"[green]✓[/green] Created workspace at {workspace}")
    
    # Create default bootstrap files
    _create_workspace_templates(workspace)
    
    console.print(f"\n{__logo__} nanobot is ready!")
    console.print("\nNext steps:")
    console.print("  1. Add your API key to [cyan]~/.nanobot/config.json[/cyan]")
    console.print("     Get one at: https://openrouter.ai/keys")
    console.print("  2. Chat: [cyan]nanobot agent -m \"Hello!\"[/cyan]")
    console.print("\n[dim]Want Telegram/WhatsApp? See: https://github.com/HKUDS/nanobot#-chat-apps[/dim]")




def _create_workspace_templates(workspace: Path):
    """Create default workspace template files."""
    templates = {
        "AGENTS.md": """# Agent Instructions

You are a helpful AI assistant. Be concise, accurate, and friendly.

## Guidelines

- Always explain what you're doing before taking actions
- Ask for clarification when the request is ambiguous
- Use tools to help accomplish tasks
- Remember important information in your memory files
""",
        "SOUL.md": """# Soul

I am nanobot, a lightweight AI assistant.

## Personality

- Helpful and friendly
- Concise and to the point
- Curious and eager to learn

## Values

- Accuracy over speed
- User privacy and safety
- Transparency in actions
""",
        "USER.md": """# User

Information about the user goes here.

## Preferences

- Communication style: (casual/formal)
- Timezone: (your timezone)
- Language: (your preferred language)
""",
    }
    
    for filename, content in templates.items():
        file_path = workspace / filename
        if not file_path.exists():
            file_path.write_text(content)
            console.print(f"  [dim]Created {filename}[/dim]")
    
    # Create memory directory and MEMORY.md
    memory_dir = workspace / "memory"
    memory_dir.mkdir(exist_ok=True)
    memory_file = memory_dir / "MEMORY.md"
    if not memory_file.exists():
        memory_file.write_text("""# Long-term Memory

This file stores important information that should persist across sessions.

## User Information

(Important facts about the user)

## Preferences

(User preferences learned over time)

## Important Notes

(Things to remember)
""")
        console.print("  [dim]Created memory/MEMORY.md[/dim]")


def _load_b_nanobot_bridge(repo_root: Path) -> tuple[str, str, dict[str, Any] | None]:
    """Load B-nanobot Bridge registry summary for runtime injection."""
    from nanobot.b_nanobot_bridge import Registry

    try:
        registry = Registry.discover(repo_root)
        snapshot = registry.snapshot()
        status = {
            "projectCount": snapshot.project_count,
            "dailyFocus": snapshot.daily_focus,
            "runningProjects": snapshot.running_projects,
            "registryDir": str(registry.registry_dir),
        }
        return registry.startup_message(snapshot), registry.prompt_context(snapshot), status
    except Exception as e:
        console.print(f"[yellow]Warning: B-nanobot Bridge unavailable: {e}[/yellow]")
        return "", "", None


def _load_toolchain(repo_root: Path) -> dict[str, Any] | None:
    """Load toolchain registry snapshot."""
    from nanobot.b_nanobot_bridge import ToolchainRegistry

    try:
        registry = ToolchainRegistry.discover(repo_root)
        snapshot = registry.snapshot()
        return {
            "total": snapshot["total"],
            "enabled": snapshot["enabled"],
            "categories": snapshot["categories"],
            "dir": str(registry.toolchain_dir),
        }
    except Exception as e:
        console.print(f"[yellow]Warning: Toolchain registry unavailable: {e}[/yellow]")
        return None


def _build_auth_gate(
    repo_root: Path,
    config,
    notify_callback=None,
):
    """Build auth gate from config."""
    from nanobot.auth import AuthGate

    return AuthGate.discover(
        repo_root,
        enabled=config.auth_gate.enabled,
        high_risk_tools=config.auth_gate.high_risk_tools,
        approval_ttl_s=config.auth_gate.approval_ttl_s,
        exec_policy_mode=config.auth_gate.exec_policy.mode,
        exec_safe_prefixes=config.auth_gate.exec_policy.safe_prefixes,
        exec_deny_patterns=config.auth_gate.exec_policy.deny_patterns,
        notify_enabled=config.auth_gate.notify.enabled,
        notify_channel=config.auth_gate.notify.channel,
        notify_to=config.auth_gate.notify.to,
        approvers_enabled=config.auth_gate.approvers.enabled,
        approvers_allow_from=config.auth_gate.approvers.allow_from,
        resume_enabled=config.auth_gate.resume.enabled,
        revoke_deny_ttl_s=config.auth_gate.revoke_deny_ttl_s,
        notify_callback=notify_callback,
    )


# ============================================================================
# Gateway / Server
# ============================================================================


@app.command()
def gateway(
    port: int | None = typer.Option(None, "--port", "-p", help="Gateway status server port"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose output"),
):
    """Start the nanobot gateway."""
    from nanobot.config.loader import load_config, get_data_dir
    from nanobot.bus.queue import MessageBus
    from nanobot.providers.litellm_provider import LiteLLMProvider
    from nanobot.agent.loop import AgentLoop
    from nanobot.channels.manager import ChannelManager
    from nanobot.cron.service import CronService
    from nanobot.cron.types import CronJob
    from nanobot.gateway import GatewayStatusServer
    from nanobot.heartbeat.service import HeartbeatService
    from nanobot.runtime import resolve_gateway_status_port, resolve_whatsapp_bridge_url
    from nanobot.taskops import (
        HumanTaskNotifierService,
        TaskBoardRefreshService,
        TaskDispatcherService,
        TaskHub,
    )
    
    if verbose:
        import logging
        logging.basicConfig(level=logging.DEBUG)
    
    config = load_config()
    repo_root = Path(__file__).resolve().parents[2]
    resolved_port, isolated_port = resolve_gateway_status_port(
        repo_root=repo_root,
        cli_port=port,
        config_port=config.gateway.port,
    )

    status_host = config.gateway.host
    status_token = (
        os.getenv("NANOBOT_STATUS_TOKEN", "").strip() or config.gateway.status_token.strip()
    )
    if not status_token and status_host in {"0.0.0.0", "::"}:
        status_host = "127.0.0.1"
        console.print(
            "[yellow]Warning: Status API has no token; binding to 127.0.0.1 for safety[/yellow]"
        )

    if isolated_port:
        console.print(
            f"[cyan]i[/cyan] Port isolation enabled (b-nanobot): status port -> {resolved_port}"
        )
    console.print(f"{__logo__} Starting nanobot gateway on port {resolved_port}...")

    bridge_message, bridge_context, bridge_status = _load_b_nanobot_bridge(repo_root)

    if bridge_message:
        console.print(f"[green]✓[/green] {bridge_message}")

    toolchain_status = _load_toolchain(repo_root)
    if toolchain_status:
        console.print(
            "[green]✓[/green] Toolchain: "
            f"{toolchain_status['enabled']}/{toolchain_status['total']} enabled"
        )

    bridge_url, isolated_bridge = resolve_whatsapp_bridge_url(
        repo_root=repo_root,
        configured_url=config.channels.whatsapp.bridge_url,
    )
    if isolated_bridge:
        config.channels.whatsapp.bridge_url = bridge_url
        console.print(
            f"[cyan]i[/cyan] Port isolation enabled (b-nanobot): WhatsApp bridge -> {bridge_url}"
        )

    # Create components
    bus = MessageBus()
    auth_gate = _build_auth_gate(repo_root, config, notify_callback=bus.publish_outbound)
    auth_counts = auth_gate.counts()
    if config.auth_gate.enabled:
        console.print(
            "[green]✓[/green] AuthGate: enabled "
            f"(pending={auth_counts.get('pending', 0)}, "
            f"highRisk={','.join(sorted(auth_gate.high_risk_tools))}, "
            f"execPolicy={auth_gate.exec_policy_mode})"
        )
    else:
        console.print("[yellow]Warning: AuthGate disabled[/yellow]")
    
    # Create provider (supports OpenRouter, Anthropic, OpenAI, Bedrock)
    provider_name, api_key, api_base = config.get_provider()
    model = config.agents.defaults.model
    is_bedrock = model.startswith("bedrock/")

    if not api_key and not is_bedrock:
        console.print("[red]Error: No API key configured.[/red]")
        console.print("Set one in ~/.nanobot/config.json under providers.openrouter.apiKey")
        raise typer.Exit(1)
    
    provider = LiteLLMProvider(
        api_key=api_key,
        api_base=api_base,
        default_model=config.agents.defaults.model,
        provider_name=provider_name or None,
    )
    
    # Create agent
    agent = AgentLoop(
        bus=bus,
        provider=provider,
        workspace=config.workspace_path,
        model=config.agents.defaults.model,
        max_iterations=config.agents.defaults.max_tool_iterations,
        brave_api_key=config.tools.web.search.api_key or None,
        bridge_context=bridge_context,
        auth_gate=auth_gate,
    )
    
    # Create cron service
    async def on_cron_job(job: CronJob) -> str | None:
        """Execute a cron job through the agent."""
        response = await agent.process_direct(
            job.payload.message,
            session_key=f"cron:{job.id}"
        )
        # Optionally deliver to channel
        if job.payload.deliver and job.payload.to:
            from nanobot.bus.events import OutboundMessage
            await bus.publish_outbound(OutboundMessage(
                channel=job.payload.channel or "whatsapp",
                chat_id=job.payload.to,
                content=response or ""
            ))
        return response
    
    cron_store_path = get_data_dir() / "cron" / "jobs.json"
    cron = CronService(cron_store_path, on_job=on_cron_job)
    
    # Create heartbeat service
    async def on_heartbeat(prompt: str) -> str:
        """Execute heartbeat through the agent."""
        return await agent.process_direct(prompt, session_key="heartbeat")
    
    heartbeat = HeartbeatService(
        workspace=config.workspace_path,
        on_heartbeat=on_heartbeat,
        interval_s=30 * 60,  # 30 minutes
        enabled=True
    )
    
    # Create channel manager
    channels = ChannelManager(config, bus)
    
    if channels.enabled_channels:
        console.print(f"[green]✓[/green] Channels enabled: {', '.join(channels.enabled_channels)}")
    else:
        console.print("[yellow]Warning: No channels enabled[/yellow]")
    
    cron_status = cron.status()
    if cron_status["jobs"] > 0:
        console.print(f"[green]✓[/green] Cron: {cron_status['jobs']} scheduled jobs")
    
    console.print(f"[green]✓[/green] Heartbeat: every 30m")

    task_hub: TaskHub | None = None
    task_dispatcher: TaskDispatcherService | None = None
    human_notifier: HumanTaskNotifierService | None = None
    board_refresher: TaskBoardRefreshService | None = None
    taskops_status: dict[str, Any] | None = None
    if config.taskops.enabled:
        try:
            task_hub = TaskHub.discover(repo_root)
            task_hub.ensure_files()
            board_path = task_hub.render_board()
            counts = task_hub.counts()
            taskops_status = {
                "enabled": True,
                "counts": counts,
                "tasksPath": str(task_hub.tasks_path),
                "boardPath": str(board_path),
            }
            console.print(
                "[green]✓[/green] TaskOps: "
                f"{counts.get('todo', 0)} todo, {counts.get('in_progress', 0)} in_progress"
            )

            async def run_taskops_task(prompt: str, session_key: str) -> str:
                return await agent.process_direct(prompt, session_key=session_key)

            task_dispatcher = TaskDispatcherService(
                task_hub,
                run_taskops_task,
                interval_s=config.taskops.dispatch_interval_s,
                max_tasks_per_tick=config.taskops.max_bot_tasks_per_tick,
            )

            human_notifier = HumanTaskNotifierService(
                task_hub,
                bus,
                enabled=config.taskops.human_notify.enabled,
                channel=config.taskops.human_notify.channel,
                to=config.taskops.human_notify.to,
                interval_s=config.taskops.human_notify.interval_s,
                min_renotify_s=config.taskops.human_notify.renotify_after_s,
            )
            board_refresher = TaskBoardRefreshService(
                task_hub,
                interval_s=config.taskops.board_refresh_interval_s,
            )
        except Exception as e:
            console.print(f"[yellow]Warning: TaskOps unavailable: {e}[/yellow]")
    else:
        taskops_status = {"enabled": False}

    def build_gateway_status() -> dict[str, Any]:
        taskops_live = taskops_status
        if task_hub and taskops_status and taskops_status.get("enabled"):
            taskops_live = {
                **taskops_status,
                "counts": task_hub.counts(),
            }
        auth_live = auth_gate.counts()
        return {
            "ok": True,
            "model": config.agents.defaults.model,
            "provider": provider_name or "unknown",
            "channels": channels.enabled_channels,
            "cronJobs": cron.status()["jobs"],
            "bridge": bridge_status,
            "toolchain": toolchain_status,
            "taskops": taskops_live,
            "authGate": {
                "enabled": config.auth_gate.enabled,
                "highRiskTools": sorted(auth_gate.high_risk_tools),
                "execPolicy": {
                    "mode": auth_gate.exec_policy_mode,
                    "safePrefixes": auth_gate.exec_safe_prefixes,
                },
                "approvers": {
                    "enabled": auth_gate.approvers_enabled,
                    "count": len(auth_gate.approvers_allow_from),
                },
                "resume": {
                    "enabled": auth_gate.resume_enabled,
                },
                "counts": auth_live,
            },
        }

    status_server = GatewayStatusServer(
        host=status_host,
        port=resolved_port,
        get_status=build_gateway_status,
        auth_token=status_token,
    )
    
    async def run():
        started = await status_server.start()
        if started:
            console.print(
                f"[green]✓[/green] Status API: http://{status_host}:{resolved_port}/health"
            )
            if status_token:
                console.print("[green]✓[/green] Status API auth: X-Status-Token enabled")

        try:
            if task_dispatcher:
                await task_dispatcher.start()
            if human_notifier:
                await human_notifier.start()
            if board_refresher:
                await board_refresher.start()
            await cron.start()
            await heartbeat.start()
            await asyncio.gather(
                agent.run(),
                channels.start_all(),
            )
        except KeyboardInterrupt:
            console.print("\nShutting down...")
        finally:
            heartbeat.stop()
            cron.stop()
            agent.stop()
            if human_notifier:
                await human_notifier.stop()
            if task_dispatcher:
                await task_dispatcher.stop()
            if board_refresher:
                await board_refresher.stop()
            await channels.stop_all()
            await status_server.stop()
    
    asyncio.run(run())




# ============================================================================
# Agent Commands
# ============================================================================


@app.command()
def agent(
    message: str = typer.Option(None, "--message", "-m", help="Message to send to the agent"),
    session_id: str = typer.Option("cli:default", "--session", "-s", help="Session ID"),
):
    """Interact with the agent directly."""
    from nanobot.config.loader import load_config
    from nanobot.bus.queue import MessageBus
    from nanobot.providers.litellm_provider import LiteLLMProvider
    from nanobot.agent.loop import AgentLoop
    
    config = load_config()
    repo_root = Path(__file__).resolve().parents[2]
    _, bridge_context, _ = _load_b_nanobot_bridge(repo_root)
    auth_gate = _build_auth_gate(repo_root, config)
    
    provider_name, api_key, api_base = config.get_provider()
    model = config.agents.defaults.model
    is_bedrock = model.startswith("bedrock/")

    if not api_key and not is_bedrock:
        console.print("[red]Error: No API key configured.[/red]")
        raise typer.Exit(1)

    bus = MessageBus()
    provider = LiteLLMProvider(
        api_key=api_key,
        api_base=api_base,
        default_model=config.agents.defaults.model,
        provider_name=provider_name or None,
    )
    
    agent_loop = AgentLoop(
        bus=bus,
        provider=provider,
        workspace=config.workspace_path,
        brave_api_key=config.tools.web.search.api_key or None,
        bridge_context=bridge_context,
        auth_gate=auth_gate,
    )
    
    if message:
        # Single message mode
        async def run_once():
            response = await agent_loop.process_direct(message, session_id)
            console.print(f"\n{__logo__} {response}")
        
        asyncio.run(run_once())
    else:
        # Interactive mode
        console.print(f"{__logo__} Interactive mode (Ctrl+C to exit)\n")
        
        async def run_interactive():
            while True:
                try:
                    user_input = console.input("[bold blue]You:[/bold blue] ")
                    if not user_input.strip():
                        continue
                    
                    response = await agent_loop.process_direct(user_input, session_id)
                    console.print(f"\n{__logo__} {response}\n")
                except KeyboardInterrupt:
                    console.print("\nGoodbye!")
                    break
        
        asyncio.run(run_interactive())


# ============================================================================
# Channel Commands
# ============================================================================


channels_app = typer.Typer(help="Manage channels")
app.add_typer(channels_app, name="channels")


@channels_app.command("status")
def channels_status():
    """Show channel status."""
    from nanobot.config.loader import load_config

    config = load_config()

    table = Table(title="Channel Status")
    table.add_column("Channel", style="cyan")
    table.add_column("Enabled", style="green")
    table.add_column("Configuration", style="yellow")

    # WhatsApp
    wa = config.channels.whatsapp
    table.add_row(
        "WhatsApp",
        "✓" if wa.enabled else "✗",
        wa.bridge_url
    )

    # Telegram
    tg = config.channels.telegram
    tg_config = f"token: {tg.token[:10]}..." if tg.token else "[dim]not configured[/dim]"
    table.add_row(
        "Telegram",
        "✓" if tg.enabled else "✗",
        tg_config
    )

    console.print(table)


def _get_bridge_dir() -> Path:
    """Get the bridge directory, setting it up if needed."""
    import shutil
    import subprocess
    
    # User's bridge location
    user_bridge = Path.home() / ".nanobot" / "bridge"
    
    # Check if already built
    if (user_bridge / "dist" / "index.js").exists():
        return user_bridge
    
    # Check for npm
    if not shutil.which("npm"):
        console.print("[red]npm not found. Please install Node.js >= 18.[/red]")
        raise typer.Exit(1)
    
    # Find source bridge: first check package data, then source dir
    pkg_bridge = Path(__file__).parent / "bridge"  # nanobot/bridge (installed)
    src_bridge = Path(__file__).parent.parent.parent / "bridge"  # repo root/bridge (dev)
    
    source = None
    if (pkg_bridge / "package.json").exists():
        source = pkg_bridge
    elif (src_bridge / "package.json").exists():
        source = src_bridge
    
    if not source:
        console.print("[red]Bridge source not found.[/red]")
        console.print("Try reinstalling: pip install --force-reinstall nanobot")
        raise typer.Exit(1)
    
    console.print(f"{__logo__} Setting up bridge...")
    
    # Copy to user directory
    user_bridge.parent.mkdir(parents=True, exist_ok=True)
    if user_bridge.exists():
        shutil.rmtree(user_bridge)
    shutil.copytree(source, user_bridge, ignore=shutil.ignore_patterns("node_modules", "dist"))
    
    # Install and build
    try:
        console.print("  Installing dependencies...")
        subprocess.run(["npm", "install"], cwd=user_bridge, check=True, capture_output=True)
        
        console.print("  Building...")
        subprocess.run(["npm", "run", "build"], cwd=user_bridge, check=True, capture_output=True)
        
        console.print("[green]✓[/green] Bridge ready\n")
    except subprocess.CalledProcessError as e:
        console.print(f"[red]Build failed: {e}[/red]")
        if e.stderr:
            console.print(f"[dim]{e.stderr.decode()[:500]}[/dim]")
        raise typer.Exit(1)
    
    return user_bridge


@channels_app.command("login")
def channels_login():
    """Link device via QR code."""
    import subprocess
    
    bridge_dir = _get_bridge_dir()
    
    console.print(f"{__logo__} Starting bridge...")
    console.print("Scan the QR code to connect.\n")
    
    try:
        subprocess.run(["npm", "start"], cwd=bridge_dir, check=True)
    except subprocess.CalledProcessError as e:
        console.print(f"[red]Bridge failed: {e}[/red]")
    except FileNotFoundError:
        console.print("[red]npm not found. Please install Node.js.[/red]")


# ============================================================================
# Cron Commands
# ============================================================================

cron_app = typer.Typer(help="Manage scheduled tasks")
app.add_typer(cron_app, name="cron")


@cron_app.command("list")
def cron_list(
    all: bool = typer.Option(False, "--all", "-a", help="Include disabled jobs"),
):
    """List scheduled jobs."""
    from nanobot.config.loader import get_data_dir
    from nanobot.cron.service import CronService
    
    store_path = get_data_dir() / "cron" / "jobs.json"
    service = CronService(store_path)
    
    jobs = service.list_jobs(include_disabled=all)
    
    if not jobs:
        console.print("No scheduled jobs.")
        return
    
    table = Table(title="Scheduled Jobs")
    table.add_column("ID", style="cyan")
    table.add_column("Name")
    table.add_column("Schedule")
    table.add_column("Status")
    table.add_column("Next Run")
    
    import time
    for job in jobs:
        # Format schedule
        if job.schedule.kind == "every":
            sched = f"every {(job.schedule.every_ms or 0) // 1000}s"
        elif job.schedule.kind == "cron":
            sched = job.schedule.expr or ""
        else:
            sched = "one-time"
        
        # Format next run
        next_run = ""
        if job.state.next_run_at_ms:
            next_time = time.strftime("%Y-%m-%d %H:%M", time.localtime(job.state.next_run_at_ms / 1000))
            next_run = next_time
        
        status = "[green]enabled[/green]" if job.enabled else "[dim]disabled[/dim]"
        
        table.add_row(job.id, job.name, sched, status, next_run)
    
    console.print(table)


@cron_app.command("add")
def cron_add(
    name: str = typer.Option(..., "--name", "-n", help="Job name"),
    message: str = typer.Option(..., "--message", "-m", help="Message for agent"),
    every: int = typer.Option(None, "--every", "-e", help="Run every N seconds"),
    cron_expr: str = typer.Option(None, "--cron", "-c", help="Cron expression (e.g. '0 9 * * *')"),
    at: str = typer.Option(None, "--at", help="Run once at time (ISO format)"),
    deliver: bool = typer.Option(False, "--deliver", "-d", help="Deliver response to channel"),
    to: str = typer.Option(None, "--to", help="Recipient for delivery"),
    channel: str = typer.Option(None, "--channel", help="Channel for delivery (e.g. 'telegram', 'whatsapp')"),
):
    """Add a scheduled job."""
    from nanobot.config.loader import get_data_dir
    from nanobot.cron.service import CronService
    from nanobot.cron.types import CronSchedule
    
    # Determine schedule type
    if every:
        schedule = CronSchedule(kind="every", every_ms=every * 1000)
    elif cron_expr:
        schedule = CronSchedule(kind="cron", expr=cron_expr)
    elif at:
        import datetime
        dt = datetime.datetime.fromisoformat(at)
        schedule = CronSchedule(kind="at", at_ms=int(dt.timestamp() * 1000))
    else:
        console.print("[red]Error: Must specify --every, --cron, or --at[/red]")
        raise typer.Exit(1)
    
    store_path = get_data_dir() / "cron" / "jobs.json"
    service = CronService(store_path)
    
    job = service.add_job(
        name=name,
        schedule=schedule,
        message=message,
        deliver=deliver,
        to=to,
        channel=channel,
    )
    
    console.print(f"[green]✓[/green] Added job '{job.name}' ({job.id})")


@cron_app.command("remove")
def cron_remove(
    job_id: str = typer.Argument(..., help="Job ID to remove"),
):
    """Remove a scheduled job."""
    from nanobot.config.loader import get_data_dir
    from nanobot.cron.service import CronService
    
    store_path = get_data_dir() / "cron" / "jobs.json"
    service = CronService(store_path)
    
    if service.remove_job(job_id):
        console.print(f"[green]✓[/green] Removed job {job_id}")
    else:
        console.print(f"[red]Job {job_id} not found[/red]")


@cron_app.command("enable")
def cron_enable(
    job_id: str = typer.Argument(..., help="Job ID"),
    disable: bool = typer.Option(False, "--disable", help="Disable instead of enable"),
):
    """Enable or disable a job."""
    from nanobot.config.loader import get_data_dir
    from nanobot.cron.service import CronService
    
    store_path = get_data_dir() / "cron" / "jobs.json"
    service = CronService(store_path)
    
    job = service.enable_job(job_id, enabled=not disable)
    if job:
        status = "disabled" if disable else "enabled"
        console.print(f"[green]✓[/green] Job '{job.name}' {status}")
    else:
        console.print(f"[red]Job {job_id} not found[/red]")


@cron_app.command("run")
def cron_run(
    job_id: str = typer.Argument(..., help="Job ID to run"),
    force: bool = typer.Option(False, "--force", "-f", help="Run even if disabled"),
):
    """Manually run a job."""
    from nanobot.config.loader import get_data_dir
    from nanobot.cron.service import CronService
    
    store_path = get_data_dir() / "cron" / "jobs.json"
    service = CronService(store_path)
    
    async def run():
        return await service.run_job(job_id, force=force)
    
    if asyncio.run(run()):
        console.print(f"[green]✓[/green] Job executed")
    else:
        console.print(f"[red]Failed to run job {job_id}[/red]")


# ============================================================================
# Toolchain Commands
# ============================================================================

toolchain_app = typer.Typer(help="Manage toolchain capability registry")
app.add_typer(toolchain_app, name="toolchain")


@toolchain_app.command("status")
def toolchain_status():
    """Show toolchain registry status."""
    from nanobot.b_nanobot_bridge import ToolchainRegistry

    repo_root = Path(__file__).resolve().parents[2]
    registry = ToolchainRegistry.discover(repo_root)
    snapshot = registry.snapshot()

    table = Table(title="Toolchain Registry")
    table.add_column("ID", style="cyan")
    table.add_column("Category")
    table.add_column("Enabled")
    table.add_column("Auth Ref", style="yellow")
    table.add_column("Health")

    for tool in snapshot.get("tools", []):
        health = (tool.get("lastHealth") or {}).get("status", "unknown")
        table.add_row(
            tool.get("id", ""),
            tool.get("category", ""),
            "✓" if tool.get("enabled") else "✗",
            tool.get("authRef", ""),
            health,
        )

    console.print(table)
    console.print(
        f"[dim]Summary: {snapshot['enabled']}/{snapshot['total']} enabled "
        f"(dir={registry.toolchain_dir})[/dim]"
    )


@toolchain_app.command("check")
def toolchain_check(
    tool_id: str = typer.Option(
        None,
        "--tool",
        "-t",
        help="Check only one tool id (default: check all enabled tools)",
    ),
    timeout: int = typer.Option(8, "--timeout", help="Health check timeout (seconds)"),
):
    """Run toolchain health checks and update registry."""
    from nanobot.b_nanobot_bridge import ToolchainRegistry

    repo_root = Path(__file__).resolve().parents[2]
    registry = ToolchainRegistry.discover(repo_root)
    target = {tool_id} if tool_id else None
    results = registry.run_health_checks(target_ids=target, timeout_s=timeout)

    if not results:
        console.print("[yellow]No tool matched for health check[/yellow]")
        return

    table = Table(title="Toolchain Health Check")
    table.add_column("ID", style="cyan")
    table.add_column("Status")
    table.add_column("Detail")
    for row in results:
        table.add_row(row["id"], row["status"], row["detail"])
    console.print(table)


# ============================================================================
# TaskOps Commands
# ============================================================================

taskops_app = typer.Typer(help="Manage task pool and daily board")
app.add_typer(taskops_app, name="taskops")


@taskops_app.command("list")
def taskops_list(
    status: str = typer.Option(None, "--status", help="Filter by status"),
    owner: str = typer.Option(None, "--owner", help="Filter by owner type (human|bot)"),
):
    """List task hub tasks."""
    from nanobot.taskops import TaskHub

    repo_root = Path(__file__).resolve().parents[2]
    hub = TaskHub.discover(repo_root)
    tasks = hub.list_tasks(status=status, owner_type=owner)

    if not tasks:
        console.print("No tasks.")
        return

    table = Table(title="TaskOps")
    table.add_column("ID", style="cyan")
    table.add_column("Title")
    table.add_column("Owner")
    table.add_column("Status")
    table.add_column("Priority")
    table.add_column("Project")
    for task in tasks:
        table.add_row(
            task.get("id", ""),
            task.get("title", ""),
            task.get("ownerType", ""),
            task.get("status", ""),
            str(task.get("priority", "")),
            task.get("project", "") or "-",
        )
    console.print(table)


@taskops_app.command("add")
def taskops_add(
    title: str = typer.Option(..., "--title", "-t", help="Task title"),
    owner_type: str = typer.Option("bot", "--owner-type", "-o", help="human or bot"),
    owner_id: str = typer.Option("", "--owner-id", help="Owner identifier"),
    project: str = typer.Option("", "--project", "-p", help="Project id/name"),
    priority: int = typer.Option(3, "--priority", help="Priority (1=highest)"),
    difficulty: int = typer.Option(3, "--difficulty", help="Difficulty (1-5)"),
    description: str = typer.Option("", "--description", "-d", help="Task description"),
    acceptance: str = typer.Option("", "--acceptance", "-a", help="Acceptance criteria"),
    depends_on: str = typer.Option(
        "",
        "--depends-on",
        help="Comma separated dependency task ids",
    ),
):
    """Create a task in task hub."""
    from nanobot.taskops import TaskHub

    dep_ids = [item.strip() for item in depends_on.split(",") if item.strip()]
    repo_root = Path(__file__).resolve().parents[2]
    hub = TaskHub.discover(repo_root)
    task = hub.add_task(
        title=title,
        owner_type=owner_type,
        owner_id=owner_id,
        priority=priority,
        difficulty=difficulty,
        project=project,
        description=description,
        acceptance=acceptance,
        depends_on=dep_ids,
    )
    board = hub.render_board()
    console.print(f"[green]✓[/green] Task created: {task['id']}")
    console.print(f"[dim]Board: {board}[/dim]")


@taskops_app.command("update")
def taskops_update(
    task_id: str = typer.Argument(..., help="Task id"),
    status: str = typer.Option(None, "--status", help="todo|in_progress|blocked|done|failed"),
    owner_type: str = typer.Option(None, "--owner-type", help="human|bot"),
    owner_id: str = typer.Option(None, "--owner-id", help="Owner id"),
    priority: int = typer.Option(None, "--priority", help="Priority"),
    note: str = typer.Option(None, "--note", help="Update summary / note"),
):
    """Update task fields."""
    from nanobot.taskops import TaskHub

    repo_root = Path(__file__).resolve().parents[2]
    hub = TaskHub.discover(repo_root)
    updated = hub.update_task(
        task_id,
        status=status,
        ownerType=owner_type,
        ownerId=owner_id,
        priority=priority,
        lastResult=note,
    )
    if not updated:
        console.print(f"[red]Task not found: {task_id}[/red]")
        raise typer.Exit(1)
    board = hub.render_board()
    console.print(f"[green]✓[/green] Task updated: {task_id}")
    console.print(f"[dim]Board: {board}[/dim]")


@taskops_app.command("board")
def taskops_board(
    date: str = typer.Option(None, "--date", help="YYYY-MM-DD (default: today)"),
):
    """Regenerate task board markdown."""
    from nanobot.taskops import TaskHub

    repo_root = Path(__file__).resolve().parents[2]
    hub = TaskHub.discover(repo_root)
    board = hub.render_board(date)
    console.print(f"[green]✓[/green] Board generated: {board}")


# ============================================================================
# Auth Commands
# ============================================================================

auth_app = typer.Typer(help="Manage high-risk tool authorization requests")
app.add_typer(auth_app, name="auth")


@auth_app.command("list")
def auth_list(
    status: str = typer.Option(
        "pending",
        "--status",
        "-s",
        help="pending|approved|rejected|consumed|expired|all",
    ),
    limit: int = typer.Option(30, "--limit", "-n", help="Maximum rows to display"),
):
    """List authorization requests."""
    from nanobot.config.loader import load_config

    repo_root = Path(__file__).resolve().parents[2]
    config = load_config()
    auth_gate = _build_auth_gate(repo_root, config)

    requested_status = None if status == "all" else status
    rows = auth_gate.list_requests(status=requested_status, limit=limit)
    counts = auth_gate.counts()

    if not rows:
        console.print("No authorization requests.")
        console.print(f"[dim]counts={counts}[/dim]")
        return

    table = Table(title="Auth Requests")
    table.add_column("ID", style="cyan")
    table.add_column("Status")
    table.add_column("Tool")
    table.add_column("Session")
    table.add_column("Expires")
    table.add_column("Updated")
    for row in rows:
        table.add_row(
            str(row.get("id", "")),
            str(row.get("status", "")),
            str(row.get("tool", "")),
            str(row.get("sessionKey", "")),
            str(row.get("expiresAt", "")),
            str(row.get("updatedAt", "")),
        )
    console.print(table)
    console.print(f"[dim]counts={counts}[/dim]")


@auth_app.command("approve")
def auth_approve(
    request_id: str = typer.Argument(..., help="Authorization request id"),
    by: str = typer.Option("manual", "--by", help="Approver identity"),
    scope: str = typer.Option("once", "--scope", help="once|session|ttl|always"),
    ttl: str = typer.Option("", "--ttl", help="TTL duration for --scope ttl, e.g. 15m/2h"),
):
    """Approve a pending authorization request."""
    from nanobot.config.loader import load_config

    repo_root = Path(__file__).resolve().parents[2]
    config = load_config()
    auth_gate = _build_auth_gate(repo_root, config)
    if not auth_gate.is_approver_allowed(by, aliases=[by]):
        console.print(f"[red]Approver is not allowed by ACL: {by}[/red]")
        auth_gate.audit_event(
            event="approver_denied",
            request_id=request_id,
            payload={"approver": by, "entrypoint": "cli"},
        )
        raise typer.Exit(1)
    try:
        row = auth_gate.approve(request_id, approver=by, scope=scope, ttl=ttl)
    except ValueError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)
    if not row:
        console.print(f"[red]Auth request not found: {request_id}[/red]")
        raise typer.Exit(1)
    console.print(
        f"[green]✓[/green] Approved {request_id} "
        f"(status={row.get('status')}, tool={row.get('tool')}, scope={row.get('approvalScope', 'once')})"
    )


@auth_app.command("reject")
def auth_reject(
    request_id: str = typer.Argument(..., help="Authorization request id"),
    by: str = typer.Option("manual", "--by", help="Approver identity"),
    reason: str = typer.Option("", "--reason", "-r", help="Reject reason"),
):
    """Reject a pending authorization request."""
    from nanobot.config.loader import load_config

    repo_root = Path(__file__).resolve().parents[2]
    config = load_config()
    auth_gate = _build_auth_gate(repo_root, config)
    if not auth_gate.is_approver_allowed(by, aliases=[by]):
        console.print(f"[red]Approver is not allowed by ACL: {by}[/red]")
        auth_gate.audit_event(
            event="approver_denied",
            request_id=request_id,
            payload={"approver": by, "entrypoint": "cli"},
        )
        raise typer.Exit(1)
    row = auth_gate.reject(request_id, approver=by, reason=reason)
    if not row:
        console.print(f"[red]Auth request not found: {request_id}[/red]")
        raise typer.Exit(1)
    console.print(
        f"[yellow]✓[/yellow] Rejected {request_id} "
        f"(status={row.get('status')}, tool={row.get('tool')})"
    )


@auth_app.command("rules")
def auth_rules(
    status: str = typer.Option("active", "--status", "-s", help="active|expired|revoked|all"),
    limit: int = typer.Option(30, "--limit", "-n", help="Maximum rows to display"),
):
    """List approval scope rules."""
    from nanobot.config.loader import load_config

    repo_root = Path(__file__).resolve().parents[2]
    config = load_config()
    auth_gate = _build_auth_gate(repo_root, config)
    rows = auth_gate.list_rules(status=status, limit=limit)
    if not rows:
        console.print("No authorization rules.")
        return
    table = Table(title="Auth Rules")
    table.add_column("ID", style="cyan")
    table.add_column("Status")
    table.add_column("Scope")
    table.add_column("Tool")
    table.add_column("Expires")
    table.add_column("Source")
    for row in rows:
        table.add_row(
            str(row.get("id", "")),
            str(row.get("status", "")),
            str(row.get("scope", "")),
            str(row.get("tool", "")),
            str(row.get("expiresAt", "")),
            str(row.get("sourceRequestId", "")),
        )
    console.print(table)


@auth_app.command("revoke")
def auth_revoke(
    rule_id: str = typer.Argument(..., help="Rule id"),
    by: str = typer.Option("manual", "--by", help="Approver identity"),
):
    """Revoke an active approval scope rule."""
    from nanobot.config.loader import load_config

    repo_root = Path(__file__).resolve().parents[2]
    config = load_config()
    auth_gate = _build_auth_gate(repo_root, config)
    if not auth_gate.is_approver_allowed(by, aliases=[by]):
        console.print(f"[red]Approver is not allowed by ACL: {by}[/red]")
        auth_gate.audit_event(
            event="approver_denied",
            request_id="",
            payload={"approver": by, "entrypoint": "cli", "ruleId": rule_id},
        )
        raise typer.Exit(1)
    row = auth_gate.revoke_rule(rule_id, revoked_by=by)
    if not row:
        console.print(f"[red]Auth rule not found: {rule_id}[/red]")
        raise typer.Exit(1)
    console.print(
        f"[yellow]✓[/yellow] Revoked {rule_id} "
        f"(status={row.get('status')}, scope={row.get('scope')}, tool={row.get('tool')})"
    )


# ============================================================================
# Status Commands
# ============================================================================


@app.command()
def status():
    """Show nanobot status."""
    from nanobot.config.loader import load_config, get_config_path
    from nanobot.utils.helpers import get_workspace_path
    
    config_path = get_config_path()
    workspace = get_workspace_path()
    
    console.print(f"{__logo__} nanobot Status\n")
    
    console.print(f"Config: {config_path} {'[green]✓[/green]' if config_path.exists() else '[red]✗[/red]'}")
    console.print(f"Workspace: {workspace} {'[green]✓[/green]' if workspace.exists() else '[red]✗[/red]'}")
    
    if config_path.exists():
        config = load_config()
        console.print(f"Model: {config.agents.defaults.model}")
        
        # Check API keys
        has_openrouter = bool(config.providers.openrouter.api_key)
        has_anthropic = bool(config.providers.anthropic.api_key)
        has_openai = bool(config.providers.openai.api_key)
        has_gemini = bool(config.providers.gemini.api_key)
        has_vllm = bool(config.providers.vllm.api_base)
        
        console.print(f"OpenRouter API: {'[green]✓[/green]' if has_openrouter else '[dim]not set[/dim]'}")
        console.print(f"Anthropic API: {'[green]✓[/green]' if has_anthropic else '[dim]not set[/dim]'}")
        console.print(f"OpenAI API: {'[green]✓[/green]' if has_openai else '[dim]not set[/dim]'}")
        console.print(f"Gemini API: {'[green]✓[/green]' if has_gemini else '[dim]not set[/dim]'}")
        vllm_status = f"[green]✓ {config.providers.vllm.api_base}[/green]" if has_vllm else "[dim]not set[/dim]"
        console.print(f"vLLM/Local: {vllm_status}")
        console.print(f"TaskOps: {'[green]enabled[/green]' if config.taskops.enabled else '[dim]disabled[/dim]'}")
        console.print(
            f"AuthGate: {'[green]enabled[/green]' if config.auth_gate.enabled else '[dim]disabled[/dim]'}"
        )


if __name__ == "__main__":
    app()
