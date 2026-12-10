# pstack model configuration for Claude Code. One line per role. Delete a line to fall back to the skill default.
# Values are `<model> <effort>` (model: opus, sonnet, haiku, fable). `inherit-parent`: the role runs on the parent chat model, so omit the Agent `model`.
# Managed in dotfiles (claude/rules/pstack-models.md). Do not run /pstack:setup-pstack; it overwrites this file.
# Local overrides (poteto-orca skill): verification runs on opus high or the main session, not on `swarm workers`; adversarial verification and final review run on an opus xhigh subagent when the main session is at high; other-vendor seats (`inherit-parent` below) are filled by Codex.
# Effort (owner decision 2026-12-10): high by default, xhigh only for unknown-cause investigations, large design forks, work Opus high failed twice, adversarial verification and final review, money or security judgments (CLAUDE.md). Code roles run planned work, so they are high; interrogate reviewers are adversarial review, so they are xhigh. Hand-set values: the budget line records the default level, and the role lines win.
# defaults: 3
# budget: medium (high)
feature, refactoring: opus high
bug-fix: opus high
perf-issue: opus high
hillclimb: opus high
judgment and prose: opus high
arena runners: fable high, opus high, inherit-parent
arena cross-judge pool: opus high, inherit-parent
swarm workers: sonnet high
interrogate reviewers: fable xhigh, opus xhigh, inherit-parent
