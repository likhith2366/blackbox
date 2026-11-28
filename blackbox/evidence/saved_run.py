"""Evidence backend over one saved investigation: the incident and the records that investigation retrieved.

Used by "Ask about this incident" in the UI, so questions can be asked about any past investigation without the
live stack running. It never fetches anything new: every tool searches only the saved records, and the source
status says so. Answers are verified against these records like any chat answer.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from blackbox.schemas import BackendResult, EvidenceRecord, Incident, SourceStatus

SOURCES = ["logs", "traces", "metrics", "deployments", "builds", "commits", "configs", "tickets"]


class SavedRunBackend:
    mode = "saved"
    ablation = "none"

    def __init__(self, run_dir: Path, snapshots: Optional[Path] = None):
        out = json.loads((run_dir / "output.json").read_text(encoding="utf-8"))
        inc_file = run_dir / "incident.json"
        if not inc_file.is_file() and snapshots:
            inc_file = snapshots / str(out.get("incident_id")) / "incident.json"
        if not inc_file.is_file():
            raise FileNotFoundError(f"no incident.json for {run_dir}")
        inc = json.loads(inc_file.read_text(encoding="utf-8"))
        inc["notes"] = (inc.get("notes") or "") + (" Questions are answered from the evidence that the earlier "
                                                    "investigation retrieved; nothing new is fetched.")
        self._incident = Incident(**inc)
        self.incident_id = self._incident.incident_id
        self.records = [EvidenceRecord(**r) for r in out.get("evidence_seen") or []]

    def incident(self) -> Incident:
        return self._incident

    def source_status(self) -> list[SourceStatus]:
        have = {r.source for r in self.records}
        return [SourceStatus(source=s, available=s in have, healthy=s in have,
                             detail="saved records from the investigation" if s in have else "none retrieved")
                for s in SOURCES]

    # ------------------------------------------------------------------ search over the saved records
    def _find(self, source: str, service=None, query=None, limit=10, **_) -> BackendResult:
        recs = [r for r in self.records if r.source == source]
        if service:
            recs = [r for r in recs if service.lower() in (r.service or "").lower()]
        if query:
            words = [w for w in re.split(r"\W+", str(query).lower()) if len(w) > 2]
            recs = [r for r in recs if any(w in (r.title + " " + r.content).lower() for w in words)] if words else recs
        n = max(1, min(int(limit or 10), 50))
        if not recs:
            return BackendResult(status="empty", total_matches=0,
                                 error="no saved record matches (only records the investigation retrieved are searchable)")
        return BackendResult(status="ok", records=recs[:n], total_matches=len(recs), truncated=len(recs) > n)

    def _get(self, source: str, key: str) -> BackendResult:
        k = str(key or "").lower()
        recs = [r for r in self.records if r.source == source and (k in r.evidence_id.lower() or k in (r.version or "").lower()
                                                                    or k in str(r.attributes.get("commit_full", "")).lower())]
        return BackendResult(status="ok", records=recs[:1], total_matches=len(recs)) if recs else \
            BackendResult(status="empty", total_matches=0, error=f"{key} was not retrieved by the investigation")

    def search_logs(self, service=None, query=None, level=None, limit=10, **kw):
        q = " ".join(x for x in (query, level) if x) or None
        return self._find("logs", service, q, limit)

    def search_traces(self, service=None, query=None, limit=10, **kw):
        return self._find("traces", service, query, limit)

    def get_trace(self, trace_id, **kw):
        return self._get("traces", trace_id)

    def get_metrics(self, service=None, metric=None, **kw):
        return self._find("metrics", service, metric, 20)

    def list_deployments(self, service=None, **kw):
        return self._find("deployments", service, None, 20)

    def get_build(self, build_id, **kw):
        return self._get("builds", build_id)

    def search_commits(self, service=None, path=None, query=None, limit=10, **kw):
        return self._find("commits", service, " ".join(x for x in (path, query) if x) or None, limit)

    def get_commit(self, sha, **kw):
        return self._get("commits", str(sha).split(":")[-1][:7])

    def get_config(self, service, version=None, **kw):
        return self._find("configs", service, version, 5)

    def search_tickets(self, query=None, service=None, limit=5, **kw):
        return self._find("tickets", service, query, limit)

    def get_ticket(self, key, **kw):
        return self._get("tickets", key)

    def close(self):
        pass
