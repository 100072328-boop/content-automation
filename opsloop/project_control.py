"""Persistent, project-scoped coordination for dashboard controls and local workers."""
import argparse
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
import fcntl
import getpass
import hashlib
import hmac
import json
from os import fsync
from pathlib import Path
import secrets
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "ai-b2b-pilot"
LIVE_ROOT = Path.home() / "Desktop" / "内容自动化"
APP_SUPPORT = Path.home() / "Library" / "Application Support"
TOPIC_RUNTIME = APP_SUPPORT / "ContentTopicReview"
PUBLISH_RUNTIME = APP_SUPPORT / "ContentPublisher"
LIVE_DB = APP_SUPPORT / "ContentCollector" / "data" / "collector.db"
LIVE_CONTROL = APP_SUPPORT / "ContentProjectControl" / PROJECT
PASSWORD_ROUNDS = 600_000


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def write_json(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(value, output, ensure_ascii=False)
            output.flush()
            fsync(output.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


@contextmanager
def file_lock(path, mode):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("a") as handle:
        try:
            fcntl.flock(handle, mode)
        except BlockingIOError:
            yield False
        else:
            yield True


class ProjectGate:
    def __init__(self, root=ROOT):
        self.directory = LIVE_CONTROL if Path(root) in (LIVE_ROOT, TOPIC_RUNTIME, PUBLISH_RUNTIME) else Path(root) / "data" / "project-control"
        self.state_path = self.directory / "state.json"
        self.password_path = self.directory / "password.json"
        self.activity_path = self.directory / "activity.lock"

    def state(self):
        state = read_json(self.state_path, {"mode": "running", "changedAt": None, "lastResetAt": None})
        if state["mode"] not in {"running", "paused", "resetting", "reset_failed"}:
            raise ValueError("项目状态文件无效")
        return state

    def update_lock(self):
        return file_lock(self.directory / "control.lock", fcntl.LOCK_EX)

    def save(self, mode, **fields):
        state = {**self.state(), "mode": mode, "changedAt": timestamp(), **fields}
        write_json(self.state_path, state)
        return state

    @contextmanager
    def work(self):
        with file_lock(self.activity_path, fcntl.LOCK_SH | fcntl.LOCK_NB) as locked:
            yield locked and self.state()["mode"] == "running"

    def exclusive(self):
        return file_lock(self.activity_path, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def set_password(self, password):
        if not password or not 6 <= len(password) <= 128:
            raise ValueError("管理密码长度须为 6 到 128 个字符")
        salt = secrets.token_bytes(24)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PASSWORD_ROUNDS)
        with self.update_lock():
            write_json(self.password_path, {"salt": salt.hex(), "digest": digest.hex()})

    def verify_password(self, password):
        if not isinstance(password, str) or not 1 <= len(password) <= 128:
            return False
        data = read_json(self.password_path, None)
        if data is None:
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(data["salt"]), PASSWORD_ROUNDS)
        return hmac.compare_digest(digest, bytes.fromhex(data["digest"]))


def for_collector(project, db_path):
    if project == PROJECT and Path(db_path).resolve() == LIVE_DB:
        return ProjectGate(LIVE_ROOT)
    return None


def managed_work(gate):
    return gate.work() if gate is not None else nullcontext(True)


def main():
    parser = argparse.ArgumentParser(description="查询项目开关或修改本机管理密码")
    parser.add_argument("action", choices=("status", "set-password"))
    args = parser.parse_args()
    gate = ProjectGate()
    if args.action == "set-password":
        password = getpass.getpass("新管理密码：")
        if password != getpass.getpass("再次输入："):
            parser.error("两次输入的密码不同")
        gate.set_password(password)
        print("管理密码已设置")
    else:
        print(json.dumps(gate.state(), ensure_ascii=False))


if __name__ == "__main__":
    main()
