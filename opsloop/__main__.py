"""CLI and localhost JSON API for the operations loop."""
import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from .core import Loop, LoopError


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def execute(loop, action, data):
    if action == "init":
        return loop.init()
    if action == "ingest":
        return loop.ingest(data["items"])
    if action == "topics":
        return loop.topics()
    if action == "produce":
        return loop.produce(data["topic_id"])
    if action == "approve":
        return loop.approve(data["content_id"])
    if action == "schedule":
        return loop.schedule(data["content_id"], data["scheduled_at"])
    if action == "dispatch":
        return loop.dispatch(data.get("at"), data.get("mode", "dry-run"))
    if action == "confirm":
        return loop.confirm(data["job_id"], data["url"], data["external_id"])
    if action == "metrics":
        return loop.metrics(data["job_id"], data["snapshot"])
    if action == "review":
        return loop.review(data["job_id"])
    raise LoopError("未知操作")


class Handler(BaseHTTPRequestHandler):
    def _reply(self, status, payload):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        route = urlparse(self.path).path.strip("/")
        try:
            loop = Loop(self.server.db)
            try:
                if route == "health":
                    result = {"ok": True, "mode": "local_framework"}
                elif route in ("sources", "topics", "contents", "jobs", "reviews", "feedback"):
                    result = loop.list(route)
                elif route.startswith("jobs/") and route.endswith("/events"):
                    result = loop.events(int(route.split("/")[1]))
                elif route.startswith("jobs/") and route.endswith("/metrics"):
                    result = loop.snapshots(int(route.split("/")[1]))
                else:
                    self._reply(404, {"error": "not_found"})
                    return
            finally:
                loop.close()
            self._reply(200, result)
        except (LoopError, ValueError) as exc:
            self._reply(400, {"error": str(exc)})

    def do_POST(self):
        route = urlparse(self.path).path.strip("/")
        if route not in ("ingest", "topics", "produce", "approve", "schedule", "dispatch", "confirm", "metrics", "review"):
            self._reply(404, {"error": "not_found"})
            return
        try:
            if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
                raise LoopError("POST 必须使用 application/json")
            origin = self.headers.get("Origin", "")
            if origin and urlparse(origin).hostname not in ("127.0.0.1", "localhost"):
                raise LoopError("不允许跨站点写入本地服务")
            size = int(self.headers.get("Content-Length", "0"))
            if size > 2_000_000 or size < 0:
                raise LoopError("请求体最大 2 MB")
            data = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(data, dict):
                raise LoopError("JSON 请求体必须为对象")
            loop = Loop(self.server.db)
            try:
                result = execute(loop, route, data)
            finally:
                loop.close()
            self._reply(200, result)
        except (LoopError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            self._reply(400, {"error": str(exc)})


def main(argv=None):
    parser = argparse.ArgumentParser(description="四平台内容运营闭环（默认不真实发布）")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("init")
    command = sub.add_parser("ingest")
    command.add_argument("file")
    sub.add_parser("topics")
    command = sub.add_parser("produce")
    command.add_argument("topic_id", type=int)
    command = sub.add_parser("approve")
    command.add_argument("content_id", type=int)
    command = sub.add_parser("schedule")
    command.add_argument("content_id", type=int)
    command.add_argument("scheduled_at", help="ISO 8601，必须含时区")
    command = sub.add_parser("dispatch")
    command.add_argument("--at", help="测试用到期时间，ISO 8601")
    command.add_argument("--mode", default="dry-run", choices=("dry-run", "manual"))
    command = sub.add_parser("confirm")
    command.add_argument("job_id", type=int)
    command.add_argument("url")
    command.add_argument("external_id")
    command = sub.add_parser("metrics")
    command.add_argument("job_id", type=int)
    command.add_argument("file")
    command = sub.add_parser("review")
    command.add_argument("job_id", type=int)
    sub.add_parser("status")
    command = sub.add_parser("events")
    command.add_argument("job_id", type=int)
    command = sub.add_parser("snapshots")
    command.add_argument("job_id", type=int)
    command = sub.add_parser("serve")
    command.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    if args.action == "serve":
        # Init before serving, but each request opens its own SQLite connection.
        initial = Loop()
        db = str(initial.db)
        initial.close()
        server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
        server.db = db
        print("Local API: http://127.0.0.1:%d (NO AUTH; do not expose publicly)" % args.port, flush=True)
        server.serve_forever()
        return
    loop = Loop()
    try:
        if args.action == "status":
            result = {k: loop.list(k) for k in ("topics","contents","jobs","reviews","feedback")}
        elif args.action == "events":
            result = loop.events(args.job_id)
        elif args.action == "snapshots":
            result = loop.snapshots(args.job_id)
        else:
            data = vars(args)
            if args.action == "ingest":
                data["items"] = load_json(args.file)
            elif args.action == "metrics":
                data["snapshot"] = load_json(args.file)
            result = execute(loop, args.action, data)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (LoopError, ValueError, KeyError, OSError) as exc:
        print("错误："+str(exc), file=sys.stderr)
        return 2
    finally:
        loop.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
