# Export Report: B-nanobots

## Source

- Repository: `<SOURCE_REPOSITORY_PATH>`
- Baseline tag: `snapshot/authgate-v2-20260221-1052`

## Destination

- `<DESTINATION_PATH>`

## Privacy/Simplification Actions

- Removed local/runtime artifacts: `.runtime/`, `memory/`, `docs/logs/`, `b-nanobot-bridge/boards/`.
- Removed host-specific analysis docs and historical monthly Issue-Checks records.
- Sanitized default project/task/toolchain data.
- Replaced workspace persona/config docs with generic templates.
- Added simplified deploy wrappers:
  - `deploy/bootstrap.sh`
  - `deploy/run_dev.sh`
  - `deploy/check.sh`

## Notes

- This export contains no original git history.
- Initialize and bind your own remote for new-project governance.
