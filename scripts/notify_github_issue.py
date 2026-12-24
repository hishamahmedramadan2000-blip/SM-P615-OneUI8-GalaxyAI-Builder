#!/usr/bin/env python3
"""
Deduplicated GitHub Issue Auto-Alert & Auto-Resolve Notifier for SM-P615 Auto-OTA Pipeline.

- Opens ONE clean GitHub Issue (triggering GitHub's native email/mobile notification)
  whenever a future Samsung firmware triggers the OS>=18 safety pause, a watch check fails,
  or a ROM build / inline VM gate fails.
- Never spams duplicate issues: updates an existing open issue with the same marker tag.
- Automatically closes stale open alert issues when a subsequent run succeeds cleanly.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def gh_api(token: str, method: str, url: str, payload: dict | None = None) -> tuple[int, object]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "SM-P615-AutoAlert/1.0",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw) if raw.strip() else {}
        except Exception:
            body = {"message": raw}
        return exc.code, body


def main() -> int:
    ap = argparse.ArgumentParser(description="Open, update, or resolve deduplicated SM-P615 alert issues")
    ap.add_argument("--repo", required=True)
    ap.add_argument("--marker", required=True, help="Unique alert marker e.g. p615-alert-build-failure")
    ap.add_argument("--action", choices=("alert", "resolve"), default="alert")
    ap.add_argument("--title", default="")
    ap.add_argument("--body", default="")
    args = ap.parse_args()

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        print("[WARN] Missing GH_TOKEN; skipping GitHub issue alert.", file=sys.stderr)
        return 0

    api_base = f"https://api.github.com/repos/{args.repo}"
    code, issues = gh_api(token, "GET", f"{api_base}/issues?state=open&per_page=50")
    if code != 200 or not isinstance(issues, list):
        print(f"[WARN] Could not list open issues (HTTP {code}): {issues}", file=sys.stderr)
        return 0

    marker_tag = f"<!-- {args.marker} -->"
    matching = [i for i in issues if "pull_request" not in i and marker_tag in (i.get("body") or "")]

    if args.action == "resolve":
        for issue in matching:
            num = issue["number"]
            gh_api(token, "POST", f"{api_base}/issues/{num}/comments", {
                "body": args.body or "Resolved automatically by subsequent successful run.",
            })
            gh_api(token, "PATCH", f"{api_base}/issues/{num}", {"state": "closed"})
            print(f"[OK] Auto-closed resolved alert issue #{num} ({args.marker})")
        return 0

    full_body = f"{args.body}\n\n{marker_tag}\n"
    if matching:
        num = matching[0]["number"]
        sc, _ = gh_api(token, "POST", f"{api_base}/issues/{num}/comments", {"body": full_body})
        print(f"[OK] Updated existing alert issue #{num} (HTTP {sc})")
    else:
        sc, created = gh_api(token, "POST", f"{api_base}/issues", {
            "title": args.title or f"[SM-P615 Auto-Alert] {args.marker}",
            "body": full_body,
        })
        num = created.get("number") if isinstance(created, dict) else None
        print(f"[OK] Opened new alert issue #{num} (HTTP {sc}) — GitHub notification dispatched!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
