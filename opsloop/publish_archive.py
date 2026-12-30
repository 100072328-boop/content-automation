"""Archive the exact delivery package named by a verified D01 receipt."""

import argparse
import errno
from datetime import datetime, timezone
from hashlib import sha256
import json
from os import fsync
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from .project_control import PROJECT, ROOT, ProjectGate


ARCHIVE = Path("归档/已发布成品")
RECEIPTS = Path("data/publish-receipts")
VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".m4v"}
DIGEST = re.compile(r"[a-f0-9]{64}")
LIMIT = 512 * 1024
RECEIPT_FIELDS = (
    "schema_version", "environment", "project_id", "publication_status", "account_id", "platform",
    "publish_job_id", "receipt_ref", "content_ref", "platform_content_id", "public_evidence_ref",
    "verified_at", "published_at", "public_url", "package_manifest", "package_sha256",
)


def confined(root, path):
    if not path.is_relative_to(root) or path.resolve(strict=True) != path or not path.is_file():
        raise ValueError("文件超出允许目录或不是常规文件")
    return path


def read_json(path):
    with path.open("rb") as source:
        raw = source.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("归档元数据过大")
    return json.loads(raw), sha256(raw).hexdigest()


def package_identity(manifest, digest):
    if not isinstance(manifest, str) or not DIGEST.fullmatch(digest):
        raise ValueError("成品清单或指纹无效")
    path = Path(manifest)
    if (path.is_absolute() or len(path.parts) < 3 or path.parts[0] != "交付"
            or ".." in path.parts or path.suffix != ".json" or path.as_posix() != manifest):
        raise ValueError("成品清单须在项目交付目录")
    return sha256(f"{manifest}\n{digest}".encode()).hexdigest()


def aware_time(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError("回执时间必须含时区")
    return parsed


def validate_receipt(receipt):
    if (receipt["schema_version"] != "1.0" or receipt["environment"] != "production"
            or receipt["project_id"] != PROJECT or receipt["publication_status"] != "VERIFIED_PUBLIC"):
        raise ValueError("仅接受本项目已验证公开的正式发布回执")
    for key in ("account_id", "platform", "publish_job_id", "receipt_ref", "content_ref",
                "platform_content_id", "public_evidence_ref"):
        value = receipt[key]
        if not isinstance(value, str) or not 0 < len(value.strip()) <= 240:
            raise ValueError(f"回执缺少有效的 {key}")
    verified = aware_time(receipt["verified_at"])
    if receipt.get("published_at") is not None and aware_time(receipt["published_at"]) > verified:
        raise ValueError("实际公开时间晚于核验时间")
    url = receipt.get("public_url")
    if url is not None:
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.username is not None:
            raise ValueError("公开链接无效")
    return package_identity(receipt["package_manifest"], receipt["package_sha256"])


def package_name(name):
    """Return a safe package-relative name; 底图/ and 素材/ may use one level."""
    if (not isinstance(name, str) or not name or name in {".", ".."}
            or "\\" in name or "\x00" in name or name.startswith("/")
            or Path(name).is_absolute()):
        raise ValueError("成品文件清单无效")
    parts = name.split("/")
    if len(parts) == 2 and parts[0] in {"底图", "素材"}:
        if not parts[1] or parts[1] in {".", ".."}:
            raise ValueError("成品文件清单无效")
    elif len(parts) != 1 or parts[0] in {"", ".", ".."}:
        raise ValueError("成品文件清单无效")
    return name


def manifest_files(data):
    variant = data["content_variant"]
    if variant["project_id"] != PROJECT:
        raise ValueError("成品清单项目不符")
    title = variant["title"]
    if not isinstance(title, str) or not 0 < len(title.strip()) <= 120:
        raise ValueError("成品清单标题无效")
    output, folded = {}, {}
    for item in data["package_manifest"]["files"]:
        name, size, digest = item["path"], item["bytes"], item["sha256"]
        package_name(name)
        key = name.casefold()
        if (name in output or key in folded or type(size) is not int or size <= 0
                or not DIGEST.fullmatch(digest)):
            raise ValueError("成品文件清单无效")
        folded[key] = name
        output[name] = (size, digest)
    if variant["format"] == "video":
        video = variant["video_file"]
        if video not in output or Path(video).suffix.lower() not in VIDEO_EXTENSIONS:
            raise ValueError("缺少视频文件")
    elif variant["format"] in {"article", "image_note"}:
        if (variant["note_file"] not in output or not variant["card_order"]
                or not set(variant["card_order"]) <= output.keys()):
            raise ValueError("缺少图文正文或图卡")
    else:
        raise ValueError("成品形态无效")
    return variant, output


def actual_package_files(folder, manifest_name="成品清单.json"):
    """List regular package files and reject links, extra files or case collisions."""
    folder = Path(folder)
    result, folded = [], {}
    if folder.resolve(strict=True) != folder or not folder.is_dir():
        raise ValueError("成品目录无效")
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder).as_posix()
        if path.is_symlink():
            raise ValueError("成品目录不得包含符号链接")
        if path.is_dir():
            if rel not in {"底图", "素材"} or not any(path.iterdir()):
                raise ValueError("成品目录包含清单外或空目录")
            continue
        if not path.is_file():
            raise ValueError("成品目录包含无效文件")
        if rel == manifest_name:
            continue
        package_name(rel)
        key = rel.casefold()
        if key in folded:
            raise ValueError("成品文件存在大小写冲突")
        folded[key] = rel
        result.append(rel)
    return set(result)


def copy_verified(source, target, expected):
    digest = sha256()
    size = 0
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as incoming, target.open("xb") as outgoing:
        for block in iter(lambda: incoming.read(1024 * 1024), b""):
            size += len(block)
            if size > expected[0]:
                raise ValueError(f"文件大小不符：{source.name}")
            digest.update(block)
            outgoing.write(block)
        if (size, digest.hexdigest()) != expected:
            raise ValueError(f"文件校验未通过：{source.name}")
        outgoing.flush()
        fsync(outgoing.fileno())


def read_archive(root, identity, *, include_inputs=False):
    if not DIGEST.fullmatch(identity):
        raise ValueError("归档编号无效")
    base = root / ARCHIVE / identity
    entry, _ = read_json(confined(root / ARCHIVE, base / "归档记录.json"))
    manifest, digest = read_json(confined(base, base / "成品" / entry["manifestFile"]))
    if (entry["id"] != identity or entry["packageSha256"] != digest
            or package_identity(entry["packageManifest"], digest) != identity
            or validate_receipt(entry["receipt"]) != identity):
        raise ValueError("归档记录与成品清单不符")
    variant, files = manifest_files(manifest)
    actual = actual_package_files(base / "成品", Path(entry["manifestFile"]).name)
    if actual != set(files):
        raise ValueError("归档成品文件集与清单不符")
    folded = {}
    for name, (size, _) in files.items():
        key = name.casefold()
        if key in folded:
            raise ValueError("归档成品文件存在大小写冲突")
        folded[key] = name
        if confined(base, base / "成品" / name).stat().st_size != size:
            raise ValueError("归档文件大小不符")
    if include_inputs:
        inputs = manifest["package_manifest"].get("inputs") or {}
        variant = {**variant, "archive_flow": inputs.get("flow_ref"), "archive_work": inputs.get("work_ref"),
                   "archive_angle": inputs.get("angle_ref"), "archive_plan": inputs.get("planning_work")}
    return entry, variant, files


def archive_receipt(root, receipt_path):
    """D01 calls this after committing a receipt in its controlled production outbox."""
    root = root.resolve()
    reference = Path(receipt_path)
    path = confined(root / RECEIPTS, root / reference)
    if path.parent != root / RECEIPTS or path.suffix != ".json":
        raise ValueError("仅接收 D01 正式回执目录中的 JSON")
    receipt, _ = read_json(path)
    receipt = {key: receipt[key] for key in RECEIPT_FIELDS if key in receipt}
    identity = validate_receipt(receipt)
    target = root / ARCHIVE / identity
    if target.is_dir():
        read_archive(root, identity)
        return {"status": "already_archived", "archive_id": identity}
    gate = ProjectGate(root)
    with gate.work() as running:
        if not running:
            raise ValueError("项目已暂停，归档等待恢复")
        source = confined(root / "交付", root / receipt["package_manifest"])
        manifest, digest = read_json(source)
        if digest != receipt["package_sha256"]:
            raise ValueError("回执指向的冻结清单已变化")
        _, files = manifest_files(manifest)
        if source.name in files:
            raise ValueError("成品清单与资产重名")
        if actual_package_files(source.parent, source.name) != set(files):
            raise ValueError("交付目录包含清单外文件或缺失文件")
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.parent.resolve() != target.parent:
            raise ValueError("归档目录不能使用链接")
        with TemporaryDirectory(prefix=".待归档-", dir=target.parent) as staged:
            folder = Path(staged)
            assets = folder / "成品"
            assets.mkdir()
            copy_verified(source, assets / source.name, (source.stat().st_size, digest))
            for name, expected in files.items():
                copy_verified(confined(source.parent, source.parent / name), assets / name, expected)
            if actual_package_files(assets, source.name) != set(files):
                raise ValueError("归档暂存文件集与清单不符")
            entry = {
                "id": identity, "packageManifest": receipt["package_manifest"], "packageSha256": digest,
                "manifestFile": source.name, "receipt": receipt, "receiptFile": str(reference),
                "archivedAt": datetime.now(timezone.utc).isoformat(),
            }
            with (folder / "归档记录.json").open("x", encoding="utf-8") as output:
                json.dump(entry, output, ensure_ascii=False, indent=2)
                output.flush()
                fsync(output.fileno())
            with gate.update_lock():
                if gate.state()["mode"] != "running":
                    raise ValueError("项目已暂停，归档等待恢复")
                try:
                    folder.rename(target)
                except OSError as error:
                    if error.errno not in {errno.EEXIST, errno.ENOTEMPTY}:
                        raise
                    read_archive(root, identity)
                    return {"status": "already_archived", "archive_id": identity}
    return {"status": "archived", "archive_id": identity}


def archive_entries(root, *, include_inputs=False):
    base = root / ARCHIVE
    if not base.is_dir() or base.resolve() != base:
        return []
    entries = []
    for path in base.iterdir():
        if not DIGEST.fullmatch(path.name):
            continue
        try:
            entries.append(read_archive(root, path.name, include_inputs=include_inputs))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    return sorted(entries, key=lambda item: aware_time(item[0]["receipt"]["verified_at"]), reverse=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt", type=Path, required=True, help="D01 已落库的正式回执路径")
    args = parser.parse_args()
    try:
        print(json.dumps(archive_receipt(ROOT, args.receipt), ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        parser.exit(2, f"发布归档未完成：{error}\n")


if __name__ == "__main__":
    main()
