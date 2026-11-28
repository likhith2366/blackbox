"""Create the demo shop's Jira tickets from docs/jira_seed/tickets.yaml (ticket N becomes DEMO-N).

Credentials come from .env.local (JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN, JIRA_PROJECT); nothing is printed.
Jira numbers issues in creation order, so the script creates them in key order and stops if a created key does
not match the expected number. Re-running skips tickets that already exist with the same summary.

    python scripts/seed_jira.py --dry-run      # show what would be created
    python scripts/seed_jira.py                # create the tickets
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import requests
import yaml

ROOT = Path(__file__).resolve().parents[1]


def env() -> dict[str, str]:
    out = {}
    for line in (ROOT / ".env.local").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def adf(*paragraphs: str) -> dict:
    return {"type": "doc", "version": 1,
            "content": [{"type": "paragraph", "content": [{"type": "text", "text": p}]} for p in paragraphs if p]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    e = env()
    base, key = e["JIRA_BASE_URL"].rstrip("/"), e["JIRA_PROJECT"]
    s = requests.Session()
    s.auth, s.headers["Accept"] = (e["JIRA_EMAIL"], e["JIRA_API_TOKEN"]), "application/json"
    tickets = yaml.safe_load((ROOT / "docs" / "jira_seed" / "tickets.yaml").read_text(encoding="utf-8"))["tickets"]
    names = {"Likhith": "Likhith Vardhan Goruputi", "Praneeth": "Praneeth Kadem"}
    types = {t["name"]: t["id"] for t in s.get(f"{base}/rest/api/3/project/{key}", timeout=20).json()["issueTypes"]}

    for n in sorted(tickets):
        t, want = tickets[n], f"{key}-{n}"
        r = s.get(f"{base}/rest/api/3/issue/{want}", params={"fields": "summary,status"}, timeout=20)
        if r.ok:
            if r.json()["fields"]["summary"] != t["summary"]:
                sys.exit(f"{want} exists with a different summary; stopping (numbering would not match)")
            print(f"{want}: exists, skipped")
            continue
        if a.dry_run:
            print(f"{want}: would create [{t['type']}/{t['status']}] {t['summary']}")
            continue
        body = {"fields": {"project": {"key": key}, "issuetype": {"id": types[t["type"]]}, "summary": t["summary"],
                           "description": adf(t["description"],
                                              f"Requested {t['requested']} · owner {names[t['owner']]}")}}
        r = s.post(f"{base}/rest/api/3/issue", json=body, timeout=30)
        if not r.ok:
            sys.exit(f"{want}: create failed {r.status_code} {r.text[:200]}")
        got = r.json()["key"]
        if got != want:
            sys.exit(f"created {got} but expected {want}; stopping")
        if t["status"] != "To Do":
            tr = s.get(f"{base}/rest/api/3/issue/{got}/transitions", timeout=20).json()["transitions"]
            match = [x for x in tr if x["to"]["name"].lower() == t["status"].lower() or x["name"].lower() == t["status"].lower()]
            if match:
                s.post(f"{base}/rest/api/3/issue/{got}/transitions", json={"transition": {"id": match[0]["id"]}}, timeout=20)
            else:
                print(f"{got}: no transition to {t['status']}")
        print(f"{got}: created [{t['type']}/{t['status']}] {t['summary']}")


if __name__ == "__main__":
    main()
