"""Chat-completions API adapter. No network access without explicit operator configuration."""
import http.client
import json
import os
import re
from urllib.parse import urlsplit

MAX_OUTPUT = 1024


class ProviderError(Exception):
    pass


PRIVATE = re.compile(r"password|authorization|secret|token|api[_-]?key|credential|cookie|digest|base64|phone|email|private_key", re.I)
SECRET = re.compile(r"(?i)(bearer\s+\S+|sk-[\w-]{12,}|(?:密码|口令|令牌|password|secret|token|api[_-]?key)\s*[:=：]\s*\S+)")


def minimize(value):
    """Bound tool results and do not send credentials, human comments or full files."""
    if isinstance(value, dict):
        return {k: minimize(v) for k, v in value.items() if not PRIVATE.search(k)
                and k not in {"note", "remark", "comment", "address", "raw", "contact", "operator_name"}}
    if isinstance(value, list):
        return [minimize(v) for v in value[:12]]
    if isinstance(value, str):
        return SECRET.sub("[已隐藏]", value)[:800]
    return value


class Provider:
    def __init__(self):
        self.key = os.getenv("FFWMS_AI_KEY", "")
        self.metered = False
        self.model = os.getenv("FFWMS_AI_MODEL", "")
        self.endpoint = os.getenv("FFWMS_AI_ENDPOINT", "")
        self.style = os.getenv("FFWMS_AI_PROTOCOL", "ollama")

    def chat(self, messages, tools, emit):
        if not self.endpoint or not self.model:
            raise ProviderError("未配置模型服务，请联系实施管理员。")
        u = urlsplit(self.endpoint)
        if (not u.hostname or u.username or u.password or u.query or u.fragment
                or self.style not in ("ollama", "openai")
                or (u.scheme != "https" and not (u.scheme == "http" and u.hostname in
                    {"127.0.0.1", "::1", "localhost"}))):
            raise ProviderError("模型服务配置无效。")
        try:
            temperature = float(os.getenv("FFWMS_AI_TEMPERATURE", "0"))
            output = int(os.getenv("FFWMS_AI_OUTPUT", str(MAX_OUTPUT)))
            if not 0 <= temperature <= 1 or not 64 <= output <= MAX_OUTPUT:
                raise ValueError
        except ValueError:
            raise ProviderError("模型参数超出允许范围。") from None
        ollama = self.style == "ollama"
        if ollama:
            for entry in messages:
                for call in entry.get("tool_calls", []):
                    fn = call["function"]
                    fn["arguments"] = json.loads(fn["arguments"])
                if entry["role"] == "tool":
                    entry["tool_name"] = entry["name"]
        request = dict(model=self.model, messages=messages, tools=tools, stream=True)
        if ollama:
            request.update(think=False, options=dict(temperature=temperature, num_predict=output, num_ctx=16384))
        else:
            request.update(temperature=temperature, max_tokens=output, stream_options={"include_usage": True})
        body = json.dumps(request, ensure_ascii=False).encode()
        if len(body) > 45000:
            raise ProviderError("上下文超过模型输入限额，请缩小查询。")
        conn = (http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection)(
            u.hostname, u.port, timeout=90)
        headers = {"Content-Type": "application/json"}
        if key := self.key:
            headers["Authorization"] = "Bearer " + key
        try:
            conn.request("POST", u.path or "/", body, headers)
            res = conn.getresponse()
            if res.status == 429:
                raise ProviderError("模型限流，请稍后继续。")
            if res.status != 200:
                raise ProviderError(f"模型服务返回 HTTP {res.status}，请核实配置。")
            answer, calls, usage, total = "", {}, 0, 0
            while True:
                packet = res.readline(65537)
                if not packet:
                    raise ProviderError("模型响应中断，尚未确认完整结果。")
                total += len(packet)
                if total > 1_000_000 or len(packet) > 65536:
                    raise ProviderError("模型流超出限制。")
                if not ollama:
                    if not packet.startswith(b"data:"):
                        continue
                    packet = packet[5:].strip()
                    if packet == b"[DONE]":
                        break
                obj = json.loads(packet)
                if obj.get("error"):
                    raise ProviderError("模型未完成请求，请检查服务。")
                if ollama:
                    delta = obj.get("message") or {}
                    usage = obj.get("prompt_eval_count", 0) + obj.get("eval_count", 0)
                else:
                    usage = (obj.get("usage") or {}).get("total_tokens") or usage
                    choice = (obj.get("choices") or [{}])[0]
                    if choice.get("finish_reason") in {"length", "content_filter"}:
                        raise ProviderError("模型输出不完整。")
                    delta = choice.get("delta") or {}
                if text := delta.get("content"):
                    answer += text
                    if len(answer) > 8000:
                        raise ProviderError("回答过长，请缩小范围。")
                    emit(answer)
                for call in delta.get("tool_calls") or []:
                    index = len(calls) if ollama else call.get("index", 0)
                    entry = calls.setdefault(index, {"name": "", "args": ""})
                    fn = call["function"]
                    entry["name"] += fn.get("name") or ""
                    a = fn.get("arguments", "")
                    entry["args"] += a if isinstance(a, str) else json.dumps(a)
                if ollama and obj.get("done"):
                    if obj.get("done_reason") == "length":
                        raise ProviderError("模型输出不完整。")
                    break
            if len(calls) > 6:
                raise ProviderError("一次最多安排六个动作，请拆分目标。")
            if type(usage) is not int or not 0 <= usage <= 100_000_000:
                raise ProviderError("模型用量数据无法核实。")
            self.metered = usage > 0
            return answer, [(v["name"], json.loads(v["args"] or "{}")) for v in calls.values()], (
                usage or len(body) + len(answer.encode()))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, http.client.HTTPException):
            raise ProviderError("模型连接或数据异常，请检查服务后继续。") from None
        finally:
            conn.close()
