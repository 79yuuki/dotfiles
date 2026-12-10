# pstack model configuration for Claude Code. One line per role. Delete a line to fall back to the skill default.
# Values are `<model> <effort>` (model: opus, sonnet, haiku, fable). `inherit-parent`: the role runs on the parent chat model, so omit the Agent `model`.
# Managed in dotfiles (claude/rules/pstack-models.md). Do not run /pstack:setup-pstack; it overwrites this file.
# Local overrides (poteto-orca skill): verification runs on opus high (xhigh for adversarial verification and final review) or the main session, not on `swarm workers`; other-vendor seats (`inherit-parent` below) are filled by Codex.
# Effort (owner decision 2026-12-10): high by default, xhigh only for hard work (CLAUDE.md). hillclimb stays xhigh: its attempts run after the easy fixes failed, and each wasted attempt costs a full measure cycle.
# defaults: 3
# budget: medium (high)
feature, refactoring: opus high
bug-fix: opus high
perf-issue: opus high
hillclimb: opus xhigh
judgment and prose: opus high
arena runners: fable high, opus high, inherit-parent
arena cross-judge pool: opus high, inherit-parent
swarm workers: sonnet high
interrogate reviewers: fable high, opus high, inherit-parent
