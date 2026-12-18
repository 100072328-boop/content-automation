"""WeChat Official Account draft and mass-send adapter.

External writes are bound to one frozen issue. Material uploads and draft
creation have no platform idempotency key, so an ambiguous response is durable
and never retried. A mass-send intent is persisted before the request. Once it
has started, only the original platform task can be queried.
"""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .project_control import write_json

BASE = "https://api.weixin.qq.com"
CONNECTOR = "official_draft_mass"
ENDPOINTS = {
    "token": "/cgi-bin/token",
    "material_image": "/cgi-bin/material/add_material",
    "draft_add": "/cgi-bin/draft/add",
    "mass_send": "/cgi-bin/message/mass/sendall",
    "mass_status": "/cgi-bin/message/mass/get",
}
REQUIRED_OPERATIONS = ("material_image", "draft_add", "mass_send", "mass_status")
TITLE_LIMIT = 32
AUTHOR_LIMIT = 16
DIGEST_LIMIT = 120
CONTENT_CHAR_LIMIT = 20_000
CONTENT_BYTE_LIMIT = 1_048_576
IMAGE_BYTE_LIMIT = 10 * 1024 * 1024
CONFIRMATION_CODES = {89504, 89505}


class ApiError(RuntimeError):
    def __init__(self, operation, code):
        self.operation = str(operation)
        self.code = code
        super().__init__(f"微信 {self.operation} 返回错误码 {self.code}")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _resolved(path_value):
    return Path(path_value).expanduser().resolve()


def image_metadata(path):
    """Validate a permanent-cover upload and return its safe MIME metadata."""
    path = Path(path)
    data = path.read_bytes()
    if not data:
        raise ValueError("封面图片为空")
    if len(data) > IMAGE_BYTE_LIMIT:
        raise ValueError("封面图片超过 10MB")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        suffix, content_type = ".png", "image/png"
    elif data.startswith(b"\xff\xd8\xff"):
        suffix, content_type = ".jpg", "image/jpeg"
    elif data.startswith((b"GIF87a", b"GIF89a")):
        suffix, content_type = ".gif", "image/gif"
    elif data.startswith(b"BM"):
        suffix, content_type = ".bmp", "image/bmp"
    else:
        raise ValueError("封面仅支持 BMP、PNG、JPEG、JPG、GIF")
    return {"filename": path.stem + suffix, "content_type": content_type,
            "byte_count": len(data), "sha256": sha256(data).hexdigest()}


def validate_send_filter(send_filter):
    """Require an explicit recipient scope for every real mass send."""
    if not isinstance(send_filter, dict) or type(send_filter.get("is_to_all")) is not bool:
        raise ValueError("公众号群发范围须明确配置 is_to_all")
    if send_filter["is_to_all"] is True:
        if set(send_filter) != {"is_to_all"}:
            raise ValueError("全体关注者群发范围包含多余字段")
        return {"is_to_all": True}
    tag_id = send_filter.get("tag_id")
    if set(send_filter) != {"is_to_all", "tag_id"} or type(tag_id) is not int or tag_id <= 0:
        raise ValueError("定向群发须配置正整数 tag_id")
    return {"is_to_all": False, "tag_id": tag_id}


def platform_article(article, folder, author, thumb_media_id, *, digest=None):
    """Build and validate the platform shape for one draft article."""
    title = article.get("title")
    summary = article.get("summary")
    author = author.strip() if isinstance(author, str) else ""
    content = (folder / "正文.html").read_text(encoding="utf-8")
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > TITLE_LIMIT:
        raise ValueError("公众号标题须为 1–32 字")
    if not author or len(author) > AUTHOR_LIMIT:
        raise ValueError("公众号作者须为 1–16 字")
    if not isinstance(summary, str) or not summary.strip() or len(summary.strip()) > DIGEST_LIMIT:
        raise ValueError("公众号摘要须为 1–120 字")
    if not isinstance(thumb_media_id, str) or not thumb_media_id:
        raise ValueError("公众号封面永久 media_id 缺失")
    if len(content) >= CONTENT_CHAR_LIMIT or len(content.encode("utf-8")) >= CONTENT_BYTE_LIMIT:
        raise ValueError("公众号正文须少于 2 万字符且小于 1MB")
    if "<script" in content.lower():
        raise ValueError("公众号正文不得提交脚本标签")
    payload = {"title": title.strip(), "author": author, "content": content,
               "thumb_media_id": thumb_media_id, "need_open_comment": 0,
               "only_fans_can_comment": 0}
    if digest is not None:
        digest = digest.strip() if isinstance(digest, str) else digest
        if not isinstance(digest, str) or len(digest) > DIGEST_LIMIT:
            raise ValueError("公众号摘要不得超过 120 字")
        payload["digest"] = digest
    return payload


class Api:
    def __init__(self, credentials, transport=None):
        self.credentials = credentials
        self.transport = transport or self.request
        self.access_token = None
        self.token_expires = 0

    @staticmethod
    def request(path, parameters, body=None, content_type="application/json"):
        url = BASE + path + "?" + urlencode(parameters)
        request = Request(url, data=body, headers={"Content-Type": content_type})
        try:
            with urlopen(request, timeout=25) as response:
                result = json.loads(response.read(1_000_000))
        except HTTPError as error:
            try:
                result = json.loads(error.read(1_000_000))
            except Exception:
                raise RuntimeError("微信接口传输结果不明 (HTTPError)") from None
        except Exception as error:
            # Never include a credential-bearing request URL in logs or receipts.
            raise RuntimeError(f"微信接口传输结果不明 ({type(error).__name__})") from None
        if not isinstance(result, dict):
            raise RuntimeError("微信接口返回格式不明")
        return result

    def token(self):
        if self.access_token and time.monotonic() < self.token_expires:
            return self.access_token
        result = self.transport(ENDPOINTS["token"], {"grant_type": "client_credential",
            "appid": self.credentials["appid"], "secret": self.credentials["appsecret"]})
        if not isinstance(result, dict) or not result.get("access_token"):
            code = result.get("errcode", "missing_token") if isinstance(result, dict) else "invalid_response"
            raise ApiError("token", code)
        self.access_token = result["access_token"]
        self.token_expires = time.monotonic() + max(
            1, int(result.get("expires_in", 7200)) - 120)
        return self.access_token

    def call(self, name, payload, *, body=None, content_type="application/json", query=None):
        parameters = {"access_token": self.token(), **(query or {})}
        if body is None:
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        result = self.transport(ENDPOINTS[name], parameters, body, content_type)
        if not isinstance(result, dict):
            raise RuntimeError(f"微信 {name} 返回格式不明")
        raw_code = result.get("errcode", 0)
        if type(raw_code) is not int:
            raise ApiError(name, "invalid_error_code")
        if raw_code != 0:
            raise ApiError(name, raw_code)
        return result

    def material_image(self, file):
        meta = image_metadata(file)
        boundary = "wechat-" + secrets.token_hex(12)
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="media"; '
                f'filename="{meta["filename"]}"\r\nContent-Type: {meta["content_type"]}\r\n\r\n').encode() + \
               Path(file).read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        result = self.call("material_image", None, body=body, query={"type": "image"},
                           content_type=f"multipart/form-data; boundary={boundary}")
        media_id = result.get("media_id")
        if not media_id:
            raise RuntimeError("永久封面上传回执缺少 media_id")
        return {"media_id": str(media_id), "sha256": meta["sha256"],
                "byte_count": meta["byte_count"], "content_type": meta["content_type"]}

    def draft(self, articles):
        if not isinstance(articles, list) or not 1 <= len(articles) <= 8:
            raise ValueError("公众号草稿文章数无效")
        for article in articles:
            title = article.get("title")
            author = article.get("author", "")
            if not isinstance(title, str) or not title.strip() or len(title.strip()) > TITLE_LIMIT:
                raise ValueError("公众号标题须为 1–32 字")
            if not isinstance(author, str) or len(author.strip()) > AUTHOR_LIMIT:
                raise ValueError("公众号作者不得超过 16 字")
            content = article.get("content")
            if not isinstance(content, str) or not content or len(content) >= CONTENT_CHAR_LIMIT \
                    or len(content.encode("utf-8")) >= CONTENT_BYTE_LIMIT:
                raise ValueError("公众号正文须少于 2 万字符且小于 1MB")
            digest = article.get("digest")
            if digest is not None and (not isinstance(digest, str) or len(digest.strip()) > DIGEST_LIMIT):
                raise ValueError("公众号摘要不得超过 120 字")
        result = self.call("draft_add", {"articles": articles})
        if not result.get("media_id"):
            raise RuntimeError("创建草稿回执缺少 media_id")
        return str(result["media_id"])

    def send(self, media_id, client_id, send_filter):
        if not isinstance(client_id, str) or not 1 <= len(client_id.encode("utf-8")) <= 32:
            raise ValueError("clientmsgid 须为 1–32 字节")
        dispatch_filter = validate_send_filter(send_filter)
        result = self.call("mass_send", {
            "filter": dispatch_filter,
            "mpnews": {"media_id": media_id},
            "msgtype": "mpnews",
            "send_ignore_reprint": 0,
            "clientmsgid": client_id,
        })
        if not result.get("msg_id"):
            raise RuntimeError("群发受理回执缺少 msg_id")
        return {"msg_id": str(result["msg_id"]),
                "msg_data_id": str(result.get("msg_data_id") or "")}

    def status(self, msg_id):
        return self.call("mass_status", {"msg_id": msg_id})


def load_credentials(path, account):
    path = _resolved(path)
    if not path.is_file() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077:
        raise ValueError("公众号凭据文件缺失或权限不安全")
    credentials = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(credentials.get("appid"), str) or not credentials["appid"]
            or not isinstance(credentials.get("appsecret"), str) or not credentials["appsecret"]):
        raise ValueError("公众号官方 API 凭据不完整")
    if (not account.get("account_id") or not account.get("appid")
            or credentials.get("account_id") != account.get("account_id")
            or credentials.get("appid") != account.get("appid")):
        raise ValueError("公众号凭据与授权账号不一致")
    return credentials


def configured_account(config):
    account = config.get("account", {})
    required = ("account_id", "appid", "credentials_file", "capability_evidence", "author",
                "connector", "dispatch_filter")
    if (not all(account.get(key) for key in required)
            or account.get("publish_authorized") is not True
            or account.get("multi_article_push_verified") is not True
            or account.get("connector") != CONNECTOR):
        return False
    try:
        validate_send_filter(account["dispatch_filter"])
        evidence = json.loads(_resolved(account["capability_evidence"]).read_text(encoding="utf-8"))
        test_filter = validate_send_filter(evidence["test_dispatch_filter"])
        return (evidence["account_id"] == account["account_id"]
                and evidence["appid"] == account["appid"]
                and evidence["connector"] == CONNECTOR
                and isinstance(evidence["verified_at"], str) and evidence["verified_at"]
                and set(REQUIRED_OPERATIONS) <= set(evidence["verified_operations"])
                and evidence["multi_article_order_verified"] is True
                and evidence["push_verified"] is True
                and isinstance(evidence.get("test_receipt_id"), str)
                and bool(evidence["test_receipt_id"])
                and test_filter["is_to_all"] is False)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _article_manifest(issue_dir, manifest):
    key = manifest.get("path")
    if not isinstance(key, str) or not key or Path(key).name != key:
        raise ValueError("刊期文章路径无效")
    folder = issue_dir / key
    if folder.resolve().parent != issue_dir.resolve():
        raise ValueError("刊期文章目录越界")
    return folder


def _resume_or_create_ledger(issue_dir, state, issue, account):
    path = issue_dir / "推送回执.json"
    if path.exists():
        ledger = json.loads(path.read_text(encoding="utf-8"))
        if ledger.get("issue_id") != issue["issue_id"] or ledger.get("account_id") != account["account_id"]:
            raise ValueError("推送回执与当期账号不一致")
        if ledger.get("package_hash") != state["package_hash"]:
            raise ValueError("刊期版本改变，停止提交")
        if ledger.get("connector", CONNECTOR) != CONNECTOR and ledger.get("request_started"):
            raise ValueError("旧连接器存在已开始的群发请求，禁止切换后重发")
        ledger.setdefault("connector", CONNECTOR)
        ledger.setdefault("operations", [])
        return path, ledger
    ledger = {
        "schema_version": 2,
        "issue_id": issue["issue_id"],
        "account_id": account["account_id"],
        "connector": CONNECTOR,
        "package_hash": state["package_hash"],
        "created_at": _now(),
        "status": "PREPARING",
        "request_started": False,
        "covers": {},
        "operations": [],
    }
    write_json(path, ledger)
    return path, ledger


def submit(issue_dir, state, issue, api, account, gate):
    """Persist each external intent before advancing the external state."""
    issue_dir = Path(issue_dir)
    ledger_path, ledger = _resume_or_create_ledger(issue_dir, state, issue, account)

    def save():
        ledger["updated_at"] = _now()
        write_json(ledger_path, ledger)

    def require_current():
        current = gate.state()
        if current["mode"] != "running" or current["lastResetAt"] != state["reset"]:
            raise ValueError("项目暂停或重置，停止外部写入")
        if ledger["package_hash"] != state["package_hash"]:
            raise ValueError("刊期版本改变，停止提交")
        if ledger.get("ambiguous_operation"):
            raise RuntimeError("存在结果不明的外部操作，禁止自动继续")

    # A send intent, once durable, is final. Only the original task may be queried.
    if ledger.get("request_started"):
        return ledger
    if ledger.get("ambiguous_operation"):
        ledger["status"] = "UNKNOWN"
        save()
        return ledger

    platform_articles = []
    for manifest in issue["articles"]:
        require_current()
        folder = _article_manifest(issue_dir, manifest)
        key = manifest["path"]
        cover = folder / "封面.png"
        existing = ledger["covers"].get(key)
        if not existing or existing.get("status") == "REJECTED":
            meta = image_metadata(cover)
            attempt = {"status": "SUBMITTING", "started_at": _now(), "sha256": meta["sha256"]}
            ledger["covers"][key] = attempt
            ledger["operations"].append({"operation": "material_image", "article": key,
                                         "started_at": attempt["started_at"]})
            save()
            try:
                uploaded = api.material_image(cover)
            except ApiError as error:
                ledger["covers"][key] = {**attempt, "status": "REJECTED", "native_error": error.code,
                                         "finished_at": _now()}
                ledger["status"] = "BLOCKED"
                ledger["reason"] = "永久封面被平台拒绝"
                save()
                return ledger
            except Exception:
                ledger["covers"][key] = {**attempt, "status": "UNKNOWN"}
                ledger["ambiguous_operation"] = "material_image"
                ledger["status"] = "UNKNOWN"
                ledger["reason"] = "永久封面上传结果不明"
                save()
                return ledger
            if uploaded.get("sha256") != meta["sha256"]:
                ledger["covers"][key] = {**attempt, "status": "UNKNOWN"}
                ledger["ambiguous_operation"] = "material_image"
                ledger["status"] = "UNKNOWN"
                ledger["reason"] = "封面回执与提交文件不一致"
                save()
                return ledger
            ledger["covers"][key] = {"status": "READY", "media_id": uploaded["media_id"],
                                     "sha256": uploaded["sha256"], "uploaded_at": _now()}
            save()
        elif existing.get("status") == "UNKNOWN":
            ledger["ambiguous_operation"] = "material_image"
            ledger["status"] = "UNKNOWN"
            save()
            return ledger
        elif existing.get("status") != "READY" or not existing.get("media_id"):
            raise ValueError("封面上传状态无效")
        article = manifest["article"]
        platform_articles.append(platform_article(article, folder, account["author"],
                                                   ledger["covers"][key]["media_id"]))

    require_current()
    draft = ledger.get("draft") or {}
    if not ledger.get("draft_media_id"):
        if draft.get("status") in ("SUBMITTING", "UNKNOWN"):
            ledger["status"] = "UNKNOWN"
            ledger["ambiguous_operation"] = "draft_add"
            save()
            return ledger
        attempt = {"status": "SUBMITTING", "started_at": _now(), "article_count": len(platform_articles)}
        ledger["draft"] = attempt
        ledger["operations"].append({"operation": "draft_add", "started_at": attempt["started_at"],
                                     "article_count": len(platform_articles)})
        ledger["status"] = "SUBMITTING_DRAFT"
        save()
        try:
            parked_media_id = api.draft(platform_articles)
        except ApiError as error:
            ledger["draft"] = {**attempt, "status": "REJECTED", "native_error": error.code,
                               "finished_at": _now()}
            ledger["status"] = "BLOCKED"
            ledger["reason"] = "创建公众号草稿被平台拒绝"
            save()
            return ledger
        except Exception:
            ledger["draft"] = {**attempt, "status": "UNKNOWN"}
            ledger["ambiguous_operation"] = "draft_add"
            ledger["status"] = "UNKNOWN"
            ledger["reason"] = "创建公众号草稿结果不明"
            save()
            return ledger
        ledger["draft_media_id"] = parked_media_id
        ledger["draft"] = {**attempt, "status": "SAVED", "media_id": parked_media_id,
                           "finished_at": _now()}
        ledger["status"] = "DRAFT_SAVED"
        ledger["reason"] = None
        save()

    require_current()
    client_id = sha256((CONNECTOR + "\0" + issue["issue_id"] + "\0" + account["account_id"]).encode()).hexdigest()[:32]
    ledger.update({
        "status": "SUBMITTING",
        "request_started": True,
        "send_requested_at": _now(),
        "clientmsgid": client_id,
        "expected_articles": [{"index": index, "title": item["title"]}
                              for index, item in enumerate(platform_articles, 1)],
        "articles_verified": False,
    })
    ledger["operations"].append({"operation": "mass_send", "clientmsgid": client_id,
                                 "started_at": ledger["send_requested_at"]})
    save()
    try:
        receipt = api.send(ledger["draft_media_id"], client_id)
    except ApiError as error:
        if error.code in CONFIRMATION_CODES:
            ledger.update(status="WAITING_CONFIRMATION", pending_admin_confirmation=True,
                          native_error=error.code, reason="微信要求管理员确认群发")
        else:
            ledger.update(status="FAILED", accepted_by_platform=False,
                          native_error=error.code, reason="微信明确拒绝本次群发")
    except Exception:
        ledger.update(status="UNKNOWN", reason="群发请求传输结果不明")
    else:
        ledger.update(status="ACCEPTED", accepted_by_platform=True, **receipt,
                      reason="群发任务已受理，等待平台完成")
    save()
    return ledger


def reconcile(issue_dir, issue, api):
    """Reconcile only the original platform task; never create a new send."""
    path = Path(issue_dir) / "推送回执.json"
    ledger = json.loads(path.read_text(encoding="utf-8"))

    def save():
        ledger["updated_at"] = _now()
        write_json(path, ledger)

    if not ledger.get("msg_id"):
        if ledger.get("status") == "SUBMITTING":
            ledger["status"] = "UNKNOWN"
            ledger["reason"] = "群发提交后缺少可查询任务号"
            save()
        return ledger
    try:
        native = api.status(ledger["msg_id"])
    except ApiError as error:
        if error.code in CONFIRMATION_CODES:
            ledger.update(status="WAITING_CONFIRMATION", pending_admin_confirmation=True,
                          native_error=error.code, reason="管理员确认流程尚未结束")
        else:
            ledger["reconcile_error"] = {"at": _now(), "operation": "mass_status", "code": error.code}
        save()
        return ledger
    except Exception:
        ledger["reconcile_error"] = {"at": _now(), "operation": "mass_status", "result": "UNKNOWN"}
        save()
        return ledger
    ledger["native_status"] = native
    ledger["native_checked_at"] = _now()
    status = str(native.get("msg_status", "")).upper()
    if status == "SEND_SUCCESS":
        ledger.update(status="PUSH_CONFIRMED", pending_admin_confirmation=False,
                      reason="整次群发已由平台确认完成；逐篇公开结果待独立核对")
        ledger["articles_verified"] = False
        ledger["articles"] = [{"index": item["index"], "title": item["title"],
                               "verification": "UNVERIFIED"} for item in ledger.get("expected_articles", [])]
    elif status == "SENDING":
        ledger.update(status="ACCEPTED", reason="群发任务发送中")
    elif status in ("SEND_FAIL", "SEND_FAILED", "DELETE"):
        ledger.update(status="FAILED", accepted_by_platform=False,
                      reason=f"平台群发任务状态为 {status}")
    else:
        ledger.update(status="UNKNOWN", reason="平台群发任务状态无法识别")
    save()
    return ledger
