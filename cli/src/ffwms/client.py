"""No DB imports, provider credentials, ambient proxy or cross-origin redirects."""
from __future__ import annotations

import json
import os
import re
import tempfile
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit
from uuid import uuid4

EXIT = {"succeeded": 0, "rejected": 3, "waiting_approval": 4, "running": 5,
        "unknown": 6, "invalid": 2, "unavailable": 7, "waiting_confirmation": 8, "failed": 9, "stopped": 10}


class Failure(Exception):
    def __init__(self, code, message, state="rejected", **details):
        super().__init__(message)
        self.data = dict(status=state, error={"code": code, "message": message}, **details)


def origin(value):
    url = urlsplit(value)
    if (not url.hostname or url.username is not None or url.password is not None
            or url.path not in ("", "/") or url.query or url.fragment
            or url.scheme not in ("http", "https") or "\\" in value
            or any(ord(c) <= 32 for c in value)
            or (url.scheme == "http" and url.hostname not in ("localhost", "127.0.0.1", "::1"))):
        raise ValueError("仅支持 HTTPS 或本机回环 HTTP 根地址")
    _ = url.port
    return value.rstrip("/")


def segment(value):
    if not value or value in (".", "..") or "/" in value or "\\" in value:
        raise ValueError("非法资源编号")
    return quote(value, safe="")


def config_path():
    parent = Path(os.environ.get("FFWMS_HOME", Path.home() / ".config" / "ffwms"))
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if parent.is_symlink() or parent.stat().st_uid != os.getuid() or parent.stat().st_mode & 0o077:
        raise ValueError("配置目录必须仅本人可访问（0700）")
    return parent / "connection.json"


def settings():
    file = config_path()
    if file.is_symlink() or (file.exists() and (file.stat().st_mode & 0o077 or file.stat().st_uid != os.getuid())):
        raise ValueError("凭据文件权限应为 0600")
    return json.loads(file.read_text()) if file.exists() else {}


def save(server, data=None):
    file = config_path()
    with tempfile.NamedTemporaryFile("w", dir=file.parent, delete=False) as stream:
        json.dump({"server": origin(server), **(data or {})}, stream)
    os.replace(stream.name, file)


class Client:
    def __init__(self, source="cli"):
        cfg = settings()
        self.server = origin(os.environ.get("FFWMS_URL") or cfg.get("server", ""))
        self.token = os.getenv("FFWMS_TOKEN")
        if self.token and not os.getenv("FFWMS_URL"):
            raise ValueError("环境令牌需要同时指定 FFWMS_URL")
        if not self.token and cfg.get("server") == self.server:
            self.token = cfg.get("access_token")
        self.source = source

    def call(self, path, data=None, *, query=None, method=None):
        url = urlsplit(self.server)
        cls = HTTPSConnection if url.scheme == "https" else HTTPConnection
        conn = cls(url.hostname, url.port, timeout=45)
        headers = {"X-FFWMS-Client": self.source, "Content-Type": "application/json"}
        if path != "/auth/login":
            if not self.token:
                raise Failure("NOT_LOGGED_IN", "请先登录")
            headers["Authorization"] = "Bearer " + self.token
        body = None if data is None else json.dumps(data, allow_nan=False).encode()
        if query:
            path += "?" + urlencode(query)
        uncertain = "unknown" if data is not None else "unavailable"
        try:
            conn.request(method or ("GET" if data is None else "POST"), "/v1" + path, body, headers)
            res = conn.getresponse()
            raw = res.read()
            if res.status >= 500 or 300 <= res.status < 400 or res.status == 408:
                raise Failure("HTTP_" + str(res.status), "服务未确认结果", uncertain)
            value = json.loads(raw) if raw else {}
            if res.status >= 400:
                err = value.get("error", {})
                if not isinstance(err, dict):
                    err = {"code": err, "message": value.get("message")}
                detail = value.get("detail")
                message = err.get("message") or (detail if isinstance(detail, str) else "请求被拒绝")
                raise Failure(err.get("code", "HTTP_" + str(res.status)), message, http=res.status)
            return value
        except (OSError, HTTPException, json.JSONDecodeError, UnicodeError):
            raise Failure("TRANSPORT", "连接或响应异常，请先核实原命令", uncertain) from None
        finally:
            conn.close()

    def caps(self):
        offset = 0
        while True:
            page = self.call("/capabilities", query=dict(offset=offset, limit=200))
            yield from page["capabilities"]
            offset += page["count"]
            if offset >= page["total"] or not page["count"]:
                break

    def status(self, ref):
        try:
            result = self.call("/commands/" + segment(ref))
            if result.get("status") == "succeeded":
                spec = self.call("/capabilities/" + segment(result["capability_id"]))
                result["completion_semantics"] = spec["completion_semantics"]
                if spec["completion_semantics"] != "sync":
                    result.update(status="running", submission="succeeded")
            return result
        except Failure as exc:
            if exc.data.get("http") == 404:
                raise Failure("UNCONFIRMED", "没有可见的提交结果，不能据此判定失败",
                              "unknown", command_ref=ref) from None
            raise

    def invoke(self, capability, payload, *, ref=None, approval=None, recover=False):
        if not isinstance(payload, dict) or not re.fullmatch(r"CAP-[A-Z]{2,5}-\d{3}", capability):
            raise ValueError("请提供能力编号及 JSON 对象")
        path = "/capabilities/" + capability
        spec = self.call(path)
        if recover and not ref:
            raise ValueError("恢复需要原命令号")
        if ref is not None and not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", ref):
            raise ValueError("命令号格式错误")
        if recover:
            try:
                known = self.status(ref)
            except Failure as exc:
                if exc.data["error"]["code"] != "UNCONFIRMED":
                    raise
            else:
                if known["capability_id"] != capability:
                    raise Failure("REFERENCE_CONFLICT", "原能力不同")
                # The server compares the original payload digest on replay.
        if spec["side_effect_level"] != "read" and not ref:
            ref = "cli-" + uuid4().hex
        if ref and "command_ref" in spec.get("input_schema", {}).get("required", []) and "command_ref" not in payload:
            payload = dict(payload, command_ref=ref)
        body = dict(payload=payload, command_ref=ref, approval_token=approval,
                    request_id=uuid4().hex)
        try:
            result = self.call(path, body)
        except Failure as exc:
            exc.data.update(command_ref=ref, capability_id=capability)
            if exc.data["status"] == "unknown" and ref:
                exc.data["recovery"] = "ffwms command status " + ref
            raise
        result["completion_semantics"] = spec["completion_semantics"]
        if result.get("status") == "succeeded" and spec["completion_semantics"] != "sync":
            result.update(status="running", submission="succeeded")
        return result
