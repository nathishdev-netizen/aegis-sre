"""Read-only page queries and typed display updates, decided by the backend.

Counts describe the same bounded event window sent to the dashboard. They are
never presented as provider-wide totals or inferred from run verdicts.
"""

from __future__ import annotations

import re


FILTERS = {
    "/logs": {"text": "", "level": "", "service": ""},
    "/incidents": {"search": "", "status": "", "severity": ""},
    "/runs": {"search": "", "verdict": ""},
}


def canonical(value: str) -> str:
    # Match British/American spelling without treating an API named summarize
    # as an instruction to summarize the entire workspace.
    return value.lower().replace("summaris", "summariz")


def mentioned(prompt: str, value: str) -> bool:
    return bool(value and re.search(rf"(?<![\w.-]){re.escape(canonical(value))}(?![\w.-])", canonical(prompt)))


def matching_logs(events: list[dict], filters: dict) -> list[dict]:
    return [row for row in events if (not filters.get("service") or row.get("service") == filters["service"])
            and (not filters.get("level") or row.get("level") == filters["level"])
            and filters.get("text", "").lower() in (row.get("text") or "").lower()]


def trace_invocations(events: list[dict], rows: list[dict], service: str = "") -> tuple[set[str], bool]:
    ids = {match.group(1) for row in rows if (match := re.search(r"\btrace_id=([^\s,]+)", row.get("text") or ""))}
    roots = {match.group(1) for row in events if (not service or row.get("service") == service)
             and re.search(r"\brun\.(?:started|completed|failed)\b", row.get("text") or "")
             and (match := re.search(r"\btrace_id=([^\s,]+)", row.get("text") or ""))}
    missing = any(not re.search(r"\btrace_id=([^\s,]+)", row.get("text") or "") for row in rows) or not ids <= roots
    return ids, missing


def incident_search_text(row: dict) -> str:
    signals = row.get("signals") or []
    signal = next((item for item in signals if item.get("id") == row.get("ranked_cause")), signals[0] if signals else {})
    evidence, fallback = signal.get("evidence") or [], row.get("evidence") or []
    title = (evidence[0] if evidence else None) or signal.get("metric") or (fallback[0] if fallback else None) or "Incident " + str(row.get("id", ""))
    return f"{row.get('id', '')} {title}".lower()


def page_query(prompt: str, state: dict, focus: dict, outcomes: dict | None = None) -> tuple[str, list[dict]] | None:
    low = prompt.lower()
    path = focus.get("view", "")
    counting = bool(re.search(r"\b(?:how many|how often|number of|count|total)\b", low))
    displaying = bool(re.search(r"\b(?:show|filter|only|display|find|list|clear|reset)\b", low))
    if path not in FILTERS and not counting:
        return None
    events = state.get("events") or []
    services = sorted({row.get("service") for row in events if row.get("service")})
    matches = [name for name in services if mentioned(prompt, name)]
    if not matches:
        # A multi-project connector prefixes services with a project name.
        matches = [name for name in services if mentioned(prompt, name.rsplit(".", 1)[-1])]
    log_words = bool(re.search(r"\b(?:logs?|events?|api|calls?|invocations?|requests?|endpoint)\b", low))
    clear = bool(re.search(r"\b(?:clear|reset)\b.*\bfilters?\b", low))
    if (counting or displaying) and re.search(r"\b(?:incidents?|alerts?)\b", low):
        target = "/incidents"
    elif (counting or displaying) and re.search(r"\bruns?\b", low):
        target = "/runs"
    elif (counting or displaying) and (matches or log_words):
        target = "/logs"
    elif (counting or displaying) and path in FILTERS:
        target = path
    else:
        return None

    # Read commands stay read-only; a request to change operational state still
    # goes through the existing action/review path.
    if re.search(r"\b(?:delete|suppress|resolve|close|apply|revert|watch|detach)\b", low):
        return None
    filters = dict(FILTERS[target])
    if target == path and isinstance(focus.get("filters"), dict):
        filters.update({key: value[:200] for key, value in focus["filters"].items()
                        if key in filters and isinstance(value, str)})
    if clear or re.search(r"\ball (?:the )?(?:logs|events|incidents|runs)\b", low):
        filters = dict(FILTERS[target])
    blocks = []
    if target == "/logs":
        if len(matches) > 1:
            return ("That name matches several services. Use an exact service name: " + ", ".join(matches) + ".", [])
        if matches:
            filters["service"] = matches[0]
        subject = re.search(r"\bhow (?:many times|often)\s+(?:(?:was|has|is|the)\s+)*([\w.-]+)(?:\s+api)?\s+(?:called|invoked|run)\b", low)
        subject = subject or re.search(r"\b(?:logs?|events?|calls?|requests?|invocations?)\s+(?:for|from|to)\s+(?:the\s+)?[\"']?([\w.-]+)", low)
        subject = subject or re.search(r"\b([\w.-]+)\s+(?:api|endpoint|service)\b", low)
        if subject and not matches and subject.group(1) not in {"this", "it", "api", "all", "each", "many", "the", "an", "of"}:
            return (f"I cannot match {subject.group(1)} to a service in this retained window. Available services: "
                    + (", ".join(services) or "none") + ". No filters were changed.", [])
        level = next((level for level in ("DEBUG", "INFO", "WARN", "ERROR", "FATAL", "CRITICAL")
                      if re.search(rf"\b{level.lower()}s?\b", low)), None)
        if level:
            filters["level"] = level
        if re.search(r"\ball (?:log )?levels\b", low):
            filters["level"] = ""
        if re.search(r"\ball (?:the )?services\b", low):
            filters["service"] = ""
        if re.search(r"\bwarnings?\b", low):
            level = filters["level"] = "WARN"
        text = re.search(r"\b(?:containing|matching|with text)\s+[\"']?(.+?)[\"']?[?.]*$", prompt, re.I)
        if text:
            filters["text"] = text.group(1).strip("\"' ")[:200]
        llm_calls = bool(re.search(r"\b(?:llm|model)\s+calls?\b", low))
        if llm_calls:
            filters["text"] = "llm.call"
        rows = matching_logs(events, filters)
        invocations = bool(re.search(r"\b(?:calls?|called|invocations?|invoked|times|requests?)\b", low))
        if counting and invocations and not llm_calls:
            # Opik emits run.started, spans and run.completed for each call.
            # Count their shared trace_id once when a retained root boundary
            # establishes the invocation. Span/log lines alone are not calls.
            trace_ids, missing = trace_invocations(events, rows, filters["service"])
            value = "Unavailable" if missing else len(trace_ids)
            subject = filters["service"] or "The selected services"
            if missing:
                lead = f"I found {len(rows)} log entries for {subject}, but there isn't enough information to reliably count its API calls."
            else:
                lead = (f"{subject} was called {len(trace_ids)} {'time' if len(trace_ids) == 1 else 'times'} in the recent logs."
                        if filters["service"] else f"I found {len(trace_ids)} API calls in the recent logs.")
            blocks.append({"kind": "stats", "items": [
                {"label": "API calls", "value": value}, {"label": "Related log entries", "value": len(rows)}]})
            method = ("A trace ID is a label that links log entries from the same call. Each call is counted once, even when it produces several log entries. "
                      "A matching start or completion entry must also be available. "
                      + ("Some entries are missing these links or boundaries, so a reliable call count is unavailable." if missing else f"The {len(rows)} matching entries belong to {len(trace_ids)} different calls."))
        else:
            label = "Model calls" if llm_calls else "Matching log entries"
            unit = ("model call" if len(rows) == 1 else "model calls") if llm_calls else ("log entry" if len(rows) == 1 else "log entries")
            lead = f"I found {len(rows)} {unit}" + (f" for {filters['service']}" if filters["service"] else "") + "."
            method = "Model calls are counted from individual llm.call log entries, rather than whole API calls." if llm_calls else "The count includes log entries matching the selected service, level and message filters."
            if counting:
                blocks.append({"kind": "stats", "items": [{"label": label, "value": len(rows)}]})
        context = f"This is based on the latest {len(events)} log entries from {state.get('project') or 'this source'}, rather than its full history."
        if not rows:
            context += " No matches here doesn't mean the API has never been called."
        blocks.append({"kind": "explanation", "text": context,
                       "technical": {"title": "How this was counted", "text": method}})
        all_filters = re.search(r"\ball (?:log )?levels\b|\ball (?:the )?services\b", low)
        if not counting and not clear and not matches and not level and not text and not log_words and not all_filters:
            return None
    else:
        rows = state.get("incidents" if target == "/incidents" else "verdicts") or []
        if target == "/incidents":
            severity = re.search(r"\bp[1-4]\b", low)
            if severity:
                filters["severity"] = severity.group().upper()
            if re.search(r"\b(?:unresolved|active|open)\b", low):
                filters["status"] = "active"
            elif re.search(r"\bresolved\b", low):
                filters["status"] = "resolved"
            elif re.search(r"\bforming\b", low):
                filters["status"] = "forming"
            rows = [row for row in rows if (not filters["severity"] or row.get("severity") == filters["severity"])
                    and (not filters["status"] or (row.get("status") != "resolved" if filters["status"] == "active" else row.get("status") == filters["status"]))
                    and filters["search"].lower() in incident_search_text(row)]
            subject = " ".join(part for part in (filters["severity"], "unresolved" if filters["status"] == "active" else filters["status"], "incident" if len(rows) == 1 else "incidents") if part)
            lead = f"I found {len(rows)} {subject} matching your filters."
            blocks.append({"kind": "stats", "items": [{"label": "Matching incidents", "value": len(rows)}]})
        else:
            verdict = next((v for v in ("hollow", "failed", "achieved", "incomplete", "degraded", "unknown") if mentioned(prompt, v)), None)
            if verdict:
                filters["verdict"] = verdict
            rows = [row for row in rows if (not filters["verdict"] or (outcomes or {}).get(row.get("trace_id"), row.get("verdict")) == filters["verdict"])
                    and filters["search"].lower() in f"{row.get('trace_id', '')} {row.get('service', '')} {row.get('reason', '')}".lower()]
            noun = "run" if len(rows) == 1 else "runs"
            description = {"hollow": f"{noun} that completed with a missing step", "achieved": f"completed {noun}",
                           "failed": f"failed {noun}", "incomplete": f"unfinished {noun}", "degraded": f"{noun} with problems",
                           "unknown": f"{noun} with no result yet"}.get(filters["verdict"], noun)
            lead = f"I found {len(rows)} {description} in the available run results."
            blocks.append({"kind": "stats", "items": [{"label": "Matching runs", "value": len(rows)}]})
    if target == path:
        if displaying or clear:
            blocks.insert(0, {"kind": "view_update", "path": target, "project": state.get("project") or "",
                              "view_key": focus.get("view_key"), "revision": focus.get("revision"), "filters": filters})
    elif target == "/logs":
        # Questions from other sections get evidence in place without silently
        # navigating away or pretending another page's controls were changed.
        blocks.append({"kind": "evidence", "title": "Matching log lines",
                       "lines": [row.get("text", "") for row in rows[-12:]]})
    elif target == "/incidents":
        blocks.append({"kind": "data", "title": "Matching incidents", "value": [
            {key: row.get(key, "") for key in ("id", "severity", "status")} for row in rows[-20:]]})
    elif target == "/runs":
        blocks.append({"kind": "data", "title": "Matching runs", "value": [
            {"trace_id": row.get("trace_id"), "outcome": (outcomes or {}).get(row.get("trace_id"), row.get("verdict"))} for row in rows[-20:]]})
    if clear:
        lead = "I've cleared the filters. " + lead
    return lead, blocks
