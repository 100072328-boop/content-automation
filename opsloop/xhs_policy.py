"""Reviewed content, target account and execution checks for Xiaohongshu."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

from . import content_expiry, graphic_handoff, planning_handoff, publication_corrections, quality_receipt as quality, xhs_payload
from .production_receipt import asset_bytes, graphic_works, manifest_links, read_package
from .project_control import LIVE_ROOT, PROJECT, PUBLISH_RUNTIME
from .publish_archive import DIGEST, aware_time, confined, read_json

RUNTIME = Path("data/xhs-publish")
CONFIG = RUNTIME / "config"
CHANNEL = "ego_lite_creator"
MCP_CHANNEL = "xiaohongshu_mcp"
FORMAT = "image_note"
ACTIONS = ["media_upload", "publish_submit"]
ACCOUNT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
AUTHOR = re.compile(r"[a-f0-9]{24}")
WORK = re.compile(r"W[1-9][0-9]{0,11}")
EVIDENCE_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error)


class Block(ValueError):
    pass


def now():
    return datetime.now(timezone.utc)


def fingerprint(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode()).hexdigest()


def owner_file(root, path):
    path = confined(root, path)
    if path.stat().st_uid != root.stat().st_uid or path.stat().st_mode & 0o077:
        raise ValueError("发布配置须由工作目录所有者保管，文件权限设为 0600")
    return path


def setting(root, relative):
    path = root / CONFIG / relative
    if not path.exists():
        return None, None
    return read_json(owner_file(root / CONFIG, path))


def source_evidence(root, work, reset, *, home=None, workspace=None, require_review=True):
    """Resolve a real delivered work and its newest review, including pending re-reviews."""
    workspace = workspace or (LIVE_ROOT if root == PUBLISH_RUNTIME else root)
    home = home or planning_handoff.HARNESS_HOME
    try:
        matches = planning_handoff.harness_roles(home, workspace, quality.ROLE_NAMES)
        if not {"control", "quality", "article"} <= matches.keys():
            raise Block("HARNESS_ROLES_UNAVAILABLE")
        uri = (home / "coordination.sqlite").resolve(strict=True).as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=4)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            entries = graphic_works(db, matches, workspace, work)
            row = next((entry for entry in entries if quality.delivered(entry)), None)
            if row is None:
                raise Block("DELIVERY_NOT_FOUND")
            tag = quality.SOURCE_TITLE.match(row["title"])
            if not tag:
                raise Block("DELIVERY_NOT_FOUND")
            flow = tag[1]
            if reset and row["created_at"] / 1000 <= aware_time(reset).timestamp():
                raise Block("PRE_RESET_TASK")
            if graphic_handoff.retired(root, flow, work):
                raise Block("CONTENT_RETIRED")
            package = None
            for link in manifest_links(row["result_summary"] or ""):
                path = Path(link)
                if path.is_absolute():
                    path = path.relative_to(workspace)
                package = read_package(root, row, flow, PROJECT, path)
                if package:
                    break
            if package is None:
                raise Block("PACKAGE_INVALID")
            focus = {}
            reporting_publisher = None
            if workspace == LIVE_ROOT:
                _, pool = planning_handoff.live_pool_state(workspace, now())
                if pool is None:
                    raise Block("TOPIC_POOL_UNVERIFIED")
                topic = next((angle for category in ("active", "backups")
                              for slot in pool.get(category, []) for angle in slot["angles"]
                              if angle.get("editorial_focus") and planning_handoff.flow_for(angle, reset) == flow), {})
                focus = topic.get("editorial_focus", {})
                reporting_publisher = topic.get("reporting_publisher")
                if not focus:
                    raise Block("AI_FOCUS_NOT_CURRENT")
            reviewed = quality.review_source(root, work, package)
            binding = {"source_work": work, "manifest": package["manifest"],
                       "package_sha256": package["sha256"],
                       "structure_review_required": reviewed.get("structure_review_required") is True}
            for key in ("card_order", "card_sha256"):
                if key in reviewed:
                    binding[key] = reviewed[key]
            if not require_review:
                return binding
            source_deadline = content_expiry.source_deadline(
                flow, content_expiry.flow_deadlines(workspace, reset), package)
            for review in graphic_works(db, matches, workspace, role="quality"):
                match = quality.REVIEW_TITLE.match(review["title"])
                if not match or match.groups() != (flow, work) or review["created_at"] < row["delivered_at"]:
                    continue
                if not quality.delivered(review):
                    raise Block("QUALITY_REVIEW_PENDING")
                if (content_expiry.expired(source_deadline, datetime.fromtimestamp(review["delivered_at"] / 1000, timezone.utc))
                        or content_expiry.expired(content_expiry.work_deadline(row["delivered_at"]),
                                                  datetime.fromtimestamp(review["delivered_at"] / 1000, timezone.utc))):
                    raise Block("QUALITY_REVIEW_EXPIRED")
                line = (review["result_summary"] or "").strip().partition("\n")[0].strip()
                # Background publication runs outside the Desktop project. Read the
                # mirrored receipt by its authoritative Harness hash, with legacy fallback.
                receipt = quality.parse_receipt(line, flow, review["work_ref"], binding, root=root)
                if receipt is None and root != workspace:
                    receipt = quality.parse_receipt(line, flow, review["work_ref"], binding, root=workspace)
                if not receipt:
                    raise Block("QUALITY_RECEIPT_INVALID")
                if (receipt["code"] == "QUALITY_CLEAR" and focus.get("plan_required")
                        and not receipt["summary"].startswith("AI 主线通过。")):
                    raise Block("QUALITY_AI_FOCUS_UNCONFIRMED")
                if receipt["code"] != "QUALITY_CLEAR":
                    raise Block(receipt["code"])
                manifest, manifest_digest = read_json(root / package["manifest"])
                if manifest_digest != package["sha256"]:
                    raise Block("PACKAGE_CHANGED")
                if workspace == LIVE_ROOT:
                    pending = publication_corrections.pending(planning_handoff.selection.store_root(workspace))
                    citations = {citation.get("source_url") for citation in manifest.get("citation_map", {}).get("note", [])}
                    if any(item["source_url"] in citations for item in pending):
                        raise Block("SOURCE_CORRECTION_PENDING")
                return {
                    **binding, "flow": flow, "title": package["title"],
                    "source_deadline": source_deadline,
                    "format": manifest["content_variant"]["format"],
                    "editorial_priority": package["editorial_priority"],
                    "quality_ref": review["work_ref"], "quality_sha256": sha256(line.encode()).hexdigest(),
                    "manifest_data": manifest, "note": asset_bytes(package["note"]).decode("utf-8"),
                    "reporting_publisher": reporting_publisher,
                }
            raise Block("QUALITY_RECEIPT_MISSING")
    except Block:
        raise
    except EVIDENCE_ERRORS as error:
        raise Block("HARNESS_OR_PACKAGE_UNAVAILABLE") from error


def content(evidence, current):
    variant = evidence["manifest_data"]["content_variant"]
    if evidence["format"] != FORMAT or variant["title"] != evidence["title"]:
        raise Block("FORMAT_UNSUPPORTED")
    body = xhs_payload.note_body(evidence["title"], evidence["note"])
    publisher = evidence.get("reporting_publisher")
    if publisher:
        title = evidence["title"]
        attributed = re.search(r"据|称|报道|披露|爆料|消息", title) or re.search(
            rf"{re.escape(publisher)}\s*(?:评测|测评|实测)", title)
        if publisher not in body[:250] or not attributed:
            raise Block("REPORT_ATTRIBUTION_REQUIRED")
    cards = variant["card_order"]
    if problem := xhs_payload.text_problem(evidence["title"], body):
        raise Block(problem)
    if (not 1 <= len(cards) <= 6
            or any(Path(card).suffix.lower() not in {".png", ".jpg", ".jpeg"} for card in cards)):
        raise Block("PAYLOAD_INVALID")
    try:
        citations = evidence["manifest_data"]["citation_map"]["note"]
        deadlines = []
        for citation in citations:
            if (citation["status"] != "verified" or citation["use_scope"] != "external_reference_allowed"
                    or not citation["rights_ref"] or not citation["publisher"] or citation["publisher"] not in body
                    or not citation["source_url"]):
                raise Block("SOURCE_RIGHTS_INVALID")
            deadlines.append(aware_time(citation["valid_until"]))
        if not deadlines:
            raise Block("SOURCE_RIGHTS_INVALID")
        if evidence.get("source_deadline") is not None:
            if content_expiry.expired(evidence["source_deadline"], current):
                raise Block("SOURCE_OVER_36_HOURS")
            deadlines.append(evidence["source_deadline"])
        deadline = min(deadlines)
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        if isinstance(error, Block):
            raise
        raise Block("SOURCE_RIGHTS_INVALID") from error
    if deadline <= current:
        raise Block("SOURCE_RIGHTS_EXPIRED")
    return {"format": FORMAT, "title": evidence["title"], "body": body,
            "media": cards, "visibility": "public", "ai_generated": True}, deadline


def decide(intent, account, account_sha256, evidence, current):
    """Bind an execution to the reviewed package, target account and schedule."""
    payload, rights_until = content(evidence, current)
    channel = account.get("channel", CHANNEL)
    if channel not in (CHANNEL, MCP_CHANNEL):
        raise Block("PUBLISH_CHANNEL_UNSUPPORTED")
    author = account.get("author_id")
    identity = account.get("browser_account")
    if not isinstance(author, str) or not AUTHOR.fullmatch(author) or (
            not isinstance(identity, str) or not DIGEST.fullmatch(identity)):
        raise Block("ACCOUNT_IDENTITY_UNVERIFIED")
    plan = intent["plan"]
    expires = min(rights_until, aware_time(plan["expires_at"]))
    if not aware_time(plan["starts_at"]) < expires or current >= expires:
        raise Block("EXECUTION_WINDOW_EXPIRED")
    binding = {
        "schema_version": "2.0", "project_id": PROJECT, "platform": "xiaohongshu",
        "channel": channel, "actions": ACTIONS, "job_id": intent["job_id"], "reset": intent["reset"],
        "account_id": account["id"], "browser_account": identity, "author_id": author,
        "account_calendar_sha256": account_sha256, "plan_ref": plan["ref"], "plan_version": plan["version"],
        "plan_sha256": fingerprint(plan), "content_ref": evidence["source_work"],
        "package_manifest": evidence["manifest"], "package_sha256": evidence["package_sha256"],
        "quality_ref": evidence["quality_ref"], "quality_sha256": evidence["quality_sha256"],
        "payload_sha256": fingerprint(payload), "expires_at": expires.isoformat(),
    }
    return {**binding, "ref": "XHS-EXECUTION-" + fingerprint(binding)}, payload
