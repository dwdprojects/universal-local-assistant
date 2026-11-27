"""Blueprint Autonomous Browser Agent & Coding Agent."""

from __future__ import annotations

import re
from typing import Any

from flask import Blueprint, jsonify, request

from routes import get_ula

agent_bp = Blueprint("ula_agents", __name__)


@agent_bp.post("/browser/audit")
def browser_audit_endpoint() -> Any:
    ula = get_ula()
    browser_agent = ula["browser_agent"]
    payload = request.get_json(silent=True) or {}
    url = str(payload.get("url") or "").strip()
    if not url:
        return jsonify({"status": "error", "error": "Field 'url' wajib diisi."}), 400
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = f"http://{url}"
    sid = ula["brain"].sanitize_session_id(str(payload.get("session_id") or "default"))
    report = browser_agent.run_audit(
        url=url,
        session_id=sid,
        username=str(payload.get("username") or "").strip(),
        password=str(payload.get("password") or "").strip(),
        headless=bool(payload.get("headless", True)),
    )
    return (
        jsonify(
            {
                "status": "ok" if report.get("ok") else "error",
                "markdown": browser_agent.format_audit_markdown(report),
                **report,
            }
        ),
        (200 if report.get("ok") else 400),
    )


@agent_bp.get("/browser/recordings")
def browser_recordings_endpoint() -> Any:
    browser_agent = get_ula()["browser_agent"]
    limit = min(max(int(request.args.get("limit", 20)), 1), 50)
    return jsonify(
        {
            "status": "ok",
            "capabilities": browser_agent.get_capabilities(),
            "recordings": browser_agent.list_recordings(limit=limit),
        }
    )


@agent_bp.post("/agent/run")
def agent_run_endpoint() -> Any:
    ula = get_ula()
    coding_agent = ula["coding_agent"]
    payload = request.get_json(silent=True) or {}
    goal = str(payload.get("goal") or payload.get("message") or "Audit proyek workspace").strip()
    ws = str(payload.get("workspacePath") or payload.get("workspace_path") or ula["executor"].default_workspace).strip()
    report = coding_agent.run(
        goal=goal,
        workspace_path=ws,
        explicit_cli=str(payload.get("cli_command") or "").strip(),
        wants_cli=bool(payload.get("run_cli", True)),
        search_term=str(payload.get("search_term") or "").strip(),
    )
    return (
        jsonify(
            {
                "status": "ok" if report.get("ok") else "error",
                "markdown": coding_agent.format_report_markdown(report),
                **report,
            }
        ),
        (200 if report.get("ok") else 400),
    )

