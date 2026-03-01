# B-nanobots

B-nanobots is a lightweight assistant baseline extracted from `snapshot/authgate-v2-20260221-1052`, with private runtime and personal context removed.

## What This Repo Focuses On

- Auth-gated tool execution (safe-by-default)
- TaskOps collaboration workflow
- Practical docs-first engineering process

## Quick Start

```bash
cd /path/to/b-nanobots
bash deploy/bootstrap.sh
bash deploy/run_dev.sh
bash deploy/check.sh
```

## Collaboration Workflow

See `docs/WORKFLOW.md` and `docs/Issue-Checks/templates/`.

## Privacy Policy For This Template

- No personal tokens or user IDs are included.
- No runtime state (`.runtime/`, `memory/`, local boards/logs) is included.
- Replace `examples/config.example.json` with your own local config.

## License

MIT
