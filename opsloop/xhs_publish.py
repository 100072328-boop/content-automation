"""Dispatch approved Xiaohongshu publication jobs and verify public receipts."""
import argparse
import fcntl
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import secrets
import sys
import shutil
import subprocess
from tempfile import TemporaryDirectory

from . import graphic_handoff, planning_handoff, xhs_mcp as mcp, xhs_policy as policy, xhs_schedule as schedule
from .xhs_policy import Block, RUNTIME
from .project_control import LIVE_ROOT, PROJECT, PUBLISH_RUNTIME, ROOT, ProjectGate, file_lock, write_json
from .publish_archive import (
    RECEIPTS, archive_receipt, aware_time, confined, copy_verified, manifest_files,
    package_identity, read_json,
)

ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}")
XHS_ID = re.compile(r"[a-f0-9]{24}")
HEX = re.compile(r"[a-f0-9]{64}")
SCRIPT = Path(__file__).with_name("xhs_publish.js")
MATCH_SCRIPT = Path(__file__).with_name("xhs_publish_match.js")
IMAGE = {".jpg", ".jpeg", ".png", ".webp"}
IN_FLIGHT = {"SUBMITTING", "ACCEPTED", "IN_REVIEW", "UNKNOWN"}
PROGRESS_STEPS = {
    "CHECK_ACCOUNT", "CHECK_MEDIA", "OPEN_EDITOR", "VERIFY_DRAFT", "UPLOAD_MEDIA", "MEDIA_READY",
    "FILL_TITLE", "FILL_BODY", "SET_DECLARATION", "REVIEW_FORM", "FORM_READY", "SUBMIT_ONCE",
    "WAIT_RESULT", "USER_ACTION",
}
USER_ACTION_REASONS = {"ACCOUNT_LOGIN_REQUIRED", "PLATFORM_VERIFICATION_REQUIRED", "BROWSER_CONTROL_REQUIRED"}
VERIFY_BACKOFF = (5, 15, 45, 120, 240)
MAX_MCP_RETRIES = 2
DISPATCH_ERRORS = policy.EVIDENCE_ERRORS + (subprocess.TimeoutExpired,)


def now():
    return datetime.now(timezone.utc)


def file_hash(path):
    digest = sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def retired_job(root, job_id):
    if not ID.fullmatch(job_id):
        return False
    work = job_id.removeprefix("xhs-")
    return bool(policy.WORK.fullmatch(work) and graphic_handoff.retired(root, None, work))


def ensure_publishable(root, job_id):
    if retired_job(root, job_id):
        raise Block("CONTENT_RETIRED")


def local_job(root, job_id):
    if not ID.fullmatch(job_id):
        raise ValueError("任务编号无效")
    approval = root / RUNTIME / "approved" / f"{job_id}.json"
    path = confined(approval.parent, approval)
    if path.stat().st_uid != root.stat().st_uid or path.stat().st_mode & 0o077:
        raise ValueError("核准任务文件须由项目所有者保管，权限设为 0600")
    job, digest = read_json(path)
    if tuple(job[key] for key in ("project_id", "platform", "mode", "job_id")) != (
        PROJECT, "xiaohongshu", "approved_browser", job_id
    ):
        raise ValueError("核准任务不属于当前项目和发布通道")
    for key in ("account_id", "plan_ref", "quality_ref", "policy_ref", "content_ref"):
        if not isinstance(job[key], str) or not 0 < len(job[key].strip()) <= 240:
            raise ValueError(f"缺少有效的 {key}")
    if not HEX.fullmatch(job["browser_account"]) or not XHS_ID.fullmatch(job["author_id"]):
        raise ValueError("须绑定目标账号的浏览器身份和小红书作者 ID")
    if not (aware_time(job["approved_at"]) <= aware_time(job["starts_at"]) < aware_time(job["expires_at"])):
        raise ValueError("审批时间或排期窗口无效")
    if type(job["ai_generated"]) is not bool or not isinstance(job["body"], str) or not job["body"].strip():
        raise ValueError("需要已审批的对外正文及 AI 内容声明")
    if len(job["body"].encode("utf-16-le")) // 2 > 1000:
        raise ValueError("审批正文超过当前连接器支持的 1000 字")
    package_identity(job["package_manifest"], job["package_sha256"])
    return job, digest, path


def stage_package(root, job, destination, *, include_manifest=False):
    path = confined(root / "交付", root / job["package_manifest"])
    manifest, digest = read_json(path)
    if digest != job["package_sha256"]:
        raise ValueError("冻结成品清单已变化")
    variant, assets = manifest_files(manifest)
    if len(variant["title"].encode("utf-16-le")) // 2 > 20:
        raise ValueError("小红书标题须在 20 字以内，请用已重新审批的成品")
    is_video = variant["format"] == "video"
    names = [variant["video_file"]] if is_video else variant["card_order"]
    if is_video and variant.get("cover_file"):
        raise ValueError("当前连接器使用视频默认封面，此任务指定了自定义封面")
    if not is_video and (len(names) > 18 or len(set(names)) != len(names)
                         or any(Path(name).suffix.lower() not in IMAGE for name in names)):
        raise ValueError("图卡数量、格式或顺序无效")
    for name, expected in assets.items():
        copy_verified(confined(path.parent, path.parent / name), destination / name, expected)
    if include_manifest:
        copy_verified(path, destination / path.name, (path.stat().st_size, digest))
    return {"format": "video" if is_video else "image", "title": variant["title"],
            "files": [str(destination / name) for name in names]}


def browser(options):
    executable = shutil.which("ego-browser")
    fallback = Path.home() / ".local/bin/ego-browser"
    if executable is None and fallback.is_file():
        executable = str(fallback)
    if executable is None:
        raise ValueError("找不到 Ego Lite")
    script = ("const publishOptions = " + json.dumps(options) + ";\n"
              + MATCH_SCRIPT.read_text() + "\n" + SCRIPT.read_text())
    proc = subprocess.run([executable, "nodejs"], input=script, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=270 if options["action"] == "submit" else 100)
    marker = "XHS_PUBLISH_RESULT="
    for line in reversed(proc.stderr.splitlines()):
        if line.startswith(marker):
            result = json.loads(line[len(marker):])
            if isinstance(result, dict):
                return result
    raise ValueError("Ego Lite 未返回有效的操作结果")


def stage_delivery(root, destination, evidence):
    job = {"package_manifest": evidence["manifest"], "package_sha256": evidence["package_sha256"]}
    if root == destination:
        return
    target = destination / Path(job["package_manifest"]).parent
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.parent.resolve() != target.parent:
        raise Block("STAGED_PACKAGE_PATH_INVALID")
    with TemporaryDirectory(prefix=".待入队-", dir=target.parent) as temp:
        package = Path(temp) / "package"
        package.mkdir()
        stage_package(root, job, package, include_manifest=True)
        if not target.exists():
            package.rename(target)
            return
        if target.resolve() != target or set(p.name for p in target.iterdir()) != set(p.name for p in package.iterdir()):
            raise Block("STAGED_PACKAGE_CONFLICT")
        for staged in package.iterdir():
            if file_hash(confined(target, target / staged.name)) != file_hash(staged):
                raise Block("STAGED_PACKAGE_CONFLICT")


def new_intent(root, destination, work, account=None, at=None, *, immediate=False):
    work = schedule.work_ref(work)
    if account is not None and not policy.ACCOUNT.fullmatch(account):
        raise Block("ACCOUNT_REFERENCE_INVALID")
    at = aware_time(at).isoformat() if at else None
    gate = ProjectGate(root)
    with gate.work() as running:
        if not running:
            raise Block("PROJECT_PAUSED")
        with file_lock(destination / RUNTIME / "browser.lock", fcntl.LOCK_EX):
            return register_intent(root, destination, work, account, at, immediate, gate.state()["lastResetAt"], now())


def register_intent(root, destination, work, account, at, immediate, generation, current, auto_selection=None):
    """Register a validated work while the caller holds the project and publisher locks."""
    ensure_publishable(destination, schedule.job_id(work))
    intent = schedule.get_intent(destination, work)
    if intent and intent["reset"] != generation:
        raise Block("PRE_RESET_TASK")
    attempt = attempt_for(destination, intent["job_id"]) if intent else None
    if attempt and (not immediate or attempt["status"] != "BLOCKED_BEFORE_SUBMIT" or attempt["consumed"]):
        return schedule.summary(destination, intent)
    intent = intent or {
        "work": work, "job_id": schedule.job_id(work), "reset": generation,
        "requested_at_time": current.isoformat(), "requested_account": None, "requested_at": None,
        "plan": None, "delivery": None,
    }
    if auto_selection:
        intent["daily_selection"] = auto_selection
        intent["editorial_expires_at"] = auto_selection["editorial_expires_at"]
    if account is not None:
        intent["requested_account"] = account
    if immediate or at is not None:
        intent["requested_at"] = current.isoformat() if immediate else at
        intent["immediate"] = immediate
    try:
        delivery = policy.source_evidence(root, work, generation, require_review=False)
        if intent["delivery"] and intent["delivery"] != delivery:
            raise Block("PACKAGE_CHANGED")
        if auto_selection and delivery["package_sha256"] != auto_selection["package_sha256"]:
            raise Block("PACKAGE_CHANGED")
        stage_delivery(root, destination, delivery)
        intent["delivery"] = delivery
    except Block as error:
        intent.update(status="BLOCKED", reason=str(error))
        schedule.save_intent(destination, intent)
        return schedule.summary(destination, intent)
    except policy.EVIDENCE_ERRORS:
        intent.update(status="BLOCKED", reason="PACKAGE_INVALID")
        schedule.save_intent(destination, intent)
        return schedule.summary(destination, intent)
    prepare(destination, intent, current)
    return schedule.summary(destination, intent)


def attempt_path(root, job_id):
    return root / schedule.ATTEMPTS / f"{job_id}.json"


def attempt_for(root, job_id):
    return schedule.read_optional(attempt_path(root, job_id))


def evidence_for(root, intent):
    if intent["reset"] != ProjectGate(root).state()["lastResetAt"]:
        raise Block("PRE_RESET_TASK")
    if not intent.get("delivery"):
        raise Block(intent.get("reason", "DELIVERY_NOT_FOUND"))
    evidence = policy.source_evidence(root, intent["work"], intent["reset"])
    if any(evidence[key] != value for key, value in intent["delivery"].items()):
        raise Block("PACKAGE_CHANGED")
    angle_ref = evidence.get("manifest_data", {}).get("package_manifest", {}).get("inputs", {}).get("angle_ref")
    if angle_ref:
        reason = planning_handoff.publication_event_status(root, angle_ref, now(), intent["job_id"])
        if reason:
            raise Block(reason)
    return evidence


def decision_path(root, grant):
    return root / RUNTIME / "policies" / grant["job_id"] / f'{grant["ref"]}.json'


def prepare(root, intent, current):
    """Refresh an explicitly requested job. Called only with the publisher lock held."""
    ensure_publishable(root, intent["job_id"])
    previous = dict(intent)
    intent["policy_ref"] = None
    try:
        evidence = evidence_for(root, intent)
        intent["evidence"] = {key: evidence[key] for key in ("title", "quality_ref", "editorial_priority")}
        _, deadline = policy.content(evidence, current)
        if intent.get("editorial_expires_at"):
            deadline = min(deadline, aware_time(intent["editorial_expires_at"]))
            if current >= deadline:
                raise Block("EDITORIAL_WINDOW_EXPIRED")
        plan, account, digest = schedule.evaluate(root, intent, evidence, current, deadline)
        if intent["plan"] and plan != intent["plan"]:
            intent["plan_history"] = [*intent.get("plan_history", []), intent["plan"]]
        intent["plan"] = plan
        grant, payload = policy.decide(intent, account, digest, evidence, current)
        decision = decision_path(root, grant)
        if not decision.exists():
            write_json(decision, grant)
        elif read_json(policy.owner_file(root / RUNTIME / "policies", decision))[0] != grant:
            raise Block("POLICY_DECISION_CHANGED")
        intent.update(status="SCHEDULED", reason=None, policy_ref=grant["ref"])
        if intent != previous:
            schedule.save_intent(root, intent)
        return grant, payload
    except Block as error:
        intent.update(status="BLOCKED", reason=str(error))
        if str(error) in ("EVENT_SUPERSEDED", "EVENT_ALREADY_SUBMITTED") and intent["plan"]:
            intent["plan_history"] = [*intent.get("plan_history", []), intent["plan"]]
            intent["plan"] = None
        if intent != previous:
            schedule.save_intent(root, intent)
        return None


def checkpoint(root, job_id, action, token):
    """Consume one phase of the live decision immediately before the browser action."""
    if action not in policy.ACTIONS:
        raise Block("POLICY_ACTION_INVALID")
    checkpoint_actions(root, job_id, [action], token)


def active_attempt(root, job_id, token):
    attempt = attempt_for(root, job_id)
    if (not attempt or attempt["status"] != "SUBMITTING"
            or not secrets.compare_digest(policy.fingerprint(token), attempt.get("capability", ""))):
        raise Block("POLICY_ATTEMPT_NOT_ACTIVE")
    return attempt


def record_progress(root, job_id, step, token):
    if step not in PROGRESS_STEPS:
        raise Block("PROGRESS_STEP_INVALID")
    ensure_publishable(root, job_id)
    path = attempt_path(root, job_id)
    with file_lock(path.with_suffix(".phase.lock"), fcntl.LOCK_EX):
        attempt = active_attempt(root, job_id, token)
        at = now().isoformat()
        attempt.update(phase=step, phase_at=at)
        attempt["steps"] = [*attempt.get("steps", [])[-47:], {"step": step, "at": at}]
        write_json(path, attempt)


def checkpoint_actions(root, job_id, actions, token):
    """Record execution phases immediately before a connector call."""
    ensure_publishable(root, job_id)
    path = attempt_path(root, job_id)
    with file_lock(path.with_suffix(".phase.lock"), fcntl.LOCK_EX):
        attempt = active_attempt(root, job_id, token)
        pending = list(policy.ACTIONS)
        for consumed in attempt["consumed"]:
            if not pending or consumed != pending.pop(0):
                raise Block("POLICY_ACTION_INVALID")
        if not actions or actions != pending[:len(actions)]:
            raise Block("POLICY_ACTION_ALREADY_CONSUMED_OR_OUT_OF_ORDER")
        gate = ProjectGate(root)
        if gate.state()["mode"] != "running":
            raise Block("PROJECT_PAUSED")
        intent = schedule.get_intent(root, attempt["work"])
        current = now()
        evidence = evidence_for(root, intent)
        account, digest, _ = schedule.account_for(root, intent["plan"]["account_id"])
        schedule.check_due(root, intent, account, current)
        grant, _ = policy.decide(intent, account, digest, evidence, current)
        job, record_digest, _ = local_job(root, job_id)
        decision = policy.owner_file(root / RUNTIME / "policies", decision_path(root, grant))
        if (grant != attempt["decision"] or read_json(decision)[0] != grant
                or record_digest != attempt["approval_sha256"] or job["policy_ref"] != grant["ref"]):
            raise Block("POLICY_DECISION_CHANGED")
        attempt["consumed"].extend(actions)
        if "media_upload" in actions:
            attempt["media_uploaded_at"] = current.isoformat()
        if "publish_submit" in actions:
            attempt["commit_at"] = current.isoformat()
        write_json(path, attempt)


def already_attempted(root, job_id, grant):
    for path in (root / schedule.ATTEMPTS).glob("*.json"):
        if path.stem == job_id or path.name.endswith(".baseline.json"):
            continue
        previous, _ = read_json(path)
        if (previous.get("browser_account") == grant["browser_account"]
                and previous.get("package_sha256") == grant["package_sha256"]
                and (previous["status"] != "BLOCKED_BEFORE_SUBMIT" or previous.get("consumed"))):
            raise Block("PACKAGE_ALREADY_ATTEMPTED")


def submit(root, job_id, run_browser=browser, *, resume_draft=False):
    if not ID.fullmatch(job_id):
        raise Block("WORK_REFERENCE_INVALID")
    gate = ProjectGate(root)
    with gate.work() as running:
        if not running:
            raise Block("PROJECT_PAUSED")
        with file_lock(root / RUNTIME / "browser.lock", fcntl.LOCK_EX):
            return _submit(root, job_id, run_browser, resume_draft=resume_draft)


def _submit(root, job_id, run_browser, *, resume_draft=False, retry=False):
    ensure_publishable(root, job_id)
    previous = attempt_for(root, job_id)
    resume = None
    if resume_draft:
        if not previous or (previous["status"], previous.get("consumed"), previous["decision"]["channel"]) != (
                "BLOCKED_BEFORE_SUBMIT", ["media_upload"], policy.CHANNEL):
            raise Block("NO_RESUMABLE_BROWSER_DRAFT")
        resume = previous
    elif previous and (previous["status"] != "BLOCKED_BEFORE_SUBMIT" or previous.get("consumed")):
        return attempt_result(previous)
    work = job_id.removeprefix("xhs-")
    intent = schedule.get_intent(root, work) if managed_job_id(work, job_id) else None
    if not intent:
        raise Block("MANAGED_INTENT_REQUIRED")
    current = now()
    ready = prepare(root, intent, current)
    if not ready:
        return schedule.summary(root, intent)
    grant, payload = ready
    if resume and grant != resume["decision"]:
        raise Block("DRAFT_EXECUTION_CHANGED")
    plan = intent["plan"]
    account, _, _ = schedule.account_for(root, plan["account_id"])
    try:
        if account["id"] != grant["account_id"] or policy.fingerprint(account) != grant["account_calendar_sha256"]:
            raise Block("ACCOUNT_CALENDAR_CHANGED")
        schedule.check_due(root, intent, account, current)
        already_attempted(root, job_id, grant)
    except Block as error:
        if str(error) != "OUTSIDE_SCHEDULE_WINDOW":
            intent.update(status="BLOCKED", reason=str(error))
            schedule.save_intent(root, intent)
        return schedule.summary(root, intent)
    job = {
        **{key: grant[key] for key in ("project_id", "platform", "job_id", "account_id", "browser_account",
                                         "author_id", "plan_ref", "quality_ref", "content_ref",
                                         "package_manifest", "package_sha256", "expires_at")},
        "mode": "approved_browser", "policy_ref": grant["ref"], "body": payload["body"],
        "ai_generated": payload["ai_generated"], "starts_at": plan["starts_at"],
        "approved_at": intent["requested_at_time"],
    }
    with TemporaryDirectory(prefix="xhs-publish-") as temp:
        staged = stage_package(root, job, Path(temp))
        if (staged["title"] != payload["title"] or staged["format"] != "image"
                or [Path(name).name for name in staged["files"]] != payload["media"]):
            raise Block("PAYLOAD_CHANGED")
        return browser_attempt(root, intent, job, grant, staged, current, run_browser, resume=resume,
                               retries=(previous or {}).get("submit_retries", 0) + int(retry or bool(resume)))


def managed_job_id(work, job_id):
    return bool(policy.WORK.fullmatch(work) and job_id == schedule.job_id(work))


MATCH_RULE = "body_subject_edit_distance_90pct"
MATCH_THRESHOLD = 0.9


def match_details(result):
    details = {}
    similarity = result.get("body_similarity")
    if (type(similarity) in {int, float} and math.isfinite(similarity)
            and 0 <= similarity <= 1):
        details["body_similarity"] = round(float(similarity), 4)
    for key in ("author_match", "title_match", "body_match"):
        if type(result.get(key)) is bool:
            details[key] = result[key]
    rule = result.get("match_rule")
    if isinstance(rule, str) and rule:
        details["match_rule"] = rule
    return details


def verified_publish_time(result, attempt, verified_at):
    value = result.get("published_at")
    submitted_at = attempt.get("commit_at")
    if not isinstance(value, str) or not submitted_at:
        return None
    try:
        published = aware_time(value)
        return published.isoformat() if aware_time(submitted_at) <= published <= verified_at else None
    except (ValueError, TypeError):
        return None


def attempt_result(attempt):
    return {key: attempt.get(key) for key in (
        "job_id", "status", "reason", "attempted_at", "archived", "phase", "phase_at", "editor_page",
        "body_similarity", "match_rule", "author_match", "title_match", "body_match",
    )}


def mcp_attempt(root, options, author, run_browser):
    try:
        mcp.account(root, author)
        report = run_browser({key: options[key] for key in ("account", "title")} | {"action": "baseline"})
        seen = report.get("seen")
        if report.get("status") != "BASELINE_READY" or not isinstance(seen, list) or any(
                not isinstance(identifier, str) or not XHS_ID.fullmatch(identifier) for identifier in seen):
            raise Block(report.get("reason") or "BASELINE_MISSING")
        if [file_hash(Path(name)) for name in options["files"]] != options["mediaHashes"]:
            raise Block("STAGED_MEDIA_CHANGED")
        write_json(Path(options["baseline"]), seen)
        checkpoint_actions(root, options["jobId"], policy.ACTIONS, options["gate"]["token"])
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        return {"status": "BLOCKED_BEFORE_SUBMIT",
                "reason": str(error) if isinstance(error, Block) else "MCP_PREFLIGHT_FAILED"}
    payload = {"title": options["title"], "content": options["body"], "images": options["files"],
               "is_ai_generated": options["ai"], "visibility": "公开可见"}
    try:
        return mcp.publish(root, payload)
    except Block as error:
        return {"status": "UNKNOWN", "reason": str(error)}


def browser_attempt(root, intent, job, grant, staged, current, run_browser, *, resume=None, retries=0):
    job_id = job["job_id"]
    approved = root / RUNTIME / "approved" / f"{job_id}.json"
    write_json(approved, job)
    _, digest, _ = local_job(root, job_id)
    token = secrets.token_hex(32)
    path = attempt_path(root, job_id)
    saved = {
        "job_id": job_id, "work": intent["work"], "approval_sha256": digest, "status": "SUBMITTING",
        "title": staged["title"], "attempted_at": resume["attempted_at"] if resume else current.isoformat(),
        "account_id": job["account_id"], "browser_account": job["browser_account"],
        "package_sha256": job["package_sha256"], "decision": grant,
        "consumed": resume["consumed"] if resume else [],
        "steps": resume.get("steps", []) if resume else [],
        "capability": policy.fingerprint(token),
        "submit_retries": retries,
        "last_attempt_at": current.isoformat(),
    }
    write_json(path, saved)
    baseline = path.with_suffix(".baseline.json")
    baseline.unlink(missing_ok=True)
    options = {
        **staged, "action": "submit", "jobId": job_id, "account": job["browser_account"],
        "resumeDraft": bool(resume),
        "draftPage": resume.get("editor_page") if resume else None,
        "mediaHashes": [file_hash(Path(name)) for name in staged["files"]],
        "body": job["body"], "ai": job["ai_generated"], "baseline": str(baseline),
        "gate": {"python": sys.executable, "cwd": str(root), "token": token},
    }
    try:
        result = (mcp_attempt(root, options, grant["author_id"], run_browser)
                  if grant["channel"] == policy.MCP_CHANNEL else run_browser(options))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        result = {"status": "UNKNOWN", "reason": "BROWSER_RESULT_MISSING"}
    saved = attempt_for(root, job_id)
    status = result.get("status")
    if "publish_submit" in saved["consumed"]:
        status = status if status in {"ACCEPTED", "IN_REVIEW"} else "UNKNOWN"
    else:
        status = "BLOCKED_BEFORE_SUBMIT"
    reason = result.get("reason")
    saved.update(status=status, reason=reason, submission_reason=reason)
    if result.get("phase") in PROGRESS_STEPS and result["phase"] != saved.get("phase"):
        saved.update(phase=result["phase"], phase_at=now().isoformat())
    editor_page = result.get("editor_page")
    if isinstance(editor_page, str) and re.fullmatch(r"p[1-9][0-9]*", editor_page):
        saved["editor_page"] = editor_page
    saved.pop("capability", None)
    write_json(path, saved)
    return attempt_result(saved)


def verification_due(attempt, current):
    status = attempt["status"]
    info = attempt.get("verification") or {}
    if info.get("state") in {"manual", "exhausted"}:
        return False
    if status == "VERIFIED_PUBLIC":
        return not attempt.get("archived") and (
            not info.get("next_at") or current >= aware_time(info["next_at"]))
    if (status not in IN_FLIGHT or attempt.get("reason") in USER_ACTION_REASONS
            or ("consumed" in attempt and not schedule.submitted(attempt))):
        return False
    stored = info.get("next_at")
    checked = attempt.get("last_checked_at")
    return current >= aware_time(stored) if stored else (
        not checked or current >= aware_time(checked) + timedelta(minutes=VERIFY_BACKOFF[0]))


def verify_with_backoff(root, job_id, run_browser, gate):
    attempt = attempt_for(root, job_id)
    current = now()
    if not attempt or not verification_due(attempt, current):
        return None
    path = attempt_path(root, job_id)
    count = (attempt.get("verification") or {}).get("count", 0) + 1
    delay = VERIFY_BACKOFF[min(count - 1, len(VERIFY_BACKOFF) - 1)]
    # Reserve the retry before opening the browser so a worker crash still respects backoff.
    history = list((attempt.get("verification") or {}).get("history", []))[-len(VERIFY_BACKOFF):]
    history.append({"at": current.isoformat(), "result": "started"})
    info = {"state": "pending", "count": count, "checked_at": current.isoformat(),
            "next_at": (current + timedelta(minutes=delay)).isoformat(), "history": history}
    if count >= len(VERIFY_BACKOFF) + 1:
        info.update(state="exhausted", next_at=None)
    write_json(path, {**attempt, "verification": info})
    try:
        result = reconcile_locked(root, job_id, None, run_browser, gate)
    except DISPATCH_ERRORS:
        result = {"job_id": job_id, "status": "UNKNOWN", "reason": "VERIFICATION_ATTEMPT_ERROR"}
    latest = attempt_for(root, job_id)
    reason = result.get("reason")
    history[-1].update(result=result.get("status"), reason=reason)
    if result.get("status") in {"VERIFIED_PUBLIC", "FAILED"}:
        info.update(state="resolved", next_at=None)
    elif reason in USER_ACTION_REASONS or reason in {"BASELINE_MISSING", "PRE_RESET_TASK"}:
        info.update(state="manual", next_at=None)
    write_json(path, {**latest, "verification": info})
    return result


def reconcile(root, job_id, note_id=None, run_browser=browser, *, automatic=False):
    gate = ProjectGate(root)
    with gate.work() as running:
        if not running:
            raise ValueError("项目已暂停，回执登记与归档等待恢复")
        with file_lock(root / RUNTIME / "browser.lock", fcntl.LOCK_EX):
            if automatic:
                return verify_with_backoff(root, job_id, run_browser, gate)
            return reconcile_locked(root, job_id, note_id, run_browser, gate)


def reconcile_locked(root, job_id, note_id, run_browser, gate):
    job, digest, _ = local_job(root, job_id)
    attempt = root / RUNTIME / "attempts" / f"{job_id}.json"
    current, _ = read_json(confined(attempt.parent, attempt))
    if current["approval_sha256"] != digest:
        raise ValueError("核准任务与原提交不符")
    reset = gate.state()["lastResetAt"]
    receipt_path = RECEIPTS / f"xhs-{job_id}.json"
    has_receipt = (root / receipt_path).is_file()
    submitted = schedule.submitted(current)
    if reset and aware_time(job["approved_at"]) <= aware_time(reset) and not (has_receipt or submitted):
        return {"job_id": job_id, "status": "BLOCKED", "reason": "PRE_RESET_TASK"}
    if has_receipt:
        receipt, _ = read_json(confined(root / RECEIPTS, root / receipt_path))
        if any(receipt.get(key) != job[job_key] for key, job_key in (
                ("publish_job_id", "job_id"), ("account_id", "account_id"), ("platform", "platform"),
                ("package_manifest", "package_manifest"), ("package_sha256", "package_sha256"))):
            raise ValueError("既有回执与当前核准任务不符")
        matched = match_details(current)
    else:
        if current["status"] not in IN_FLIGHT or ("consumed" in current and not submitted):
            raise ValueError("此任务未进入提交状态")
        baseline_path = attempt.with_suffix(".baseline.json")
        if not baseline_path.is_file():
            write_json(attempt, {**current, "status": "UNKNOWN", "reason": "BASELINE_MISSING",
                                 "last_checked_at": now().isoformat()})
            return {"job_id": job_id, "status": "UNKNOWN", "reason": "BASELINE_MISSING"}
        baseline, _ = read_json(confined(attempt.parent, baseline_path))
        if (not isinstance(baseline, list)
                or any(not isinstance(item, str) or not XHS_ID.fullmatch(item) for item in baseline)):
            raise ValueError("提交前的笔记记录无效")
        if note_id is not None and not XHS_ID.fullmatch(note_id):
            raise ValueError("小红书笔记 ID 无效")
        result = run_browser({"action": "reconcile", "account": job["browser_account"],
                              "author": job["author_id"], "title": current["title"],
                              "body": job["body"], "baseline": baseline, "noteId": note_id})
        matched = match_details(result)
        if result.get("status") == "VERIFIED_PUBLIC" and "match_rule" in result:
            if (matched.get("match_rule") != MATCH_RULE
                    or matched.get("author_match") is not True
                    or matched.get("title_match") is not True
                    or matched.get("body_match") is not True
                    or matched.get("body_similarity", -1) < MATCH_THRESHOLD):
                result = {**result, "status": "UNKNOWN", "reason": "PUBLIC_MATCH_RULE_NOT_MET"}
        if result.get("status") != "VERIFIED_PUBLIC":
            status = result.get("status")
            if status not in {"ACCEPTED", "IN_REVIEW", "FAILED"}:
                status = current["status"] if current["status"] in {"ACCEPTED", "IN_REVIEW"} else "UNKNOWN"
            reason = result.get("reason")
            current.update(status=status, reason=reason, reconcile_reason=reason,
                           last_checked_at=now().isoformat(), **matched)
            write_json(attempt, current)
            return attempt_result(current)
        identifier = result["note_id"]
        if not XHS_ID.fullmatch(identifier) or identifier in baseline:
            raise ValueError("公开笔记与本次发布不匹配")
        verified_at = now()
        published_at = verified_publish_time(result, current, verified_at)
        evidence = {
            "source": "xiaohongshu_public_note_view",
            "author_id": job["author_id"], "note_id": identifier,
            "title": current["title"], "body_sha256": sha256(job["body"].encode()).hexdigest(),
            "verified_at": verified_at.isoformat(), "source_published_at": published_at, **matched,
        }
        evidence_path = RUNTIME / "evidence" / f"{job_id}.json"
        receipt = {
            "schema_version": "1.0", "environment": "production", "project_id": PROJECT,
            "publication_status": "VERIFIED_PUBLIC", "account_id": job["account_id"],
            "platform": "xiaohongshu", "publish_job_id": job_id, "receipt_ref": receipt_path.as_posix(),
            "content_ref": job["content_ref"], "platform_content_id": identifier,
            "public_evidence_ref": evidence_path.as_posix(), "verified_at": evidence["verified_at"],
            "published_at": published_at, "public_url": f"https://www.xiaohongshu.com/explore/{identifier}",
            "package_manifest": job["package_manifest"], "package_sha256": job["package_sha256"],
        }
        # Commit the evidence before making the outbox receipt visible to the archiver.
        write_json(root / evidence_path, evidence)
        write_json(root / receipt_path, receipt)
    archived = archive_receipt(root, receipt_path)
    current.update(status="VERIFIED_PUBLIC", archived=True, reason=None,
                   reconcile_reason=None, **matched)
    write_json(attempt, current)
    return {"job_id": job_id, "status": "VERIFIED_PUBLIC", "receipt": str(receipt_path),
            "archive": archived, **matched}

def daily_pick(root, worker, *, preview=False, nonblocking=False):
    from .xhs_daily import shortlist

    if preview:
        return shortlist(root, worker, now())
    gate = ProjectGate(root)
    with gate.work() as running:
        if not running:
            return {"status": "paused", "candidates": []}
        mode = fcntl.LOCK_EX | fcntl.LOCK_NB if nonblocking else fcntl.LOCK_EX
        with file_lock(worker / RUNTIME / "browser.lock", mode) as locked:
            if not locked:
                return {"status": "publication_busy", "candidates": []}
            current = now()
            result = shortlist(root, worker, current)
            account, _, _ = schedule.account_for(worker, None)
            enabled = account.get("auto_select_daily") is True
            result["automatic_intake"] = enabled
            if enabled and result["status"] == "ready":
                generation = gate.state()["lastResetAt"]
                replaces = replacement_for(worker, account, result["date"], generation, current)
                for selected in result["candidates"]:
                    if aware_time(selected["decision_not_before"]) > current:
                        result["status"] = "waiting_for_fallback"
                        break
                    if aware_time(selected["starts_at"]) > current + timedelta(minutes=5):
                        result["status"] = "waiting_for_window"
                        break
                    selection = {**selected, "replaces": replaces} if replaces else selected
                    registration = register_intent(root, worker, selected["work"], account["id"],
                                                    None, False, generation, current, auto_selection=selection)
                    result["registration"] = registration
                    if registration["status"] == "SCHEDULED":
                        result.update(status="registered", recommended=selection)
                        result["reserved"] += 1
                        result["remaining"] -= 1
                        break
                    result["status"] = "registration_blocked"
                    result["excluded"].append({"work": selected["work"], "flow": selected["flow"],
                                               "reason": registration.get("reason")})
            result["checked_at"] = current.isoformat()
            result["reset"] = gate.state()["lastResetAt"]
            write_json(worker / RUNTIME / "daily-selection.json", result)
            return result



def replacement_for(worker, account, date, generation, current):
    """Associate a new plan with one failed same-day automatic slot, after release."""
    rows = schedule.intents(worker)
    referenced = {(item.get("daily_selection") or {}).get("replaces") for item in rows
                  if item.get("status") == "SCHEDULED"}
    released = []
    for row in rows:
        job_id = row["job_id"]
        plan = row.get("plan")
        if (not row.get("daily_selection") or not plan or row["reset"] != generation
                or plan["account_id"] != account["id"] or plan["starts_at"][:10] != date or job_id in referenced):
            continue
        attempt = attempt_for(worker, job_id)
        if attempt:
            due = schedule.draft_retry_at(attempt, plan)
            blocked = (attempt["status"] == "BLOCKED_BEFORE_SUBMIT" and "consumed" in attempt
                       and "publish_submit" not in attempt["consumed"] and
                       (current >= aware_time(plan["expires_at"]) or
                        (bool(attempt["consumed"]) and not due)))
        else:
            blocked = row["status"] == "BLOCKED" and row.get("reason") in schedule.FINAL_CONTENT_BLOCKS
        if blocked:
            released.append((plan["starts_at"], job_id))
    return max(released)[1] if released else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("probe", help="只读核验账号、图文与视频入口")
    commands.add_parser("probe-mcp", help="只读核验本地开源服务及图文发布工具")
    batch = commands.add_parser("dispatch", help="提交到期的受控核准任务，并核对已提交任务")
    batch.add_argument("--quiet", action="store_true", help="队列为空时无输出")
    request = commands.add_parser("request", help="提交指定图文工单，自动排期和核验")
    request.add_argument("work")
    request.add_argument("--account", help="指定项目账号编号")
    timing = request.add_mutually_exclusive_group()
    timing.add_argument("--at", help="指定带时区的 ISO 8601 排期")
    timing.add_argument("--now", action="store_true", help="立即执行指定工单，保留账号频率与防重检查")
    daily = commands.add_parser("daily", help="今日择优，按账号的自动收稿配置决定是否登记")
    daily.add_argument("--preview", action="store_true", help="只读预览今日精选")
    commands.add_parser("status", help="读取排期、放行和发布状态").add_argument("work")
    submit_cmd = commands.add_parser("submit", help="在原窗口恢复尚未发布的任务")
    submit_cmd.add_argument("job_id")
    submit_cmd.add_argument("--resume-draft", action="store_true", help="继续已上传图片但尚未提交的 Ego Lite 草稿")
    phase = commands.add_parser("_checkpoint", help=argparse.SUPPRESS)
    phase.add_argument("job_id")
    phase.add_argument("action")
    progress = commands.add_parser("_progress", help=argparse.SUPPRESS)
    progress.add_argument("job_id")
    progress.add_argument("step")
    verify = commands.add_parser("reconcile")
    verify.add_argument("job_id")
    verify.add_argument("--note-id", help="核对创作后台可见的具体笔记 ID")
    args = parser.parse_args()
    worker = PUBLISH_RUNTIME if ROOT == LIVE_ROOT else ROOT
    try:
        if args.command == "probe":
            result = browser({"action": "probe"})
        elif args.command == "probe-mcp":
            result = mcp.probe(worker)
        elif args.command == "request":
            result = new_intent(ROOT, worker, args.work, args.account, args.at, immediate=args.now)
            if args.now and result["status"] in {"SCHEDULED", "BLOCKED_BEFORE_SUBMIT"}:
                result = submit(worker, result["job_id"])
        elif args.command == "daily":
            result = daily_pick(LIVE_ROOT if worker == PUBLISH_RUNTIME else ROOT, worker, preview=args.preview)
        elif args.command == "status":
            intent = schedule.get_intent(worker, schedule.work_ref(args.work))
            if not intent:
                raise Block("MANAGED_INTENT_NOT_FOUND")
            result = schedule.summary(worker, intent)
            attempt = attempt_for(worker, intent["job_id"]) or {}
            result["steps"] = attempt.get("steps", [])
        elif args.command in {"_checkpoint", "_progress"}:
            if not ID.fullmatch(args.job_id):
                raise Block("WORK_REFERENCE_INVALID")
            token = sys.stdin.read(128)
            if args.command == "_checkpoint":
                checkpoint(worker, args.job_id, args.action, token)
            else:
                record_progress(worker, args.job_id, args.step, token)
            return
        elif args.command == "submit":
            result = submit(worker, args.job_id, resume_draft=args.resume_draft)
        elif args.command == "dispatch":
            result = dispatch(worker)
            if args.quiet and not result:
                return
        else:
            result = reconcile(worker, args.job_id, args.note_id)
        print(json.dumps(result, ensure_ascii=False))
    except Block as error:
        if args.command in {"_checkpoint", "_progress"}:
            parser.exit(2, f"POLICY_BLOCK={error}\n")
        parser.exit(2, f"小红书发布任务未完成：{error}\n")
    except DISPATCH_ERRORS as error:
        parser.exit(2, f"小红书发布任务未完成：{error}\n")


def dispatch(root):
    gate = ProjectGate(root)
    results = []
    with gate.work() as running:
        if not running:
            return results
        with file_lock(root / RUNTIME / "browser.lock", fcntl.LOCK_EX):
            current = now()
            managed = sorted(schedule.intents(root), key=lambda intent: (
                (intent.get("evidence") or {}).get("editorial_priority") != "major_launch",
                (intent.get("daily_selection") or {}).get("selection_reason") != "hotspot",
                (intent.get("plan") or {}).get("expires_at") or "9999", intent["requested_at_time"],
            ))
            for intent in managed:
                job_id = intent["job_id"]
                try:
                    if retired_job(root, job_id):
                        continue
                    if intent["reset"] != gate.state()["lastResetAt"]:
                        continue
                    attempt = attempt_for(root, job_id)
                    if (attempt and attempt["status"] == "SUBMITTING" and "consumed" in attempt
                            and not schedule.submitted(attempt)):
                        attempt.update(status="BLOCKED_BEFORE_SUBMIT", reason="INTERRUPTED_BEFORE_SUBMIT")
                        attempt.pop("capability", None)
                        write_json(attempt_path(root, job_id), attempt)
                        results.append(attempt_result(attempt))
                        continue
                    if attempt:
                        retry_at = schedule.draft_retry_at(attempt, intent.get("plan"))
                        if (retry_at and retry_at <= current < aware_time(intent["plan"]["expires_at"])
                                and not intent.get("immediate")
                                and attempt.get("decision", {}).get("channel") == policy.CHANNEL):
                            results.append(_submit(root, job_id, browser, resume_draft=True))
                        elif (attempt["status"] == "BLOCKED_BEFORE_SUBMIT" and not attempt.get("consumed")
                              and attempt.get("reason") in mcp.RETRYABLE
                              and attempt.get("decision", {}).get("channel") == policy.MCP_CHANNEL
                              and attempt.get("submit_retries", 0) < MAX_MCP_RETRIES and intent.get("plan")
                              and not intent.get("immediate")
                              and aware_time(attempt.get("last_attempt_at") or attempt["attempted_at"])
                              + timedelta(minutes=2 ** attempt.get("submit_retries", 0)) <= current
                              < aware_time(intent["plan"]["expires_at"])):
                            results.append(_submit(root, job_id, browser, retry=True))
                        continue
                    before = (intent["status"], intent.get("reason"), intent["plan"])
                    if prepare(root, intent, current) and aware_time(intent["plan"]["starts_at"]) <= now():
                        results.append(_submit(root, job_id, browser))
                    elif before != (intent["status"], intent.get("reason"), intent["plan"]):
                        results.append(schedule.summary(root, intent))
                except DISPATCH_ERRORS as error:
                    results.append({"job_id": job_id, "status": "BLOCKED", "reason": str(error)})
    due = []
    for path in sorted((root / schedule.ATTEMPTS).glob("xhs-W*.json")):
        if path.name.endswith(".baseline.json"):
            continue
        try:
            state = attempt_for(root, path.stem)
            if state and verification_due(state, now()):
                verification = state.get("verification") or {}
                due.append((verification.get("checked_at") or state.get("last_checked_at") or "",
                            path.stem))
        except DISPATCH_ERRORS as error:
            results.append({"job_id": path.stem, "status": "BLOCKED", "reason": str(error)})
    if due:
        job_id = min(due)[1]
        try:
            result = reconcile(root, job_id, automatic=True)
            if result:
                results.append(result)
        except DISPATCH_ERRORS as error:
            results.append({"job_id": job_id, "status": "BLOCKED", "reason": str(error)})
    return results


if __name__ == "__main__":
    main()
