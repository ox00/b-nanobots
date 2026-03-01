"""High-risk tool authorization gate with pending approvals and audit logs."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from nanobot.bus.events import OutboundMessage

POLICY_VERSION = 1
RULES_VERSION = 1
DEFAULT_REVOKE_DENY_TTL_S = 120
_DURATION_RE = re.compile(r"^\s*(\d+)\s*([smhdSMHD]?)\s*$")
_DURATION_MULTIPLIER = {
    "": 1,
    "s": 1,
    "m": 60,
    "h": 3600,
    "d": 86400,
}
DEFAULT_EXEC_SAFE_PREFIXES = [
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

DEFAULT_EXEC_DENY_PATTERNS = [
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

DEFAULT_HIGH_RISK_TOOLS = ["exec"]


def _utc_now() -> datetime:
    # Keep timestamps in machine local timezone for operator readability.
    return datetime.now().astimezone()


def _utc_now_str() -> str:
    return _utc_now().replace(microsecond=0).isoformat()


def _to_utc_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=datetime.now().astimezone().tzinfo)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def _normalize_params(params: dict[str, Any]) -> str:
    return json.dumps(params or {}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _params_hash(params: dict[str, Any]) -> str:
    payload = _normalize_params(params)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def _params_preview(params: dict[str, Any], max_len: int = 400) -> str:
    preview = _normalize_params(params)
    if len(preview) <= max_len:
        return preview
    return preview[: max_len - 32] + "...(truncated)"


def _read_dict(payload: dict[str, Any], *keys: str) -> dict[str, Any]:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, dict):
            return value
    return {}


def _read_list(payload: dict[str, Any], *keys: str) -> list[str]:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
    return []


def _read_str(payload: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _read_bool(payload: dict[str, Any], *keys: str) -> bool | None:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, bool):
            return value
    return None


def _read_int(payload: dict[str, Any], *keys: str) -> int | None:
    for key in keys:
        value = payload.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            raw = value.strip()
            if raw.isdigit():
                return int(raw)
    return None


def _parse_duration_seconds(raw: str) -> int | None:
    value = (raw or "").strip()
    if not value:
        return None
    matched = _DURATION_RE.match(value)
    if not matched:
        return None
    count = int(matched.group(1))
    unit = matched.group(2).lower()
    multiplier = _DURATION_MULTIPLIER.get(unit)
    if not multiplier:
        return None
    return count * multiplier


def _load_policy(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    version = data.get("version")
    if version not in {None, POLICY_VERSION}:
        return {}
    return data


@dataclass
class AuthDecision:
    """Authorization result for a single tool call."""

    allowed: bool
    message: str = ""
    request_id: str = ""


class AuthGate:
    """Authorization gate for high-risk tools."""

    def __init__(
        self,
        auth_dir: Path,
        *,
        enabled: bool = True,
        high_risk_tools: set[str] | None = None,
        approval_ttl_s: int = 30 * 60,
        exec_policy_mode: str = "balanced",
        exec_safe_prefixes: list[str] | None = None,
        exec_deny_patterns: list[str] | None = None,
        notify_enabled: bool = False,
        notify_channel: str = "telegram",
        notify_to: str = "",
        approvers_enabled: bool = False,
        approvers_allow_from: list[str] | None = None,
        resume_enabled: bool = True,
        revoke_deny_ttl_s: int = DEFAULT_REVOKE_DENY_TTL_S,
        notify_callback: Callable[[OutboundMessage], Awaitable[None]] | None = None,
    ):
        self.auth_dir = auth_dir
        self.policy_path = auth_dir / "policy.json"
        self.rules_path = auth_dir / "rules.json"
        self.pending_path = auth_dir / "pending_auth.json"
        self.audit_path = auth_dir / "audit_auth.jsonl"
        self.lock_path = auth_dir / ".auth.lock"
        self.enabled = enabled
        self.high_risk_tools = set(high_risk_tools or DEFAULT_HIGH_RISK_TOOLS)
        self.approval_ttl_s = max(60, int(approval_ttl_s))
        self.exec_policy_mode = (exec_policy_mode or "balanced").strip().lower()
        if self.exec_policy_mode not in {"strict", "balanced", "off"}:
            self.exec_policy_mode = "balanced"
        safe_prefixes = exec_safe_prefixes if exec_safe_prefixes is not None else DEFAULT_EXEC_SAFE_PREFIXES
        deny_patterns = exec_deny_patterns if exec_deny_patterns is not None else DEFAULT_EXEC_DENY_PATTERNS
        self.exec_safe_prefixes = [str(item).strip() for item in safe_prefixes if str(item).strip()]
        self.exec_deny_patterns = [str(item).strip() for item in deny_patterns if str(item).strip()]
        self._compiled_exec_deny = []
        for pattern in self.exec_deny_patterns:
            try:
                self._compiled_exec_deny.append(re.compile(pattern, re.IGNORECASE))
            except re.error:
                continue
        self.notify_enabled = bool(notify_enabled)
        self.notify_channel = notify_channel.strip() or "telegram"
        self.notify_to = notify_to.strip()
        self.approvers_enabled = bool(approvers_enabled)
        self.approvers_allow_from = {
            item.strip()
            for item in (approvers_allow_from or [])
            if isinstance(item, str) and item.strip()
        }
        self.resume_enabled = bool(resume_enabled)
        self.revoke_deny_ttl_s = max(10, int(revoke_deny_ttl_s))
        self.notify_callback = notify_callback
        self._lock = threading.RLock()

    @classmethod
    def discover(
        cls,
        repo_root: Path,
        *,
        enabled: bool,
        high_risk_tools: list[str],
        approval_ttl_s: int,
        exec_policy_mode: str,
        exec_safe_prefixes: list[str],
        exec_deny_patterns: list[str],
        notify_enabled: bool,
        notify_channel: str,
        notify_to: str,
        approvers_enabled: bool,
        approvers_allow_from: list[str],
        resume_enabled: bool,
        revoke_deny_ttl_s: int,
        notify_callback: Callable[[OutboundMessage], Awaitable[None]] | None = None,
    ) -> "AuthGate":
        env_dir = os.getenv("B_NANOBOT_BRIDGE_AUTH_DIR")
        auth_dir = Path(env_dir).expanduser() if env_dir else repo_root / "b-nanobot-bridge" / "auth"
        policy = _load_policy(auth_dir / "policy.json")
        policy_high_risk = _read_list(policy, "highRiskTools", "high_risk_tools")
        policy_exec = _read_dict(policy, "execPolicy", "exec_policy")
        policy_mode = _read_str(policy_exec, "mode")
        policy_safe_prefixes = _read_list(policy_exec, "safePrefixes", "safe_prefixes")
        policy_deny_patterns = _read_list(policy_exec, "denyPatterns", "deny_patterns")
        policy_approvers = _read_dict(policy, "approvers")
        policy_approvers_enabled = _read_bool(policy_approvers, "enabled")
        policy_approvers_allow_from = _read_list(
            policy_approvers,
            "allowFrom",
            "allow_from",
        )
        policy_resume = _read_dict(policy, "resume")
        policy_resume_enabled = _read_bool(policy_resume, "enabled")
        policy_revoke_deny_ttl_s = _read_int(
            policy,
            "revokeDenyTtlS",
            "revoke_deny_ttl_s",
        )

        resolved_high_risk_tools = policy_high_risk or high_risk_tools
        resolved_exec_policy_mode = policy_mode or exec_policy_mode
        resolved_exec_safe_prefixes = policy_safe_prefixes or exec_safe_prefixes
        resolved_exec_deny_patterns = policy_deny_patterns or exec_deny_patterns
        resolved_approvers_enabled = (
            policy_approvers_enabled
            if policy_approvers_enabled is not None
            else approvers_enabled
        )
        resolved_approvers_allow_from = (
            policy_approvers_allow_from or approvers_allow_from
        )
        resolved_resume_enabled = (
            policy_resume_enabled if policy_resume_enabled is not None else resume_enabled
        )
        return cls(
            auth_dir,
            enabled=enabled,
            high_risk_tools=set(resolved_high_risk_tools),
            approval_ttl_s=approval_ttl_s,
            exec_policy_mode=resolved_exec_policy_mode,
            exec_safe_prefixes=resolved_exec_safe_prefixes,
            exec_deny_patterns=resolved_exec_deny_patterns,
            notify_enabled=notify_enabled,
            notify_channel=notify_channel,
            notify_to=notify_to,
            approvers_enabled=resolved_approvers_enabled,
            approvers_allow_from=resolved_approvers_allow_from,
            resume_enabled=resolved_resume_enabled,
            revoke_deny_ttl_s=policy_revoke_deny_ttl_s or revoke_deny_ttl_s,
            notify_callback=notify_callback,
        )

    def ensure_files(self) -> None:
        self.auth_dir.mkdir(parents=True, exist_ok=True)
        if not self.policy_path.exists():
            self.policy_path.write_text(
                json.dumps(self._build_policy_payload(), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        if not self.rules_path.exists():
            self.rules_path.write_text(
                json.dumps(_default_rules_store(), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        if not self.pending_path.exists():
            self.pending_path.write_text(
                json.dumps(_default_pending_store(), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        if not self.audit_path.exists():
            self.audit_path.touch()

    async def authorize_or_request(
        self,
        tool_name: str,
        params: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> AuthDecision:
        if not self.enabled:
            return AuthDecision(allowed=True)
        if not self._requires_approval(tool_name, params):
            return AuthDecision(allowed=True)

        ctx = context or {}
        session_key = str(ctx.get("sessionKey") or "")
        channel = str(ctx.get("channel") or "")
        chat_id = str(ctx.get("chatId") or "")
        sender_id = str(ctx.get("senderId") or "")
        subject_keys = self._build_subject_keys(channel=channel, sender_id=sender_id)
        resume_payload = self._read_resume_payload(ctx)
        params_digest = _params_hash(params)
        now = _utc_now()

        created_request: dict[str, Any] | None = None
        with self._io_lock():
            data = self._load_pending_unlocked()
            rules = self._load_rules_unlocked()
            changed = self._cleanup_expired_unlocked(data, now)
            changed = self._cleanup_expired_rules_unlocked(rules, now) or changed
            changed = self._cleanup_expired_deny_cache_unlocked(data, now) or changed

            deny_cache = self._find_deny_cache_hit_unlocked(
                data,
                tool_name=tool_name,
                params_hash=params_digest,
                session_key=session_key,
                subject_keys=subject_keys,
            )
            force_request = deny_cache is not None
            if deny_cache:
                self._append_audit_unlocked(
                    event="deny_cache_hit",
                    request_id=str(deny_cache.get("sourceRequestId") or ""),
                    payload={
                        "denyId": deny_cache.get("id"),
                        "tool": tool_name,
                        "sessionKey": session_key,
                        "paramsHash": params_digest,
                    },
                )

            if not force_request:
                matched_rule = self._find_matching_rule_unlocked(
                    rules,
                    tool_name=tool_name,
                    params_hash=params_digest,
                    session_key=session_key,
                    subject_keys=subject_keys,
                )
                if matched_rule:
                    self._append_audit_unlocked(
                        event="rule_allow",
                        request_id=str(matched_rule.get("sourceRequestId") or ""),
                        payload={
                            "ruleId": matched_rule.get("id"),
                            "scope": matched_rule.get("scope"),
                            "tool": tool_name,
                            "sessionKey": session_key,
                            "paramsHash": params_digest,
                        },
                    )
                    if changed:
                        self._save_pending_unlocked(data)
                        self._save_rules_unlocked(rules)
                    return AuthDecision(allowed=True)

            if not force_request:
                approved = self._find_approved_unlocked(
                    data,
                    tool_name=tool_name,
                    params_hash=params_digest,
                    session_key=session_key,
                )
                if approved:
                    scope = str(approved.get("approvalScope") or "once")
                    if scope in {"session", "ttl", "always"}:
                        approved = None
                    else:
                        approved["status"] = "consumed"
                        approved["consumedAt"] = _utc_now_str()
                        approved["updatedAt"] = _utc_now_str()
                        changed = True
                        self._append_audit_unlocked(
                            event="consumed",
                            request_id=approved["id"],
                            payload={
                                "tool": tool_name,
                                "sessionKey": session_key,
                                "paramsHash": params_digest,
                            },
                        )
                        if changed:
                            self._save_pending_unlocked(data)
                        return AuthDecision(allowed=True)

            existing = self._find_pending_unlocked(
                data,
                tool_name=tool_name,
                params_hash=params_digest,
                session_key=session_key,
            )
            if existing:
                existing["updatedAt"] = _utc_now_str()
                existing["expiresAt"] = (now + timedelta(seconds=self.approval_ttl_s)).replace(
                    microsecond=0
                ).isoformat().replace("+00:00", "Z")
                request_id = existing["id"]
                self._append_audit_unlocked(
                    event="pending_refreshed",
                    request_id=request_id,
                    payload={
                        "tool": tool_name,
                        "sessionKey": session_key,
                        "paramsHash": params_digest,
                    },
                )
                changed = True
            else:
                created_request = {
                    "id": f"auth-{uuid.uuid4().hex[:10]}",
                    "status": "pending",
                    "tool": tool_name,
                    "paramsHash": params_digest,
                    "paramsPreview": _params_preview(params),
                    "sessionKey": session_key,
                    "channel": channel,
                    "chatId": chat_id,
                    "senderId": sender_id,
                    "subjectKeys": subject_keys,
                    "resumePayload": resume_payload,
                    "createdAt": _utc_now_str(),
                    "updatedAt": _utc_now_str(),
                    "expiresAt": (now + timedelta(seconds=self.approval_ttl_s))
                    .replace(microsecond=0)
                    .isoformat()
                    .replace("+00:00", "Z"),
                    "approvedBy": "",
                    "approvedAt": None,
                    "rejectedBy": "",
                    "rejectedAt": None,
                    "rejectReason": "",
                }
                data.setdefault("requests", []).append(created_request)
                request_id = created_request["id"]
                self._append_audit_unlocked(
                    event="requested",
                    request_id=request_id,
                    payload={
                        "tool": tool_name,
                        "sessionKey": session_key,
                        "channel": channel,
                        "chatId": chat_id,
                        "paramsHash": params_digest,
                    },
                )
                changed = True

            if changed:
                self._save_pending_unlocked(data)
                self._save_rules_unlocked(rules)

        if created_request:
            try:
                await self._maybe_notify(created_request)
            except Exception:
                # Keep authorization flow stable even if async notification delivery fails.
                pass

        return AuthDecision(
            allowed=False,
            request_id=request_id,
            message=(
                f"AUTH_REQUIRED: tool '{tool_name}' is blocked by policy. "
                f"request_id={request_id}. "
                f"Run 'nanobot auth approve {request_id}' or 'nanobot auth reject {request_id}'."
            ),
        )

    def _requires_approval(self, tool_name: str, params: dict[str, Any]) -> bool:
        if tool_name not in self.high_risk_tools:
            return False
        if tool_name != "exec":
            return True
        return self._exec_requires_approval(params)

    def _exec_requires_approval(self, params: dict[str, Any]) -> bool:
        if self.exec_policy_mode == "off":
            return False
        if self.exec_policy_mode == "strict":
            return True

        command = str((params or {}).get("command") or "").strip()
        if not command:
            return True
        if len(command) > 400:
            return True
        if any(ch in command for ch in ("\n", "\r", "\x00")):
            return True
        if self._contains_shell_control_tokens(command):
            return True
        for rule in self._compiled_exec_deny:
            if rule.search(command):
                return True
        return not self._matches_safe_prefix(command)

    @staticmethod
    def _contains_shell_control_tokens(command: str) -> bool:
        return (
            "&&" in command
            or "||" in command
            or "$(" in command
            or "`" in command
            or "|" in command
            or ";" in command
            or ">" in command
            or "<" in command
        )

    def _matches_safe_prefix(self, command: str) -> bool:
        try:
            tokens = shlex.split(command, posix=True)
        except ValueError:
            return False
        if not tokens:
            return False

        normalized_tokens = [token.lower() for token in tokens]
        for prefix in self.exec_safe_prefixes:
            try:
                prefix_tokens = shlex.split(prefix, posix=True)
            except ValueError:
                continue
            if not prefix_tokens:
                continue
            prefix_norm = [token.lower() for token in prefix_tokens]
            if len(normalized_tokens) < len(prefix_norm):
                continue
            if normalized_tokens[: len(prefix_norm)] == prefix_norm:
                return True
        return False

    def list_requests(self, *, status: str | None = "pending", limit: int = 50) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]]
        with self._io_lock():
            data = self._load_pending_unlocked()
            changed = self._cleanup_expired_unlocked(data, _utc_now())
            rows = list(data.get("requests", []))
            if changed:
                self._save_pending_unlocked(data)
        if status:
            rows = [row for row in rows if row.get("status") == status]
        rows = sorted(rows, key=lambda item: item.get("createdAt", ""), reverse=True)
        return rows[: max(1, int(limit))]

    def counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        with self._io_lock():
            data = self._load_pending_unlocked()
            changed = self._cleanup_expired_unlocked(data, _utc_now())
            for row in data.get("requests", []):
                key = str(row.get("status", "unknown"))
                counts[key] = counts.get(key, 0) + 1
            if changed:
                self._save_pending_unlocked(data)
        counts["total"] = sum(v for k, v in counts.items() if k != "total")
        counts.setdefault("pending", 0)
        counts.setdefault("approved", 0)
        counts.setdefault("consumed", 0)
        counts.setdefault("rejected", 0)
        counts.setdefault("expired", 0)
        return counts

    def get_request(self, request_id: str) -> dict[str, Any] | None:
        with self._io_lock():
            data = self._load_pending_unlocked()
            changed = self._cleanup_expired_unlocked(data, _utc_now())
            target = self._find_by_id_unlocked(data, request_id)
            if changed:
                self._save_pending_unlocked(data)
            return dict(target) if target else None

    def approve(
        self,
        request_id: str,
        *,
        approver: str = "manual",
        scope: str = "once",
        ttl: str = "",
    ) -> dict[str, Any] | None:
        resolved_scope = (scope or "once").strip().lower()
        if resolved_scope not in {"once", "session", "ttl", "always"}:
            raise ValueError("scope must be one of: once, session, ttl, always")
        ttl_s = _parse_duration_seconds(ttl) if resolved_scope == "ttl" else None
        if resolved_scope == "ttl" and (ttl_s is None or ttl_s <= 0):
            raise ValueError("ttl scope requires valid duration, e.g. 5m/2h/1d")

        with self._io_lock():
            data = self._load_pending_unlocked()
            rules = self._load_rules_unlocked()
            changed = self._cleanup_expired_unlocked(data, _utc_now())
            changed = self._cleanup_expired_rules_unlocked(rules, _utc_now()) or changed
            target = self._find_by_id_unlocked(data, request_id)
            if not target:
                if changed:
                    self._save_pending_unlocked(data)
                    self._save_rules_unlocked(rules)
                return None
            if target.get("status") != "pending":
                if changed:
                    self._save_pending_unlocked(data)
                    self._save_rules_unlocked(rules)
                return dict(target)

            now = _utc_now()
            target["status"] = "approved"
            target["approvedBy"] = approver
            target["approvedAt"] = _utc_now_str()
            target["updatedAt"] = _utc_now_str()
            target["approvalScope"] = resolved_scope
            target["approvalTtl"] = ttl if resolved_scope == "ttl" else ""
            target["resumePending"] = bool(self.resume_enabled and target.get("resumePayload"))

            rule_id = ""
            if resolved_scope in {"session", "ttl", "always"}:
                rule = self._build_rule_from_request_unlocked(
                    target,
                    scope=resolved_scope,
                    ttl_s=ttl_s,
                    created_by=approver,
                    created_at=now,
                )
                rules.setdefault("rules", []).append(rule)
                rule_id = str(rule.get("id", ""))

            self._append_audit_unlocked(
                event="approved",
                request_id=request_id,
                payload={
                    "approvedBy": approver,
                    "scope": resolved_scope,
                    "ttl": ttl if resolved_scope == "ttl" else "",
                    "ruleId": rule_id,
                },
            )
            self._save_pending_unlocked(data)
            self._save_rules_unlocked(rules)
            return dict(target)

    def reject(
        self,
        request_id: str,
        *,
        approver: str = "manual",
        reason: str = "",
    ) -> dict[str, Any] | None:
        with self._io_lock():
            data = self._load_pending_unlocked()
            changed = self._cleanup_expired_unlocked(data, _utc_now())
            target = self._find_by_id_unlocked(data, request_id)
            if not target:
                if changed:
                    self._save_pending_unlocked(data)
                return None
            if target.get("status") != "pending":
                if changed:
                    self._save_pending_unlocked(data)
                return dict(target)
            target["status"] = "rejected"
            target["rejectedBy"] = approver
            target["rejectedAt"] = _utc_now_str()
            target["rejectReason"] = reason.strip()[:400]
            target["updatedAt"] = _utc_now_str()
            self._append_audit_unlocked(
                event="rejected",
                request_id=request_id,
                payload={"rejectedBy": approver, "reason": target["rejectReason"]},
            )
            self._save_pending_unlocked(data)
            return dict(target)

    def take_resume_payload(self, request_id: str) -> dict[str, Any] | None:
        if not self.resume_enabled:
            return None
        with self._io_lock():
            data = self._load_pending_unlocked()
            changed = self._cleanup_expired_unlocked(data, _utc_now())
            target = self._find_by_id_unlocked(data, request_id)
            if not target:
                if changed:
                    self._save_pending_unlocked(data)
                return None
            if target.get("status") not in {"approved", "consumed"}:
                if changed:
                    self._save_pending_unlocked(data)
                return None
            payload = target.get("resumePayload")
            if not isinstance(payload, dict) or not payload:
                if changed:
                    self._save_pending_unlocked(data)
                return None
            if target.get("resumeDispatchedAt"):
                if changed:
                    self._save_pending_unlocked(data)
                return None
            target["resumeDispatchedAt"] = _utc_now_str()
            target["updatedAt"] = _utc_now_str()
            self._append_audit_unlocked(
                event="resume_dispatched",
                request_id=request_id,
                payload={"tool": target.get("tool", ""), "sessionKey": target.get("sessionKey", "")},
            )
            self._save_pending_unlocked(data)
            return dict(payload)

    def list_rules(
        self,
        *,
        status: str = "active",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        with self._io_lock():
            rules = self._load_rules_unlocked()
            changed = self._cleanup_expired_rules_unlocked(rules, _utc_now())
            rows = list(rules.get("rules", []))
            if changed:
                self._save_rules_unlocked(rules)
        if status == "active":
            rows = [item for item in rows if item.get("status") == "active"]
        elif status == "expired":
            rows = [item for item in rows if item.get("status") == "expired"]
        elif status == "revoked":
            rows = [item for item in rows if item.get("status") == "revoked"]
        rows = sorted(rows, key=lambda item: item.get("createdAt", ""), reverse=True)
        return rows[: max(1, int(limit))]

    def revoke_rule(self, rule_id: str, *, revoked_by: str = "manual") -> dict[str, Any] | None:
        with self._io_lock():
            data = self._load_pending_unlocked()
            rules = self._load_rules_unlocked()
            changed = self._cleanup_expired_rules_unlocked(rules, _utc_now())
            changed = self._cleanup_expired_deny_cache_unlocked(data, _utc_now()) or changed
            target = self._find_rule_by_id_unlocked(rules, rule_id)
            if not target:
                if changed:
                    self._save_pending_unlocked(data)
                    self._save_rules_unlocked(rules)
                return None
            if target.get("status") != "active":
                if changed:
                    self._save_pending_unlocked(data)
                    self._save_rules_unlocked(rules)
                return dict(target)
            target["status"] = "revoked"
            target["revokedBy"] = revoked_by
            target["revokedAt"] = _utc_now_str()
            target["updatedAt"] = _utc_now_str()
            self._append_revoke_deny_cache_unlocked(data, target)
            self._append_audit_unlocked(
                event="rule_revoked",
                request_id=str(target.get("sourceRequestId") or ""),
                payload={"ruleId": rule_id, "revokedBy": revoked_by},
            )
            self._save_pending_unlocked(data)
            self._save_rules_unlocked(rules)
            return dict(target)

    def is_approver_allowed(self, approver: str, aliases: list[str] | None = None) -> bool:
        if not self.approvers_enabled:
            return True
        allow = self.approvers_allow_from
        if not allow:
            return False
        candidates = set(self._normalize_identity_candidates(approver))
        for alias in aliases or []:
            candidates.update(self._normalize_identity_candidates(alias))
        for candidate in candidates:
            if candidate in allow:
                return True
        return False

    def audit_event(self, *, event: str, request_id: str = "", payload: dict[str, Any] | None = None) -> None:
        with self._io_lock():
            self._append_audit_unlocked(
                event=event,
                request_id=request_id,
                payload=payload or {},
            )

    async def _maybe_notify(self, request: dict[str, Any]) -> None:
        if not self.notify_enabled:
            return
        if not self.notify_callback:
            return
        if not self.notify_to:
            return
        message = self._build_notify_message(request)
        await self.notify_callback(
            OutboundMessage(
                channel=self.notify_channel,
                chat_id=self.notify_to,
                content=message,
            )
        )

    def _build_notify_message(self, request: dict[str, Any]) -> str:
        request_id = request.get("id", "-")
        return (
            "【B-nanobot AuthGate】高风险操作待审批\n"
            f"- Request: `{request_id}`\n"
            f"- Tool: {request.get('tool', '-')}\n"
            f"- Session: {request.get('sessionKey', '-') or '-'}\n"
            f"- Expires: {request.get('expiresAt', '-')}\n"
            f"- Params: {request.get('paramsPreview', '')}\n"
            "请在控制台执行：\n"
            f"`nanobot auth approve {request_id} --scope once` 或 `nanobot auth reject {request_id}`\n"
            "也可在 Telegram 回复：\n"
            f"`/approve {request_id} once|session|ttl 15m|always` 或 `/reject {request_id} unsafe`"
        )

    def _build_policy_payload(self) -> dict[str, Any]:
        return {
            "version": POLICY_VERSION,
            "highRiskTools": sorted(self.high_risk_tools),
            "execPolicy": {
                "mode": self.exec_policy_mode,
                "safePrefixes": self.exec_safe_prefixes,
                "denyPatterns": self.exec_deny_patterns,
            },
            "approvers": {
                "enabled": self.approvers_enabled,
                "allowFrom": sorted(self.approvers_allow_from),
            },
            "resume": {
                "enabled": self.resume_enabled,
            },
            "revokeDenyTtlS": self.revoke_deny_ttl_s,
        }

    @contextmanager
    def _io_lock(self):
        with self._lock:
            self.ensure_files()
            self.lock_path.touch(exist_ok=True)
            with self.lock_path.open("a+", encoding="utf-8") as lock_file:
                try:
                    import fcntl

                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                except Exception:
                    pass
                try:
                    yield
                finally:
                    try:
                        import fcntl

                        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
                    except Exception:
                        pass

    def _load_pending_unlocked(self) -> dict[str, Any]:
        raw = self.pending_path.read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("pending_auth.json must be a JSON object")
        requests = data.get("requests")
        if not isinstance(requests, list):
            raise ValueError("pending_auth.json requests must be a list")
        deny_cache = data.get("denyCache")
        if deny_cache is None:
            data["denyCache"] = []
        elif not isinstance(deny_cache, list):
            raise ValueError("pending_auth.json denyCache must be a list")
        return data

    def _load_rules_unlocked(self) -> dict[str, Any]:
        raw = self.rules_path.read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("rules.json must be a JSON object")
        rules = data.get("rules")
        if not isinstance(rules, list):
            raise ValueError("rules.json rules must be a list")
        return data

    def _save_pending_unlocked(self, data: dict[str, Any]) -> None:
        data["updatedAt"] = _utc_now_str()
        temp_path = self.pending_path.with_suffix(".json.tmp")
        temp_path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        temp_path.replace(self.pending_path)

    def _save_rules_unlocked(self, data: dict[str, Any]) -> None:
        data["updatedAt"] = _utc_now_str()
        temp_path = self.rules_path.with_suffix(".json.tmp")
        temp_path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        temp_path.replace(self.rules_path)

    def _append_audit_unlocked(self, *, event: str, request_id: str, payload: dict[str, Any]) -> None:
        record = {
            "ts": _utc_now_str(),
            "event": event,
            "requestId": request_id,
            "payload": payload,
        }
        with self.audit_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _cleanup_expired_unlocked(self, data: dict[str, Any], now: datetime) -> bool:
        changed = False
        for row in data.get("requests", []):
            status = str(row.get("status", ""))
            if status not in {"pending", "approved"}:
                continue
            expires_at = _to_utc_dt(row.get("expiresAt"))
            if not expires_at:
                continue
            if now >= expires_at:
                row["status"] = "expired"
                row["updatedAt"] = _utc_now_str()
                self._append_audit_unlocked(
                    event="expired",
                    request_id=str(row.get("id", "")),
                    payload={"tool": row.get("tool", ""), "sessionKey": row.get("sessionKey", "")},
                )
                changed = True
        return changed

    def _cleanup_expired_rules_unlocked(self, data: dict[str, Any], now: datetime) -> bool:
        changed = False
        for row in data.get("rules", []):
            if row.get("status") != "active":
                continue
            expires_at = _to_utc_dt(row.get("expiresAt"))
            if expires_at and now >= expires_at:
                row["status"] = "expired"
                row["updatedAt"] = _utc_now_str()
                self._append_audit_unlocked(
                    event="rule_expired",
                    request_id=str(row.get("sourceRequestId") or ""),
                    payload={"ruleId": row.get("id"), "scope": row.get("scope")},
                )
                changed = True
        return changed

    def _cleanup_expired_deny_cache_unlocked(self, data: dict[str, Any], now: datetime) -> bool:
        changed = False
        rows = data.get("denyCache", [])
        kept: list[dict[str, Any]] = []
        for row in rows:
            expires_at = _to_utc_dt(str(row.get("expiresAt") or ""))
            if expires_at and now.astimezone(timezone.utc) >= expires_at:
                changed = True
                continue
            kept.append(row)
        if changed:
            data["denyCache"] = kept
        return changed

    def _find_pending_unlocked(
        self,
        data: dict[str, Any],
        *,
        tool_name: str,
        params_hash: str,
        session_key: str,
    ) -> dict[str, Any] | None:
        for row in data.get("requests", []):
            if row.get("status") != "pending":
                continue
            if row.get("tool") != tool_name:
                continue
            if row.get("paramsHash") != params_hash:
                continue
            if row.get("sessionKey", "") != session_key:
                continue
            return row
        return None

    def _find_approved_unlocked(
        self,
        data: dict[str, Any],
        *,
        tool_name: str,
        params_hash: str,
        session_key: str,
    ) -> dict[str, Any] | None:
        for row in data.get("requests", []):
            if row.get("status") != "approved":
                continue
            if row.get("tool") != tool_name:
                continue
            if row.get("paramsHash") != params_hash:
                continue
            if row.get("sessionKey", "") != session_key:
                continue
            return row
        return None

    def _find_matching_rule_unlocked(
        self,
        data: dict[str, Any],
        *,
        tool_name: str,
        params_hash: str,
        session_key: str,
        subject_keys: list[str],
    ) -> dict[str, Any] | None:
        for row in data.get("rules", []):
            if row.get("status") != "active":
                continue
            if row.get("tool") != tool_name:
                continue
            if row.get("paramsHash") != params_hash:
                continue
            scope = str(row.get("scope") or "once")
            if scope == "session":
                if row.get("sessionKey") != session_key:
                    continue
            else:
                principal = str(row.get("principal") or "")
                if principal and principal not in subject_keys:
                    continue
            return row
        return None

    def _find_deny_cache_hit_unlocked(
        self,
        data: dict[str, Any],
        *,
        tool_name: str,
        params_hash: str,
        session_key: str,
        subject_keys: list[str],
    ) -> dict[str, Any] | None:
        for row in data.get("denyCache", []):
            if row.get("tool") != tool_name:
                continue
            if row.get("paramsHash") != params_hash:
                continue
            deny_session = str(row.get("sessionKey") or "")
            if deny_session and deny_session == session_key:
                return row
            deny_principal = str(row.get("principal") or "")
            if deny_principal and deny_principal in subject_keys:
                return row
        return None

    def _find_by_id_unlocked(self, data: dict[str, Any], request_id: str) -> dict[str, Any] | None:
        for row in data.get("requests", []):
            if row.get("id") == request_id:
                return row
        return None

    def _find_rule_by_id_unlocked(self, data: dict[str, Any], rule_id: str) -> dict[str, Any] | None:
        for row in data.get("rules", []):
            if row.get("id") == rule_id:
                return row
        return None

    def _build_rule_from_request_unlocked(
        self,
        request: dict[str, Any],
        *,
        scope: str,
        ttl_s: int | None,
        created_by: str,
        created_at: datetime,
    ) -> dict[str, Any]:
        created_at_str = created_at.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        subject_keys = request.get("subjectKeys")
        principal = self._pick_rule_principal(
            subject_keys if isinstance(subject_keys, list) else [],
            session_key=str(request.get("sessionKey") or ""),
        )
        if not principal:
            principal = str(request.get("sessionKey", "")).strip()
        expires_at = None
        if scope == "ttl" and ttl_s:
            expires_at = (
                created_at + timedelta(seconds=max(1, ttl_s))
            ).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        return {
            "id": f"rule-{uuid.uuid4().hex[:10]}",
            "status": "active",
            "scope": scope,
            "tool": request.get("tool"),
            "paramsHash": request.get("paramsHash"),
            "sessionKey": request.get("sessionKey") if scope == "session" else "",
            "principal": "" if scope == "session" else principal,
            "sourceRequestId": request.get("id"),
            "createdAt": created_at_str,
            "updatedAt": created_at_str,
            "expiresAt": expires_at,
            "createdBy": created_by,
            "revokedBy": "",
            "revokedAt": None,
        }

    def _build_subject_keys(self, *, channel: str, sender_id: str) -> list[str]:
        keys: list[str] = []
        normalized_channel = (channel or "").strip()
        raw_sender = (sender_id or "").strip()
        if not normalized_channel or not raw_sender:
            return keys
        keys.append(f"{normalized_channel}:{raw_sender}")
        if "|" in raw_sender:
            for part in raw_sender.split("|"):
                part = part.strip()
                if not part:
                    continue
                keys.append(part)
                keys.append(f"{normalized_channel}:{part}")
        else:
            keys.append(raw_sender)
        deduped = []
        for item in keys:
            if item and item not in deduped:
                deduped.append(item)
        return deduped

    def _pick_rule_principal(self, subject_keys: list[str], *, session_key: str) -> str:
        for item in subject_keys:
            if not isinstance(item, str):
                continue
            candidate = item.strip()
            if not candidate:
                continue
            if ":" in candidate and "|" not in candidate:
                return candidate
        for item in subject_keys:
            if isinstance(item, str) and item.strip():
                return item.strip()
        return session_key.strip()

    def _read_resume_payload(self, context: dict[str, Any]) -> dict[str, Any]:
        payload = context.get("resumePayload")
        if not isinstance(payload, dict):
            return {}
        channel = str(payload.get("channel") or "").strip()
        chat_id = str(payload.get("chatId") or "").strip()
        content = str(payload.get("content") or "").strip()
        if not channel or not chat_id or not content:
            return {}
        media = payload.get("media")
        metadata = payload.get("metadata")
        return {
            "channel": channel,
            "chatId": chat_id,
            "senderId": str(payload.get("senderId") or "").strip(),
            "sessionKey": str(payload.get("sessionKey") or "").strip(),
            "content": content,
            "media": media if isinstance(media, list) else [],
            "metadata": metadata if isinstance(metadata, dict) else {},
        }

    def _normalize_identity_candidates(self, raw: str) -> list[str]:
        value = (raw or "").strip()
        if not value:
            return []
        candidates: list[str] = [value]
        if "|" in value:
            for part in value.split("|"):
                part = part.strip()
                if part:
                    candidates.append(part)
        if ":" in value:
            tail = value.split(":", 1)[1].strip()
            if tail:
                candidates.append(tail)
                if "|" in tail:
                    for part in tail.split("|"):
                        part = part.strip()
                        if part:
                            candidates.append(part)
        deduped: list[str] = []
        for item in candidates:
            if item not in deduped:
                deduped.append(item)
        return deduped

    def _append_revoke_deny_cache_unlocked(self, data: dict[str, Any], rule: dict[str, Any]) -> None:
        now = _utc_now()
        expires_at = (now + timedelta(seconds=self.revoke_deny_ttl_s)).replace(microsecond=0).isoformat()
        payload = {
            "id": f"deny-{uuid.uuid4().hex[:10]}",
            "sourceRuleId": rule.get("id"),
            "sourceRequestId": rule.get("sourceRequestId"),
            "tool": rule.get("tool"),
            "paramsHash": rule.get("paramsHash"),
            "sessionKey": rule.get("sessionKey"),
            "principal": rule.get("principal"),
            "createdAt": now.replace(microsecond=0).isoformat(),
            "expiresAt": expires_at,
        }
        data.setdefault("denyCache", []).append(payload)
        self._append_audit_unlocked(
            event="deny_cache_added",
            request_id=str(rule.get("sourceRequestId") or ""),
            payload={
                "denyId": payload["id"],
                "ruleId": rule.get("id"),
                "tool": rule.get("tool"),
                "ttlS": self.revoke_deny_ttl_s,
            },
        )


def _default_pending_store() -> dict[str, Any]:
    return {
        "version": 1,
        "updatedAt": _utc_now_str(),
        "requests": [],
        "denyCache": [],
    }


def _default_rules_store() -> dict[str, Any]:
    return {
        "version": RULES_VERSION,
        "updatedAt": _utc_now_str(),
        "rules": [],
    }
