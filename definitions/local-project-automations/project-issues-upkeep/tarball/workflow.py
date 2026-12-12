"""Create Beads for GitHub issues and flag remote closures for their owners."""
from contextlib import nullcontext

import project_automation_io as io


def plan(slug, issues, beads):
    linked = {bead["external_ref"]: bead for bead in beads if bead.get("external_ref")}
    changes = []
    for issue in issues:
        if "pull_request" in issue:
            continue
        ref = f"https://github.com/{slug}/issues/{int(issue['number'])}"
        bead = linked.get(ref)
        if bead is None and issue["state"] == "open":
            changes.append(["create", "--title", issue["title"], "--type", "task",
                            "--external-ref", ref, "--labels", "github-upkeep",
                            "--description", f"Track the work for {ref}."])
        elif bead and "github-upkeep" in (bead.get("labels") or []):
            closed = issue["state"] == "closed"
            if closed != ("source-closed" in bead["labels"]):
                flag = "--add-label" if closed else "--remove-label"
                changes.append(["update", bead["id"], flag, "source-closed"])
    return changes


def run(preview=True):
    env = io.github_env()
    # Read the provider first so a transport error cannot masquerade as an empty
    # project. Re-read Beads under the lock before planning local mutations.
    snapshots = [(p, io.github_issues(p, env)) for p in io.projects()]
    summary = {}
    with nullcontext() if preview else io.state_lock("upkeep.lock"):
        for project, issues in snapshots:
            edits = plan(project.slug, issues, io.beads(project))
            if not preview:
                for args in edits:
                    io.bd(project, *args)
            summary[project.slug] = {"new": sum(a[0] == "create" for a in edits),
                                     "label_changes": sum(a[0] == "update" for a in edits)}
    return {"status": "preview" if preview else "completed", "projects": summary}


def smoke():
    slug = "enyst/openhands-experimental"
    sample = {"number": 7, "title": "Check startup", "state": "open"}
    edits = plan(slug, [sample], [])
    assert len(edits) == 1
    assert not plan(slug, [sample], [{"id": "p-1", "external_ref": f"https://github.com/{slug}/issues/7"}])
    return {"status": "smoke", "new": len(edits)}
