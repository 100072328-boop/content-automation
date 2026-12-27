"""Narrow, zero-model scheduled check for the existing B01 automatic handoff round.

Run the authorized Xiaohongshu selector independently of Bot work. Recoveries
and other handoffs still wake the control round; platform submission runs separately.
"""
import json
import signal
import sys
from datetime import datetime, timezone

from . import audit_handoff, graphic_handoff, planning_handoff, quality_handoff, resilience, xhs_publish
from .project_control import LIVE_ROOT, PUBLISH_RUNTIME, ProjectGate


def check_cycle(root=LIVE_ROOT, home=planning_handoff.HARNESS_HOME, worker=PUBLISH_RUNTIME, *, publication_only=False):
    gate = ProjectGate(root)
    state = gate.state()
    if state["mode"] != "running":
        return {"wake": False, "reason": "project_paused", "checks": {"project": state["mode"]}}
    # A completed, version-bound source audit takes effect before downstream selection.
    audited = audit_handoff.sync(root, home, datetime.now(timezone.utc), state["lastResetAt"])
    if gate.state() != state:
        return {"wake": True, "reason": "project_changed", "checks": {}}
    publication = xhs_publish.daily_pick(root, worker, nonblocking=True)
    checks = {"publication": publication["status"]}
    if audited:
        checks["source_audits_applied"] = audited
    if gate.state() != state:
        return {"wake": True, "reason": "project_changed", "checks": checks}
    if publication_only:
        return {"wake": publication["status"] == "registration_blocked", "reason": "publication", "checks": checks}
    now = datetime.now(timezone.utc)
    recovery = resilience.Resilience(root, home)
    result = recovery.claim(at=now, preview=True)
    checks["recovery"] = result["status"]
    if result["status"] != "idle":
        return {"wake": True, "reason": "recovery", "checks": checks}
    # Preserve the control round's responsibility for expired active work.
    with recovery.connect() as db:
        placeholders = ",".join("?" for _ in resilience.ACTIVE_WORK_STATUSES)
        expired = db.execute(f"SELECT 1 FROM works WHERE status IN ({placeholders}) "
                             "AND expires_at IS NOT NULL AND expires_at<? LIMIT 1",
                             (*resilience.ACTIVE_WORK_STATUSES, resilience.now_ms(now))).fetchone()
    if expired:
        return {"wake": True, "reason": "expired_work", "checks": checks}
    # Reuse the authoritative batch functions, in the established order.
    stages = (
        ("quality", lambda: quality_handoff.batch(root, home, now), {"waiting"}),
        ("graphic", lambda: graphic_handoff.run(root, home, now, "batch"), {"waiting", "paused"}),
        ("planning", lambda: planning_handoff.run(root, home, now, batch=True),
         {"no_eligible_topic", "handoff_in_progress"}),
    )
    for name, check, idle_statuses in stages:
        result = check()
        checks[name] = result["status"]
        if result["status"] not in idle_statuses or result.get("items"):
            return {"wake": True, "reason": name, "checks": checks}
    if gate.state() != state:
        return {"wake": True, "reason": "project_changed", "checks": checks}
    if publication["status"] == "registration_blocked":
        return {"wake": True, "reason": "publication", "checks": checks}
    return {"wake": False, "reason": "no_action", "checks": checks}


def check_safely(*, publication_only=False):
    try:
        return check_cycle(publication_only=publication_only)
    except Exception as error:
        # Fail open to the established model round. Avoid leaking paths or credentials.
        return {"wake": True, "reason": "check_failed", "error_type": type(error).__name__}


def reply(request):
    """Minimal stdio MCP endpoint with one project-scoped operation."""
    method = request.get("method")
    if "id" not in request:
        return None
    response = {"jsonrpc": "2.0", "id": request["id"]}
    if method == "initialize":
        version = request.get("params", {}).get("protocolVersion", "2024-11-05")
        response["result"] = {"protocolVersion": version, "capabilities": {"tools": {}},
                              "serverInfo": {"name": "content-control-preflight", "version": "1.1.0"}}
    elif method == "tools/list":
        response["result"] = {"tools": [{"name": "check_control_cycle",
            "description": "Check the project control cycle and register eligible opted-in Xiaohongshu drafts. Never claim recovery, delegate work, or submit to a platform. Return wake=true when the control Bot is needed.",
            "inputSchema": {"type": "object", "properties": {
                "publication_only": {"type": "boolean", "description": "Run only the authorized Xiaohongshu registration check."}
            }, "additionalProperties": False},
            "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}}]}
    elif method == "tools/call" and request.get("params", {}).get("name") == "check_control_cycle":
        args = request["params"].get("arguments") or {}
        result = check_safely(publication_only=args.get("publication_only") is True)
        response["result"] = {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]}
    elif method == "ping":
        response["result"] = {}
    else:
        response["error"] = {"code": -32601, "message": "Method not found"}
    return response


def check_timeout(signum, frame):
    raise TimeoutError("control preflight timed out")


def main():
    signal.signal(signal.SIGALRM, check_timeout)
    for line in sys.stdin:
        try:
            # Return a wake receipt before the scheduler's own 30-second timeout.
            signal.alarm(20)
            result = reply(json.loads(line))
            if result is not None:
                print(json.dumps(result, ensure_ascii=False), flush=True)
        except (ValueError, TypeError, KeyError):
            print(json.dumps({"jsonrpc": "2.0", "id": None,
                              "error": {"code": -32600, "message": "Invalid request"}}), flush=True)
        finally:
            signal.alarm(0)


if __name__ == "__main__":
    main()
