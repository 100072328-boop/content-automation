"""Validate and read internal C05 receipts from the Harness work ledger."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
import sqlite3
import sys

from . import concrete_structure, content_expiry, external_materials, graphic_handoff, planning_handoff, publish_archive, xhs_design_engine, xhs_payload
from .production_receipt import asset_bytes, graphic_works, package_for
from .project_control import LIVE_ROOT, PROJECT, PUBLISH_RUNTIME, ProjectGate, write_json

FLOW = r"FLOW-\d{8}-\d{2,}"
SOURCE_TITLE = re.compile(rf"^\[({FLOW})(?=\s|[｜|\]])")
REVIEW_TITLE = re.compile(rf"^\[({FLOW}) (?:正式内部送检|内部质检)\] ReviewContentVariant[｜|](W\d+)[｜|]")
LEGACY_REFUSAL = re.compile(r"^\*\*C05 工单：#(W\d+)｜受理状态：未正式受理（存在阻断）\*\*$")
RESULTS = {
    "QUALITY_CLEAR": "内部质检通过",
    "QUALITY_REWORK": "退回返工",
    "QUALITY_BLOCKED": "质检阻断",
    "QUALITY_UNVERIFIED": "质检待核实",
    "QUALITY_REVIEW_REQUIRED": "待人工复核",
}
PREFIX = "质检回执 "
MAX_RECEIPT_CHARS = 160000
FILE_PREFIX = "质检回执文件 "
RECEIPT_DIRECTORY = "data/quality-receipts"
HARNESS_SUMMARY_LIMIT = 2000
DONE = ("done", "done", "delivered")
ROLE_NAMES = {"跨行业内容总控bot": "control", "跨行业内容质检bot": "quality",
              "跨行业内容图文bot": "article", "跨行业内容视频bot": "video"}


def delivered(row):
    return (row["status"], row["work_status"], row["delivery_status"]) == DONE and row["delivered_at"]


def source_for(root, row, flow, reset, media):
    if (not delivered(row) or graphic_handoff.retired(root, flow, row["work_ref"])
            or not (match := SOURCE_TITLE.match(row["title"])) or match[1] != flow
            or (reset and row["created_at"] / 1000 <= reset.timestamp())):
        return None
    package = package_for(root, row, flow, PROJECT, media=media)
    if package:
        package["deliveredAt"] = row["delivered_at"]
    return package


def source_package(db, matches, root, row, flow, work, reset):
    for media in ("article", "video"):
        for entry in graphic_works(db, matches, root, work, role=media):
            if not delivered(entry) or entry["delivered_at"] > row["created_at"]:
                continue
            if package := source_for(root, entry, flow, reset, media):
                return package
    return None


def review_source(root, work, package):
    path = publish_archive.confined(root / "交付", root / package["manifest"])
    manifest, digest = publish_archive.read_json(path)
    if digest != package["sha256"]:
        raise ValueError("送检清单已变化")
    variant, entries = publish_archive.manifest_files(manifest)
    if publish_archive.actual_package_files(path.parent, path.name) != set(entries):
        raise ValueError("成品目录包含清单外文件或缺失文件")
    for name, (size, expected) in entries.items():
        asset = publish_archive.confined(path.parent, path.parent / name)
        if asset.stat().st_size != size:
            raise ValueError(f"送检文件大小不符：{name}")
        digest = sha256()
        with asset.open("rb") as handle:
            remaining = size
            while remaining:
                block = handle.read(min(remaining, 1024 * 1024))
                if not block:
                    break
                digest.update(block)
                remaining -= len(block)
            if remaining or handle.read(1) or digest.hexdigest() != expected:
                raise ValueError(f"送检文件哈希不符：{name}")
    materials = external_materials.verify_manifest(manifest, path.parent, entries)
    production_check = manifest.get("production_check", {})
    if not isinstance(production_check, dict):
        raise ValueError("送检清单生产检查无效")
    marker = production_check.get("concrete_structure_review")
    if marker not in (None, "pass"):
        raise ValueError("送检清单具象主体结构检查未通过")
    result = {"title": variant["title"], "format": variant["format"], "source_work": work,
              "manifest": package["manifest"], "package_sha256": package["sha256"],
              "structure_review_required": marker == "pass"}
    if materials:
        result["material_sources"] = materials
    if variant["format"] == "image_note":
        cards = variant.get("card_order")
        engine = xhs_design_engine.package_uses_engine(variant)
        if (not isinstance(cards, list) or not cards or (not engine and len(cards) > 6)
                or len(set(cards)) != len(cards) or any(name not in entries for name in cards)):
            raise ValueError("送检图卡页序无效")
        result["card_order"] = list(cards)
        result["card_sha256"] = [entries[name][1] for name in cards]
        if engine:
            if marker != "pass":
                raise ValueError("设计引擎送检缺少 C03 结构检查")
            for field in ("visual_review_file", "render_source_file"):
                if variant.get(field) not in entries:
                    raise ValueError("设计引擎送检缺少自审或排版源文件")
                result[field] = variant[field]
            result["visual_engine"] = xhs_design_engine.VERSION
        note_file = variant["note_file"]
        note = asset_bytes((publish_archive.confined(path.parent, path.parent / note_file),
                            *entries[note_file])).decode("utf-8")
        body = xhs_payload.note_body(variant["title"], note)
        result["publication_text_problem"] = xhs_payload.text_problem(variant["title"], body)
    return result



def short(value, limit):
    return isinstance(value, str) and 0 < len(value.strip()) <= limit and not any(
        ord(ch) < 32 for ch in value
    )


def receipt_file(root, work, digest):
    if not re.fullmatch(r"W\d+", work) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("质检回执文件标识无效")
    return root / RECEIPT_DIRECTORY / f"{work}-{digest}.json"


def save_receipt(root, flow, work, source, receipt):
    payload = json.dumps(receipt, ensure_ascii=False)
    if not parse_receipt(PREFIX + payload, flow, work, source):
        raise ValueError("完整质检回执未通过结构、成品哈希或结果校验")
    digest = sha256(payload.encode("utf-8")).hexdigest()
    destinations = [root]
    if root == LIVE_ROOT and PUBLISH_RUNTIME.is_dir():
        destinations.append(PUBLISH_RUNTIME)
    for destination in destinations:
        path = receipt_file(destination, work, digest)
        if path.exists():
            if path.read_bytes() != payload.encode("utf-8"):
                raise ValueError("现有质检回执文件与哈希不一致")
        else:
            write_json(path, receipt)
    return FILE_PREFIX + json.dumps({"sha256": digest}, separators=(",", ":"))


def truncated_receipt(summary):
    line = (summary or "").strip().partition("\n")[0]
    if len(line) != HARNESS_SUMMARY_LIMIT or not line.startswith(PREFIX):
        return False
    try:
        json.loads(line[len(PREFIX):])
    except ValueError:
        return True
    return False


def parse_receipt(line, flow, work, source, *, root=None):
    """Use only the bounded, versioned receipt first line.

    Packages made under the concrete-object gate carry
    ``structure_review_required`` and must return schema 1.1 with the exact
    card order and per-page hashes.  Unmarked historical packages may keep
    using a valid 1.0 receipt.
    """
    try:
        if line.startswith(FILE_PREFIX) and root is not None:
            link = json.loads(line[len(FILE_PREFIX):])
            digest = link.get("sha256")
            if not isinstance(digest, str):
                return None
            path = publish_archive.confined(root / RECEIPT_DIRECTORY, receipt_file(root, work, digest))
            with path.open("rb") as handle:
                raw = handle.read(MAX_RECEIPT_CHARS * 4 + 1)
            if len(raw) > MAX_RECEIPT_CHARS * 4 or sha256(raw).hexdigest() != digest:
                return None
            line = PREFIX + raw.decode("utf-8")
        if not line.startswith(PREFIX) or len(line) > MAX_RECEIPT_CHARS:
            return None
        receipt = json.loads(line[len(PREFIX):])
        if not isinstance(receipt, dict):
            return None
        version = receipt.get("schema_version")
        required = source.get("structure_review_required") is True
        if version not in ("1.0", "1.1") or (required and version != "1.1"):
            return None
        if (
            receipt.get("mode"), receipt.get("project_id"),
            receipt.get("flow"), receipt.get("review_work"), receipt.get("source_work"),
            receipt.get("manifest"), receipt.get("package_sha256"),
        ) != ("internal", PROJECT, flow, work, source["source_work"], source["manifest"],
              source["package_sha256"]):
            return None
        code, summary = receipt.get("result_code"), receipt.get("summary")
        issues = receipt.get("issues", [])
        if (code not in RESULTS or not short(summary, 240) or not isinstance(issues, list) or len(issues) > 8
                or receipt.get("policy_decision_ref") is not None
                or type(receipt.get("external_call_count")) is not int or receipt["external_call_count"] != 0
                or receipt.get("emitted_events", []) != []
                or (code != "QUALITY_CLEAR" and not issues)):
            return None
        if any(not isinstance(issue, dict) or not all(short(issue.get(key), limit) for key, limit in (
                ("location", 90), ("problem", 180), ("owner", 32))) for issue in issues):
            return None
        if version == "1.1":
            expected_cards, expected_hashes = source.get("card_order"), source.get("card_sha256")
            if (receipt.get("card_order") != expected_cards
                    or receipt.get("card_sha256") != expected_hashes):
                return None
            structure = concrete_structure.validate_structure_review(
                receipt.get("structure_review"), expected_hashes, label="质检 Bot 具象主体结构审查")
            if code == "QUALITY_CLEAR" and not structure["passed"]:
                return None
            if code == "QUALITY_CLEAR" and source.get("visual_engine") == xhs_design_engine.VERSION:
                xhs_design_engine.check_pages(receipt.get("design_review"), len(expected_hashes))
            if structure["failed"] and code != "QUALITY_REWORK":
                return None
        return {"code": code, "label": RESULTS[code], "summary": summary,
                "issues": [{key: item[key] for key in ("location", "problem", "owner")} for item in issues]}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None

def broken_receipt(root, flow, work, source):
    """Recover a bound receipt file saved before an interrupted quality work.

    Harness can stop a work after the quality bot has already saved its
    structured receipt but before the short link was delivered into the
    work summary.  Only files bound to this exact work and source package
    pass parse_receipt(), so an unrelated or stale file cannot be used.
    """
    folder = root / RECEIPT_DIRECTORY
    try:
        paths = list(folder.glob(f"{work}-*.json"))
    except OSError:
        return None
    valid = []
    for path in paths:
        digest = path.name[len(work) + 1:-5]
        if not re.fullmatch(r"[a-f0-9]{64}", digest):
            continue
        link = FILE_PREFIX + json.dumps({"sha256": digest}, separators=(",", ":"))
        receipt = parse_receipt(link, flow, work, source, root=root)
        if receipt:
            try:
                valid.append((path.stat().st_mtime_ns, path.name, receipt))
            except OSError:
                continue
    return max(valid)[2] if valid else None


def receipts(db, matches, root, *, limit=10, now=None, deadlines=None):
    rows = graphic_works(db, matches, root, role="quality")
    if not rows:
        return []
    reset_at = ProjectGate(root).state()["lastResetAt"]
    reset = publish_archive.aware_time(reset_at) if reset_at else None
    if now is not None and deadlines is None:
        deadlines = content_expiry.flow_deadlines(root, reset_at)
    reviewed = []
    seen = set()
    for row in rows:
        tag = REVIEW_TITLE.match(row["title"])
        if not tag:
            continue
        flow, source_work = tag.groups()
        work = row["work_ref"]
        if source_work in seen or not re.fullmatch(r"W\d+", work):
            continue
        if reset and row["created_at"] / 1000 <= reset.timestamp():
            continue
        package = source_package(db, matches, root, row, flow, source_work, reset)
        if not package:
            continue
        seen.add(source_work)
        if now is not None and content_expiry.expired(content_expiry.source_deadline(flow, deadlines, package), now):
            continue
        item = {"flow": flow, "work": work, "sourceWork": source_work, "title": package["title"],
                "at": row["delivered_at"] or row["created_at"], "mode": "内部审阅"}
        source = review_source(root, source_work, package)
        interrupted = row["status"] in {"stopped", "failed"} or row["delivery_status"] == "undeliverable"
        if delivered(row):
            line = (row["result_summary"] or "").strip().partition("\n")[0].strip()
            receipt = parse_receipt(line, flow, work, source, root=root)
            if now is not None and content_expiry.review_expired(
                    flow, deadlines, package, datetime.fromtimestamp(row["delivered_at"] / 1000, timezone.utc)):
                receipt = None
            legacy = LEGACY_REFUSAL.fullmatch(line)
            if receipt:
                item.update(receipt, structured=True, packageIdentity=package["identity"])
            elif legacy and legacy[1] == work:
                item.update(label="送检未受理", summary="原工单回复存在阻断，未出具正式质检报告。",
                            structured=False)
            else:
                item.update(label="质检已回复 · 回执待核对", structured=False)
        else:
            receipt = broken_receipt(root, flow, work, source) if interrupted else None
            if receipt and now is not None and row["delivered_at"] and content_expiry.review_expired(
                    flow, deadlines, package, datetime.fromtimestamp(row["delivered_at"] / 1000, timezone.utc)):
                receipt = None
            if receipt:
                item.update(receipt, structured=True, packageIdentity=package["identity"])
            elif interrupted:
                item.update(label="质检工单中断或回复未送达", structured=False)
            else:
                item.update(label="已送检 · 等待回执", structured=False)
        if now is not None and not item.get("structured") and content_expiry.review_expired(flow, deadlines, package, now):
            continue
        reviewed.append(item)
        if len(reviewed) == limit:
            break
    return reviewed


def main():
    parser = argparse.ArgumentParser(description="核验真实 Harness 送检工单和成品哈希")
    parser.add_argument("--work", required=True, help="质检工单 W 编号")
    parser.add_argument("--expected-sha256", help="自动送检时固定的成品清单 SHA-256")
    parser.add_argument("--save-receipt", action="store_true", help="从标准输入读取完整 JSON，保存本工单质检证据并返回短回执")
    args = parser.parse_args()
    root = planning_handoff.ROOT
    try:
        state = ProjectGate(root).state()
        if state["mode"] != "running":
            raise ValueError("项目未运行")
        home = planning_handoff.HARNESS_HOME
        matches = planning_handoff.harness_roles(home, root, ROLE_NAMES)
        if not {"control", "quality"} <= matches.keys():
            raise ValueError("所需质检和总控角色未匹配")
        reset_at = state["lastResetAt"]
        reset = publish_archive.aware_time(reset_at) if reset_at else None
        if not re.fullmatch(r"W\d+", args.work):
            raise ValueError("工单编号无效")
        with closing(sqlite3.connect((home / "coordination.sqlite").resolve().as_uri() + "?mode=ro",
                                    uri=True, timeout=4)) as db:
            db.row_factory = sqlite3.Row
            row = next(iter(graphic_works(db, matches, root, args.work, role="quality")), None)
            if (not row or row["status"] != "open" or not (tag := REVIEW_TITLE.match(row["title"]))
                    or (reset and row["created_at"] / 1000 <= reset.timestamp())):
                raise ValueError("当前没有有效的质检工单")
            flow, source_work = tag.groups()
            package = source_package(db, matches, root, row, flow, source_work, reset)
            if package:
                deadlines = content_expiry.flow_deadlines(root, reset_at)
                if content_expiry.review_expired(flow, deadlines, package, datetime.now(timezone.utc)):
                    raise ValueError("成品已超过36小时时效，禁止送检")
                if args.expected_sha256:
                    if args.expected_sha256 != package["sha256"]:
                        raise ValueError("自动送检的成品清单版本已变化")
                    if flow not in graphic_handoff.active_flows(root, datetime.now(timezone.utc)):
                        raise ValueError("自动送检流程已不在正式题池")
                source = review_source(root, source_work, package)
                if content_expiry.review_expired(flow, deadlines, package, datetime.now(timezone.utc)):
                    raise ValueError("成品已超过36小时时效，禁止送检")
                if ProjectGate(root).state() != state:
                    raise ValueError("核验期间项目状态发生变化")
                if args.save_receipt:
                    raw = sys.stdin.read(MAX_RECEIPT_CHARS + 1)
                    if len(raw) > MAX_RECEIPT_CHARS:
                        raise ValueError("质检回执超过长度上限")
                    receipt = json.loads(raw)
                    print(save_receipt(root, flow, args.work, source, receipt))
                else:
                    print(json.dumps({"status": "ready", "schema_version": "1.1" if source.get("structure_review_required") else "1.0", "mode": "internal",
                                      "project_id": PROJECT, "flow": flow, "review_work": args.work,
                                      **source}, ensure_ascii=False))
                return 0
        raise ValueError("未找到送检时已经交付的对应成品")
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        print(json.dumps({"status": "blocked", "reason": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
