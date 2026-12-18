"""Local REST interface provided by xpzouying/xiaohongshu-mcp."""
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import sys

from .xhs_policy import AUTHOR, Block, owner_file

HOST = "127.0.0.1"
PORT = 18060
VERSION = "v2.8.0"
SERVICE = Path("services/xiaohongshu-mcp")
RETRYABLE = {
    "MCP_SERVICE_UNAVAILABLE", "MCP_LOGIN_REQUIRED", "MCP_ACCOUNT_UNVERIFIED",
    "MCP_RESPONSE_INVALID", "MCP_TOKEN_MISSING", "MCP_AUTHENTICATION_FAILED", "MCP_REQUEST_FAILED",
}


def token(root):
    folder = root / SERVICE
    try:
        value = owner_file(folder, folder / "local-token").read_text().strip()
        if re.fullmatch(r"[a-f0-9]{64}", value):
            return value
    except (OSError, ValueError):
        pass
    raise Block("MCP_TOKEN_MISSING")


def request(root, path, payload=None, *, timeout=20):
    conn = HTTPConnection(HOST, PORT, timeout=timeout)
    headers = {"Authorization": "Bearer " + token(root),
               "Accept": "application/json, text/event-stream" if path == "/mcp" else "application/json"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    try:
        conn.request("GET" if payload is None else "POST", path,
                     body=None if payload is None else json.dumps(payload).encode(), headers=headers)
        response = conn.getresponse()
        if response.status in (401, 403):
            raise Block("MCP_AUTHENTICATION_FAILED")
        if response.status != 200:
            raise Block("MCP_REQUEST_FAILED")
        value = json.loads(response.read(524_289))
        if not isinstance(value, dict):
            raise ValueError("Expected a JSON object")
        return value
    except (OSError, HTTPException) as error:
        raise Block("MCP_SERVICE_UNAVAILABLE") from error
    except Block:
        raise
    except ValueError as error:
        raise Block("MCP_RESPONSE_INVALID") from error
    finally:
        conn.close()


def probe(root):
    payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    value = request(root, "/mcp", payload)
    result = value.get("result")
    tools = (result or {}).get("tools", []) if isinstance(result, dict) else []
    if value.get("id") != 1 or not isinstance(tools, list) or not any(
            isinstance(tool, dict) and tool.get("name") == "publish_content" for tool in tools):
        raise Block("MCP_PUBLISH_TOOL_UNAVAILABLE")
    return {"status": "MCP_READY", "upstream": VERSION, "publish_content": True}


def account(root, author):
    value = request(root, "/api/v1/login/status", timeout=35)
    data = value.get("data")
    if value.get("success") is not True or not isinstance(data, dict):
        raise Block("MCP_RESPONSE_INVALID")
    if data.get("is_logged_in") is not True:
        raise Block("MCP_LOGIN_REQUIRED")
    user = data.get("user_id")
    if not isinstance(user, str) or not AUTHOR.fullmatch(user):
        raise Block("MCP_ACCOUNT_UNVERIFIED")
    if user != author:
        raise Block("MCP_ACCOUNT_MISMATCH")


def publish(root, payload):
    value = request(root, "/api/v1/publish", payload, timeout=180)
    data = value.get("data")
    if (value.get("success") is True and isinstance(data, dict)
            and data.get("status") == "发布完成" and data.get("title") == payload["title"]
            and data.get("content") == payload["content"] and data.get("images") == len(payload["images"])):
        return {"status": "ACCEPTED", "reason": "MCP_REPORTED_SUBMITTED"}
    return {"status": "UNKNOWN", "reason": "MCP_SUBMISSION_UNVERIFIED"}


def serve(root):
    folder = root / SERVICE
    binary = str(folder / VERSION / "xiaohongshu-mcp")
    environment = {**os.environ, "AUTH_TOKEN": token(root), "COOKIES_PATH": str(folder / "cookies.json")}
    os.umask(0o077)
    os.chdir(folder)
    os.execve(binary, [binary, "-port", f"{HOST}:{PORT}"], environment)


if __name__ == "__main__":
    if sys.argv[1:] != ["serve"]:
        sys.exit("Usage: python -m opsloop.xhs_mcp serve")
    serve(Path(__file__).resolve().parents[1])
