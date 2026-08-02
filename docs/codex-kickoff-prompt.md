# Codex Kickoff Record

The initial architecture-planning task has been completed. The source-of-truth
documents now reflect the agreed local-first MVP:

- human play and Watch an Agent Play;
- built-in OpenRouter reference agents only;
- controlled SQL access;
- one active game shared across runs;
- full-database reshuffling;
- one schema with multiple structurally distinct deterministic case-plan families;
- separate human and agent leaderboards;
- human-only local Settings for write-only OpenRouter key entry, model defaults, and
  confirmed full-history reset;
- Docker, external agents, and direct database access deferred.

Future work should begin by reading `AGENTS.md` and the source-of-truth documents it
names.
