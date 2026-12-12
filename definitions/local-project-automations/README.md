# Local project automations

These four OpenHands automations run on a local Agent Server with access to the user's checkouts, Beads databases and trace directories. The OpenHands automation service owns the schedules and run history. The installer uploads each workflow with its shared Python entrypoint and records completion through the service callback.

| Workflow | Schedule in Europe/Stockholm | Result |
| --- | --- | --- |
| Project and issues upkeep | Daily at 09:15 | Create a Bead for an untracked open GitHub issue. Mark an automation-managed Bead with `source-closed` when its issue closes and clear the label on reopen. The Bead owner controls its status. |
| Draft weekly project updates | Monday at 10:00 | Write a private Markdown draft covering the previous Monday–Sunday UTC, plus current in-progress and blocked Beads. Replays preserve edits. |
| Respond in Slack | Paused, every 15 minutes when enabled | Reply in thread to new top-level mentions in one configured channel. `@bot status` returns project counts and `@bot blocked` returns blocked Bead IDs. |
| Daily agent trace learnings | Daily at 08:30 | Review the previous UTC day's agent conclusions and add reusable lessons to matching project memory. |

## Run locally

From the repository root, test all four workflows with synthetic inputs. This requires Python 3.10+ and uses no credentials.

```sh
python3 -B scripts/local_project_automations.py smoke
```

With the local Canvas stack running, preview the real inputs or test the upload, scheduler and callback path with fixtures.

```sh
python3 -B scripts/local_project_automations.py preview
python3 -B scripts/local_project_automations.py install --mode smoke
python3 -B scripts/local_project_automations.py dispatch
```

Install the real workflows and apply the schedules in the table. Reinstalling updates the existing definitions by template ID. Installing in `smoke` or `preview` mode pauses the selected definitions. A manual dispatch always runs the **currently installed mode**, including its writes in `run` mode. Use `--only` to select one workflow.

```sh
python3 -B scripts/local_project_automations.py install --mode run
python3 -B scripts/local_project_automations.py dispatch --only draft-weekly-updates
```

The default Canvas ingress is `http://127.0.0.1:8000`. Use `--url` for another loopback ingress and `OPENHANDS_AUTOMATION_API_KEY` for its automation key. The installer checks the Agent Server and automation service advertised by that ingress. Bundles live here because the installer assembles shared files on upload. They deploy independently of the repository's `local-automations/` Git Sync directory.

## GitHub and Beads

Both project workflows verify the GitHub identity is `enyst` and the origin of each checkout matches its repository. The default checkouts are `~/repos/OpenHands` for `enyst/openhands-experimental` and `~/repos/openhands-agent-server` for `enyst/openhands-agent-server`. Set `PROJECT_AUTOMATIONS_REPOS_ROOT` to override the parent directory. Install `git`, `gh`, and the SQLite-backed `bd` CLI on the runner. Each checkout needs an initialized `.beads/metadata.json` pointing to its own database.

On macOS, the GitHub client uses Keychain service `openhands`, account `ENYST_GH_TOKEN`. On other hosts it uses the runner's `gh` authentication. The token needs read access to both repositories. Drafts are stored under `~/.local/state/openhands-project-automations/drafts/weekly-YYYY-MM-DD.md`. `PROJECT_AUTOMATIONS_STATE_DIR` overrides the private state directory.

## Slack

Set `SLACK_TEAM_ID`, `SLACK_CHANNEL_ID` and `SLACK_BOT_USER_ID` in the local Agent Server's runtime environment. On macOS, store the bot token in Keychain service `openhands`, account `SLACK_BOT_TOKEN`. On other hosts, set the `SLACK_BOT_TOKEN` environment variable. Invite the bot to the test channel and grant `chat:write` plus `channels:history` for a public channel or `groups:history` for a private channel. The workflow verifies the bot and workspace with `auth.test`.

Enable the responder in Canvas when ready. Its first live poll sets a starting timestamp. Subsequent polls use channel history and reply to human top-level mentions from that timestamp onward. A private SQLite cursor and reply log under the state directory prevent duplicate sends. If a post's outcome is uncertain, inspect the thread before retrying it. Without Slack configuration, preview reports `unconfigured` and smoke uses a synthetic mention.

## Trace sources and project memory

| Source | Default local data | Override |
| --- | --- | --- |
| Codex | Rollouts under `~/.codex/sessions` and `~/.codex/archived_sessions`, including compressed JSONL | `TRACE_CODEX_ROOT` |
| Claude Code | Assistant messages under `~/.claude/projects` | `TRACE_CLAUDE_ROOT` |
| OpenHands | Conversation event records under `~/.openhands/conversations` and `~/.openhands/v1_conversations` | `TRACE_OPENHANDS_ROOT` |
| Pi | Message events under `~/.pi/agent/sessions` | `TRACE_PI_ROOT` |
| OpenCode | SQLite or legacy JSON under `~/.local/share/opencode` | `TRACE_OPENCODE_ROOT`, `OPENCODE_DB` |
| Agent Server / ACP | Paginated conversation and agent-event search on the local server | `TRACE_AGENT_SERVER_URL`, `TRACE_AGENT_SERVER_KEY` |

An uninstalled agent can have an empty source directory. Reading compressed Codex sessions requires Python's `compression.zstd` or the `zstd` executable. Set `TRACE_LOCAL_ONLY=1` to read disk traces only. A scheduled run uses the Agent Server URL and session key injected by OpenHands. To select a different project-memory store, configure `PROJECT_MEMORY_URL` and `PROJECT_MEMORY_KEY` on the runner. Configure trace-source credentials separately when using another server.

The extractor looks for technical findings and successful verification steps in agent-authored text. On a Mac with Swift and an available Apple Foundation Models on-device model, it can also select reusable observations from a bounded sample of final summaries across agents. The model receives filtered sentences and returns selections by position. Set `TRACE_DISTILL=off` to use only the deterministic extractor. An empty day is a valid result.

Routing first checks the conversation's project ID, then a unique project matching its workspace repository. Unmatched lessons go to the `Learnings` project, which the workflow creates as needed. On a quiet first run it also initializes the fallback if neither test repository has a matching project. A memory entry records the lesson, agent, UTC date and opaque evidence hash. The project index links to `agent-trace-learnings.md`. Full topic pages continue in numbered files. Writes use revision checks and replay deduplication.

For a read-only replay of one UTC date, run

```sh
TRACE_DAY=2026-12-11 python3 -B scripts/local_project_automations.py preview --only agent-trace-learnings
```
