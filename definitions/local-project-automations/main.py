"""Entrypoint shared by the four locally deployed automation archives."""

import argparse
import json
import os
from pathlib import Path
import sys
import traceback
import urllib.request


def finish(status, error=None):
    url = os.environ.get("AUTOMATION_CALLBACK_URL")
    if not url:
        return
    body = {"status": status, "run_id": os.environ["AUTOMATION_RUN_ID"]}
    if error:
        body["error"] = error
    key = os.environ.get("AUTOMATION_CALLBACK_API_KEY", "")
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={
        "Content-Type": "application/json",
        "X-Session-API-Key": key,
        "Authorization": f"Bearer {key}",
    })
    with urllib.request.urlopen(req, timeout=15):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("smoke", "preview", "run"))
    mode = parser.parse_args().mode
    try:
        if os.environ.get("AUTOMATION_RUN_MODE", "local") != "local":
            raise RuntimeError("local execution required")
        import workflow
        summary = workflow.smoke() if mode == "smoke" else workflow.run(preview=mode == "preview")
        print(json.dumps(summary, sort_keys=True), flush=True)
    except Exception as exc:
        # Service history is shared. Never copy input data or connector error bodies into it.
        origin = next((f for f in reversed(traceback.extract_tb(exc.__traceback__))
                       if Path(f.filename).parent.resolve() == Path(__file__).resolve().parent), None)
        location = f" at {Path(origin.filename).name}:{origin.lineno}" if origin else ""
        code = f"workflow failed ({type(exc).__name__}){location}"
        print(code, file=sys.stderr)
        finish("FAILED", code)
        return 1
    finish("COMPLETED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
