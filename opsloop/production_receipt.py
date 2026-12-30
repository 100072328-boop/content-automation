"""Read the local review package named by a delivered graphic work order."""
from hashlib import sha256
import codecs
import json
from pathlib import Path
import re
import stat
from . import content_expiry, planning_handoff, publish_archive, xhs_design_engine

IMAGE_SIGNATURES = {".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff"}
MANIFEST_LINK = re.compile(r"\]\(<?([^<>\r\n()]+\.json)>?\)")
STRUCTURED_RECEIPT = re.compile(r"(图文|视频)回执\s+(\{.*\})")
MAX_MANIFEST_BYTES = 512 * 1024
MAX_NOTE_BYTES = 128 * 1024
MAX_CARD_BYTES = 12 * 1024 * 1024


def graphic_works(db, matches, root, ref=None, *, role="article"):
    if role not in matches or "control" not in matches:
        return []
    result_binding = "NULL"
    if role != "quality":
        child_columns = {column[1] for column in db.execute("PRAGMA table_info(works)")}
        call_columns = {column[1] for column in db.execute("PRAGMA table_info(calls)")}
        if {"result_ref", "result_summary"} <= child_columns and "result_ref" in call_columns:
            result_binding = ("CASE WHEN c.result_ref=child.result_ref AND c.result_summary=child.result_summary"
                              " THEN c.result_ref END")
    rows = db.execute(f"""
        SELECT child.work_ref, child.title, child.status AS work_status,
               c.status, c.delivery_status, c.created_at, c.delivered_at, c.result_summary,
               {result_binding} AS verified_result_ref
        FROM calls c
        JOIN works parent ON parent.work_id=c.parent_work_id AND parent.bot_id=c.caller_bot_id
        JOIN works child ON child.work_id=c.child_work_id AND child.bot_id=c.callee_bot_id
                         AND child.parent_work_id=parent.work_id
        WHERE parent.bot_id=? AND child.bot_id=?
          AND parent.workspace_dir=? AND child.workspace_dir=?
          AND c.visible_scope='direct' AND parent.visibility='direct' AND child.visibility='direct'
          AND parent.privacy_scoped=0 AND child.privacy_scoped=0
          AND child.title GLOB '[[]FLOW-*' AND child.title NOT LIKE '%【内部模拟】%'
          AND child.work_ref IS NOT NULL AND (? IS NULL OR child.work_ref=?)
        ORDER BY c.created_at DESC, c.call_id DESC
    """, (matches["control"][0], matches[role][0], str(root), str(root), ref, ref)).fetchall()
    address = next(filename for _, name, filename in db.execute("PRAGMA database_list") if name == "main")
    if not address:
        return rows
    home = Path(address).parent
    return [dict(row, result_summary=delivery_result(home, row["verified_result_ref"], row["result_summary"]))
            if row["verified_result_ref"] else row for row in rows]


def delivery_result(home, result_ref, summary):
    if not result_ref or len(summary or "") != planning_handoff.RESULT_SUMMARY_LIMIT:
        return summary
    full = planning_handoff.full_handoff_result(home, result_ref, summary)
    if full is None:
        return summary
    lines = [line.strip() for line in full.splitlines()
             if line.strip().startswith(("图文回执 ", "视频回执 "))]
    if len(lines) == 1 and STRUCTURED_RECEIPT.fullmatch(lines[0]):
        return lines[0]
    return summary


def local_file(folder, name):
    publish_archive.package_name(name)
    folder = Path(folder)
    path = folder / name
    candidate = folder
    for part in Path(name).parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise ValueError("预览文件不得使用符号链接")
    try:
        resolved = path.resolve(strict=True)
        root = folder.resolve(strict=True)
    except PermissionError:
        raise
    except OSError as error:
        raise ValueError("预览文件超出交付范围") from error
    if (resolved != path or not resolved.is_relative_to(root)
            or not stat.S_ISREG(path.stat().st_mode)):
        raise ValueError("预览文件超出交付范围")
    return path


def entry_file(path):
    """Revalidate an already resolved package entry after it was recorded."""
    path = Path(path)
    try:
        resolved = path.resolve(strict=True)
    except OSError as error:
        raise ValueError("预览文件超出交付范围") from error
    if resolved != path or not path.is_absolute() or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("预览文件超出交付范围")
    return path


def limited_read(path, limit):
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if not 0 < len(data) <= limit:
        raise ValueError("交付文件大小无效")
    return data


def structured_receipt(result):
    first_line, _, remainder = result.partition("\n")
    first_line = first_line.strip()
    if first_line.startswith(("图文回执 ", "视频回执 ")):
        return STRUCTURED_RECEIPT.fullmatch(first_line)
    # The Harness can prepend progress messages to an otherwise intact receipt.
    matches = {line.strip() for line in remainder.splitlines()
               if STRUCTURED_RECEIPT.fullmatch(line.strip())}
    if len(matches) > 1:
        raise ValueError("同一工单出现多个不同结构化回执")
    return STRUCTURED_RECEIPT.fullmatch(matches.pop()) if matches else None


def manifest_links(result):
    match = structured_receipt(result)
    if match:
        return [json.loads(match[2])["manifest"]]
    if result.partition("\n")[0].strip().startswith(("图文回执 ", "视频回执 ")):
        raise ValueError("首行结构化回执无效")
    return dict.fromkeys(MANIFEST_LINK.findall(result))


def package_for(root, row, flow, project, *, media="article"):
    if row["status"] != "done" or row["work_status"] != "done" or row["delivery_status"] != "delivered":
        return None
    try:
        links = manifest_links(row["result_summary"] or "")
    except (ValueError, TypeError, KeyError):
        return None
    for link in links:
        package = read_package(root, row, flow, project, link, media=media)
        if package is not None:
            return package
    return None


def read_package(root, row, flow, project, link, *, media="article"):
    try:
        return _read_verified_package(root, link, project, row["work_ref"], flow, media=media)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
        return None


def verify_receipt(root, *, work_ref, flow, project, result_summary, media="article"):
    """Verify a named receipt without requiring the call to be marked delivered.

    Recovery may need to inspect a child that has stopped running but whose receipt
    has not yet been returned to its parent.  This performs the same file and
    manifest checks as the normal delivery reader and reports a small, durable
    result suitable for the recovery ledger.
    """
    text = str(result_summary or "")
    first_line = text.partition("\n")[0].strip()
    try:
        match = structured_receipt(text)
    except ValueError:
        return {"verified": False, "reason": "receipt_ambiguous"}
    if not match:
        return {"verified": False, "reason": "receipt_missing" if not first_line else "receipt_legacy"}
    expected = "视频" if media == "video" else "图文"
    if match.group(1) != expected:
        return {"verified": False, "reason": "receipt_kind_mismatch"}
    try:
        receipt = json.loads(match.group(2))
        manifest = receipt["manifest"]
        if not isinstance(manifest, str) or not manifest.strip():
            raise ValueError("成品清单路径为空")
        package = _read_verified_package(root, manifest, project, work_ref, flow, media=media)
    except PermissionError as error:
        return {"verified": False, "reason": "artifact_access_unavailable", "unknown": True, "detail": str(error)[:300]}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as error:
        return {"verified": False, "reason": "artifact_invalid", "detail": str(error)[:300]}
    summary = {"verified": True, "kind": "video" if media == "video" else "article",
               "manifest": package["manifest"], "manifest_sha256": package["sha256"],
               "identity": package["identity"]}
    if media == "video":
        summary["assets"] = [{"path": package["video"][0].relative_to(root).as_posix(),
                              "bytes": package["video"][1], "sha256": package["video"][2]}]
    else:
        summary["assets"] = [{"path": entry[0].relative_to(root).as_posix(),
                              "bytes": entry[1], "sha256": entry[2]}
                             for entry in [package["note"], *package["images"]]]
    return summary


def _read_verified_package(root, link, project, work_ref, flow, *, media="article"):
    root = Path(root).resolve()
    path = Path(link)
    if not path.is_absolute():
        path = root / path
    relative = path.relative_to(root / "交付")
    if (len(relative.parts) < 2 or ".." in relative.parts or path.suffix != ".json"
            or path.resolve(strict=True) != path):
        raise ValueError("成品清单超出交付范围")
    raw = limited_read(local_file(path.parent, path.name), MAX_MANIFEST_BYTES)
    data = json.loads(raw)
    candidate, manifest, variant = (data[key] for key in ("candidate_result", "package_manifest", "content_variant"))
    inputs = manifest["inputs"]
    if (candidate["project_id"] != project or variant["project_id"] != project
            or candidate["mode"] != "internal" or manifest["internal_only"] is not True
            or candidate["production_status"] != "local_files_created"
            or candidate["delivery_status"] != "not_submitted"
            or inputs["work_ref"] != f"#{work_ref}" or inputs["flow_ref"] != flow):
        raise ValueError("成品清单与工单信息不一致")
    production_check = data.get("production_check", {})
    if not isinstance(production_check, dict):
        raise ValueError("成品清单生产检查无效")
    structure_marker = production_check.get("concrete_structure_review")
    if structure_marker not in (None, "pass"):
        raise ValueError("成品清单具象主体结构检查未通过")
    structure_required = structure_marker == "pass"
    title = variant["title"].strip()
    priority = "major_launch" if inputs.get("editorial_priority") == "major_launch" else "standard"
    identity = publish_archive.package_identity(path.relative_to(root).as_posix(), sha256(raw).hexdigest())
    records = {entry["path"]: entry for entry in manifest["files"]}
    if publish_archive.actual_package_files(path.parent, path.name) != set(records):
        raise ValueError("成品目录包含清单外文件或缺失文件")
    source_deadline = content_expiry.published_deadline(data.get("citation_map", {}).get("note", []))
    if media == "video":
        if variant["format"] != "video" or not 0 < len(title) <= 120:
            raise ValueError("视频成品信息不完整")
        video = asset(path.parent, variant["video_file"], records, publish_archive.VIDEO_EXTENSIONS, 2**34)
        verify_asset(video)
        return {"title": title, "video": video, "identity": identity,
                "manifest": path.relative_to(root).as_posix(), "sha256": sha256(raw).hexdigest(),
                "editorial_priority": priority, "sourceDeadline": source_deadline}
    cards = variant["card_order"]
    engine = xhs_design_engine.package_uses_engine(variant)
    if (not 0 < len(title) <= 120 or not isinstance(cards, list) or not cards
            or (not engine and len(cards) > 6)):
        raise ValueError("图文成品标题或图卡数量无效")
    if len(set(cards)) != len(cards):
        raise ValueError("图卡顺序包含重复文件")
    note = asset(path.parent, variant["note_file"], records, {".md"}, MAX_NOTE_BYTES)
    images = [asset(path.parent, filename, records, IMAGE_SIGNATURES, MAX_CARD_BYTES) for filename in cards]
    verify_asset(note, text=True)
    for image_entry in images:
        verify_asset(image_entry, image=True)
    labels = variant.get("card_titles")
    if (not isinstance(labels, list) or len(labels) != len(cards)
            or any(not isinstance(label, str) or not 0 < len(label.strip()) <= 64 for label in labels)):
        labels = [path.stem.split("_", 1)[-1] for path, _, _ in images]
    return {"title": title, "note": note, "images": images, "labels": labels, "identity": identity,
            "manifest": path.relative_to(root).as_posix(), "sha256": sha256(raw).hexdigest(),
            "editorial_priority": priority, "sourceDeadline": source_deadline,
            "card_order": list(cards), "card_sha256": [entry[2] for entry in images],
            "structure_review_required": structure_required}


def asset(folder, name, records, extensions, limit):
    path = local_file(folder, name)
    record = records[name]
    size, digest = record["bytes"], record["sha256"]
    if (path.suffix.lower() not in extensions or type(size) is not int or not 0 < size <= limit
            or path.stat().st_size != size or not re.fullmatch(r"[a-f0-9]{64}", digest)):
        raise ValueError("交付文件与成品清单不符")
    return path, size, digest


def asset_bytes(entry, *, image=False):
    path, size, digest = entry
    data = limited_read(entry_file(path), size)
    if len(data) != size or sha256(data).hexdigest() != digest:
        raise ValueError("交付文件校验未通过")
    if image:
        if not data.startswith(IMAGE_SIGNATURES[path.suffix.lower()]):
            raise ValueError("图卡文件格式无效")
    else:
        data.decode("utf-8")
    return data


def verify_asset(entry, *, image=False, text=False, chunk_size=1024 * 1024):
    """Read an asset in bounded chunks and verify its real contents.

    ``asset`` only checks the manifest record and file metadata.  Completion
    decisions need the stronger guarantee provided here: the bytes must still
    match the recorded size and SHA-256, images must have a valid signature,
    and text must decode as UTF-8.
    """
    path, size, digest = entry
    if type(size) is not int or size <= 0 or type(chunk_size) is not int or chunk_size <= 0:
        raise ValueError("交付文件大小无效")
    path = entry_file(path)
    if path.stat().st_size != size:
        raise ValueError("交付文件大小与成品清单不符")
    hasher = sha256()
    decoder = codecs.getincrementaldecoder("utf-8")("strict") if text else None
    signature = IMAGE_SIGNATURES.get(path.suffix.lower()) if image else None
    if image and signature is None:
        raise ValueError("图片文件扩展名无效")
    total = 0
    leading = b""
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(min(chunk_size, size - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > size:
                raise ValueError("交付文件大小与成品清单不符")
            if len(leading) < len(signature or b"\x00" * 8):
                leading = (leading + chunk)[:max(8, len(signature or b""))]
            hasher.update(chunk)
            if decoder is not None:
                decoder.decode(chunk)
    if total != size:
        raise ValueError("交付文件大小与成品清单不符")
    if hasher.hexdigest() != digest:
        raise ValueError("交付文件内容与成品清单不符")
    if image and not leading.startswith(signature):
        raise ValueError("图片文件格式无效")
    if decoder is not None:
        decoder.decode(b"", final=True)
    return {"path": str(path), "bytes": size, "sha256": digest,
            "kind": "image" if image else ("text" if text else "binary")}
