"""Read the local review package named by a delivered graphic work order."""
from hashlib import sha256
import json
from pathlib import Path
import re
import stat
from . import content_expiry, publish_archive

IMAGE_SIGNATURES = {".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff"}
MANIFEST_LINK = re.compile(r"\]\(<?([^<>\r\n()]+\.json)>?\)")
MAX_MANIFEST_BYTES = 512 * 1024
MAX_NOTE_BYTES = 128 * 1024
MAX_CARD_BYTES = 12 * 1024 * 1024


def graphic_works(db, matches, root, ref=None, *, role="article"):
    if role not in matches or "control" not in matches:
        return []
    return db.execute("""
        SELECT child.work_ref, child.title, child.status AS work_status,
               c.status, c.delivery_status, c.created_at, c.delivered_at, c.result_summary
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


def local_file(folder, name):
    if not isinstance(name, str) or name in {"", ".", ".."} or Path(name).name != name:
        raise ValueError("预览文件名无效")
    path = folder / name
    if path.resolve(strict=True) != path or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("预览文件超出交付范围")
    return path


def limited_read(path, limit):
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if not 0 < len(data) <= limit:
        raise ValueError("交付文件大小无效")
    return data


def manifest_links(result):
    first_line = result.partition("\n")[0].strip()
    if first_line.startswith(("图文回执 ", "视频回执 ")):
        return [json.loads(first_line.split(" ", 1)[1])["manifest"]]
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
        path = Path(link)
        if not path.is_absolute():
            path = root / path
        relative = path.relative_to(root / "交付")
        if (len(relative.parts) < 2 or ".." in relative.parts or path.suffix != ".json"
                or path.resolve(strict=True) != path):
            return None
        raw = limited_read(local_file(path.parent, path.name), MAX_MANIFEST_BYTES)
        data = json.loads(raw)
        candidate, manifest, variant = (data[key] for key in ("candidate_result", "package_manifest", "content_variant"))
        inputs = manifest["inputs"]
        if (candidate["project_id"] != project or variant["project_id"] != project
                or candidate["mode"] != "internal" or manifest["internal_only"] is not True
                or candidate["production_status"] != "local_files_created"
                or candidate["delivery_status"] != "not_submitted"
                or inputs["work_ref"] != f'#{row["work_ref"]}' or inputs["flow_ref"] != flow):
            return None
        title = variant["title"].strip()
        priority = "major_launch" if inputs.get("editorial_priority") == "major_launch" else "standard"
        identity = publish_archive.package_identity(path.relative_to(root).as_posix(), sha256(raw).hexdigest())
        records = {entry["path"]: entry for entry in manifest["files"]}
        source_deadline = content_expiry.published_deadline(data.get("citation_map", {}).get("note", []))
        if media == "video":
            if variant["format"] != "video" or not 0 < len(title) <= 120:
                return None
            video = asset(path.parent, variant["video_file"], records, publish_archive.VIDEO_EXTENSIONS, 2**34)
            return {"title": title, "video": video, "identity": identity,
                    "manifest": path.relative_to(root).as_posix(), "sha256": sha256(raw).hexdigest(),
                    "editorial_priority": priority, "sourceDeadline": source_deadline}
        cards = variant["card_order"]
        if not 0 < len(title) <= 120 or not isinstance(cards, list) or not 1 <= len(cards) <= 18:
            return None
        if len(set(cards)) != len(cards):
            return None
        note = asset(path.parent, variant["note_file"], records, {".md"}, MAX_NOTE_BYTES)
        images = [asset(path.parent, filename, records, IMAGE_SIGNATURES, MAX_CARD_BYTES) for filename in cards]
        labels = variant.get("card_titles")
        if (not isinstance(labels, list) or len(labels) != len(cards)
                or any(not isinstance(label, str) or not 0 < len(label.strip()) <= 64 for label in labels)):
            labels = [path.stem.split("_", 1)[-1] for path, _, _ in images]
        return {"title": title, "note": note, "images": images, "labels": labels, "identity": identity,
                "manifest": path.relative_to(root).as_posix(), "sha256": sha256(raw).hexdigest(),
                "editorial_priority": priority, "sourceDeadline": source_deadline}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
        return None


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
    data = limited_read(local_file(path.parent, path.name), size)
    if len(data) != size or sha256(data).hexdigest() != digest:
        raise ValueError("交付文件校验未通过")
    if image:
        if not data.startswith(IMAGE_SIGNATURES[path.suffix.lower()]):
            raise ValueError("图卡文件格式无效")
    else:
        data.decode("utf-8")
    return data
