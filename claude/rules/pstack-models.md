# pstack model configuration for Claude Code. One line per role. Delete a line to fall back to the skill default.
# Values are `<model> <effort>` (model: opus, sonnet, haiku, fable). `inherit-parent`: the role runs on the parent chat model, so omit the Agent `model`.
# Managed in dotfiles (claude/rules/pstack-models.md). Do not run /pstack:setup-pstack; it overwrites this file.
# Local overrides (poteto-orca skill): verification runs on opus high or the main session, not on `swarm workers`; other-vendor seats (`inherit-parent` below) are filled by Codex.
# defaults: 3
# budget: large (xhigh)
feature, refactoring: opus xhigh
bug-fix: opus xhigh
perf-issue: opus xhigh
hillclimb: opus xhigh
judgment and prose: opus xhigh
arena runners: fable high, opus high, inherit-parent
arena cross-judge pool: opus high, inherit-parent
swarm workers: sonnet xhigh
interrogate reviewers: fable high, opus high, inherit-parent
