# OpenHands Automations

Configuration and source history for Engel's OpenHands automations.
Repository: `enyst/automations`, branch `main`.

The [local project automations](definitions/local-project-automations/README.md) maintain
Beads, draft weekly updates, respond to Slack mentions, and capture agent learnings
in OpenHands project memory. Their installer targets a local Agent Canvas stack.

## Current baseline · October 9, 2026

The deployed Cloud versions are the baseline. Each Cloud automation has one
runtime source directory: `cloud-automations/automation-<UUID>/tarball/`.
Edit that copy. Deployment tools and tests use the same files.
The four duplicate source trees under `sources/` have been removed.

The complete [Cloud export](cloud-automations/manifest.json) contains 13
automations: 6 enabled and 7 disabled. Every runtime file matches its downloaded
Cloud bundle. The export includes activation state and agent profile references.
No automation code, ID, schedule, or enabled state was changed in Cloud.

The [October 19 Wednesday update](docs/weekly-revendor-pr-handoff.md) is a later,
explicit deployment. Its definition, bundle receipt and manifest row were
refreshed individually; `partial_refreshes` records that exception to the
October 9 inventory date.

**Cloud Git Sync is not active yet.** The repository access check passed with
the existing Cloud `REMOTE_GH` secret, but saving that credential returned HTTP
503. Configuration writes without a secret succeeded. Sync remains disabled;
a GitHub edit does not yet deploy to Cloud. See the
[reconciliation record and remaining setup](docs/cloud-reconciliation.md).

## Where to edit

| Path | Purpose |
| --- | --- |
| `cloud-automations/automation-<UUID>/automation.yaml` | Observed Cloud settings. |
| `cloud-automations/automation-<UUID>/tarball/` | The sole maintained copy of each deployed Cloud bundle. |
| `local-automations/` | Local definitions and runtime files, managed by local native Git Sync. |
| `definitions/` | Templates for explicit staging or deployment helpers. They do not track live state and are not imported by Git Sync. |
| `docs/` | Implementation notes and operational records. |
| `tests/` | Offline regression tests, outside deployable bundles. |
| `examples/` | Unconfigured examples, outside deployable bundles. |
| `evaluations/` | Retained evidence from dated experiments. |

Do not add another runtime copy under `sources/`. Keep experiments in branches.
Before an explicit deployment, compare the current Cloud settings and bundle
with the proposed change. Before refreshing an export, commit or branch any
repository changes that must be kept: an export replaces files with Cloud's copy.
The older repository versions remain in
[Git history](https://github.com/enyst/automations/tree/50ed9d45c9b485b632a808a796357834c2c0c779).

## Cloud inventory

This table records the October 9 export. Check Cloud for later changes.

| Automation | State |
| --- | --- |
| [Mention Gazette](cloud-automations/automation-055b7b6a-5455-4243-b97f-843e16050ed3/) | Enabled |
| [SDK external lifecycle conformance](cloud-automations/automation-481e4de6-48b1-46b3-a99b-985e7b35ebd3/) | Disabled |
| [Temporary transpile native-auth verification 2026-09-22](cloud-automations/automation-e3ef72c3-764a-428a-9d31-a843fb7fa965/) | Disabled |
| [Notebook Field Notes](cloud-automations/automation-623cc664-07c2-425e-bc99-8da3d43c4206/) | Disabled |
| [Jev Fast Audit](cloud-automations/automation-5aee9a93-51e5-4843-ad13-301a31e1397e/) | Disabled |
| [Weekly re-vendor: smolpaws openhands-agent-server (SDK + server ports)](cloud-automations/automation-d4f8b4de-be10-4795-822b-72ca38dc323e/) | Enabled |
| [Weekly upstream drift: openhands-agent (OpenHands SDK -> TypeScript)](cloud-automations/automation-e6b527a2-5cd1-45d6-82c5-ac1cf89ebda6/) | Enabled |
| [QA Changes - Auto-Test PR description (software-agent-sdk)](cloud-automations/automation-1dd76c1d-5c79-4598-b19e-018ad893c6ee/) | Enabled |
| [Attention router - daily verification reports and weekly SDK PRs](cloud-automations/automation-fe2c8185-1b7f-41bf-a687-143e350408b6/) | Enabled |
| [Issue Duplicate Checker - auto-close sweep](cloud-automations/automation-7b7ca607-3052-476e-b9f9-63d98ed98971/) | Disabled |
| [Issue Duplicate Checker - detect](cloud-automations/automation-d0f69df6-4757-4403-8106-2013ae5e0db5/) | Enabled |
| [Roasted Code Review - OpenHands PRs (on behalf of @enyst)](cloud-automations/automation-de2d1215-bbb3-42a9-bec4-7feee4f19a86/) | Disabled |
| [Daily external PR security screen and review for OpenHands repos](cloud-automations/automation-e2ca316e-2896-4189-b1fc-fef6100d85f1/) | Disabled |

## Mention Gazette

[Mention Gazette](cloud-automations/automation-055b7b6a-5455-4243-b97f-843e16050ed3/)
runs in Cloud on Monday through Thursday at 09:00 Europe/Amsterdam. Its local
definition is disabled. It uses the existing `REMOTE_GH` secret and GitHub's
Contents API to update the Gazette page. It uses no local checkout and no LLM.

Run `dc437ef8-ef97-45ae-99d7-f32f5435aeed` completed successfully after the
completion callback was corrected. The
[published page](https://enyst.github.io/arch/mention-gazette.html) was verified.
The earlier publication is recorded in
[notebook commit bc94122](https://github.com/enyst/enyst.github.io/commit/bc94122ee7791c0aa5374dda60d9848da820e35f).

## Codex Cloud verification canary

The [inactive Codex ACP canary](cloud-automations/automation-c26d603f-aac4-4283-a605-85b58d998758/)
tries one real Canvas map recipe in an OpenHands Cloud sandbox. The October 12
trial reached Codex startup but stopped on ChatGPT reauthentication; no UI
verification ran. Its source and explicit deployment helper are retained here.
It has no daily or weekly schedule enabled. See its README and trial receipt
before dispatching again.

## Canvas dead-code cleanup

[Canvas dead-code](cloud-automations/automation-e7aac5a4-a5b5-493e-a655-1b4ae02403a6/)
was created **inactive** on October 13. It uses reference proof and deletion-test
validation, covering all proven safe removals in one draft PR per run. No run or recurring
cadence is enabled. Its Cloud-downloaded bundle is the sole runtime source.

An [independent historical canary](cloud-automations/automation-ad8b24d9-1878-4047-a729-00bd50210c18/)
was manually dispatched October 13 at pinned commit `5a4071c7`. Its automation
remains inactive. The trial timed out before a patch; the sandbox is paused. See the
[comparison](evaluations/dead-code-canary-2026-10-13.md).

## Implementation notes

- [Monday SDK → Wednesday server handoff](docs/weekly-revendor-pr-handoff.md): selecting an open SDK PR, exact revision checks, and downstream draft dependencies.
- [Jev Fast Audit](docs/jev-fast-audit.md): classifier inputs, evidence limits, and explicit deployment.
- [Notebook Field Notes](docs/notebook-field-notes.md): research selection and bounded publication.
- [SDK lifecycle conformance](docs/sdk-lifecycle-conformance.md): independent verifier and trial evidence.
- [Jev release security triage](plans/jev-release-security.md): a plan, not a deployed automation.

## Local launcher with Cloud verification

[Cloud sidebar verification](local-automations/cloud-sidebar-verification/)
keeps the control-plane script local and all verification in an OpenHands Cloud
worker. Its repository configuration is forwarded to Cloud for automatic cloning.
Its worker now follows the maintained daily-pass procedure. The completed sidebar
trial is historical evidence only. The definition remains inactive;
installation and a first manual dispatch are separate explicit steps. No local
verification stack is started.

## Local Git Sync

The local configuration remains `main`, path `local-automations/`, with
`interval_seconds: 0` (manual sync). This cleanup did not trigger local sync.
Native sync pulls, imports, exports, then pushes. Changes to its settings or
runtime files can affect local automations on the next sync. Enabled does not
mean currently running.

## Validation

Use a temporary environment with the verifier's pinned WebSocket dependency:

```sh
python3 -m venv /tmp/automations-tests
/tmp/automations-tests/bin/python -m pip install -r cloud-automations/automation-481e4de6-48b1-46b3-a99b-985e7b35ebd3/tarball/requirements.txt
/tmp/automations-tests/bin/python -B -m unittest discover -s tests
```

The tests use synthetic fixtures; several open localhost sockets. They do not
validate paid classifier accuracy or dispatch live automations.

## Credentials

Credentials stay in the runtime, Cloud secret store, or macOS Keychain. Files may
name secret references but must not contain secret values. No credential was
copied from the Mac into Cloud during this setup. Do not put credentials in Git
URLs or use plaintext storage to work around the failed Git Sync save.

## Jev English lint

[Jev-lint](cloud-automations/automation-ad72eec2-5dad-44ff-9c23-92a78a9c003a/)
runs in Cloud. The local copy is disabled. Explicit English policies check Python
and feature-map prose on public, open, non-draft PRs authored by `enyst`.
Warnings post as SmolPaws, beginning with `Jev-lint warning 🐾`, at the reported
changed line or with a pinned file link when outside the diff. Feature-map gate:
0.80; existing Python gates: 0.95. See the directory for measured limits and
current deployment/event details. Git edits alone do not deploy to Cloud.

## CI-efficiency trial · October 17, 2026

A new [read-only CI-history audit](docs/ci-efficiency-trial.md) is deployed in Cloud.
Its first run is manual; recurrence and daily verification-log inputs stay disabled.
It ranks evidence-backed proposals without modifying the target repository or CI.
