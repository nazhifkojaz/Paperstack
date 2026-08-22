<!-- code-review-graph MCP tools -->
# CLAUDE.md

Instructions for this repo live in AGENTS.md, so every agent — Claude Code,
Codex, OpenCode — reads the same file. Edit AGENTS.md, not this one.

The marker comment above is load-bearing: `code-review-graph install` uses it to
detect that graph instructions are already present. Without it, every run of
`install` appends another (stale) copy of its boilerplate to this file.

@AGENTS.md
