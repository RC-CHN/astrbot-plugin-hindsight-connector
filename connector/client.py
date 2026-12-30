"""Small HTTP client for Hindsight's existing API."""

import asyncio
import socket
import ssl
import time
from urllib.parse import quote, unquote, urlsplit

import httpx

from .policy import (
    LEGACY_RETAIN_MISSION,
    RETAIN_DEFAULTS,
    V023_RETAIN_INSTRUCTIONS,
    V024_OBSERVATIONS_MISSION,
    V024_RETAIN_INSTRUCTIONS,
    V031_OBSERVATIONS_MISSION,
    V031_RETAIN_INSTRUCTIONS,
    V031_RETAIN_MISSION,
)


class HindsightError(Exception):
    """Sanitized HTTP failure that never includes keys or conversation bodies."""

    def __init__(self, status: int = 0, *, kind: str | None = None):
        self.status = status
        self.kind = kind or ("http" if status else "transport")
        message = (
            f"Hindsight HTTP {status}"
            if status
            else f"Hindsight transport error ({self.kind})"
        )
        if self.kind == "invalid_response":
            message = f"Hindsight invalid response (HTTP {status})"
        super().__init__(message)


class HindsightClient:
    """Use an explicit endpoint without forwarding secrets through redirects."""

    def __init__(self, base_url: str, api_key: str, transport=None):
        url = urlsplit(base_url)
        if (
            url.scheme not in {"http", "https"}
            or not url.netloc
            or url.username is not None
            or url.password is not None
            or "@" in url.netloc
            or url.query
            or url.fragment
        ):
            raise ValueError(
                "Use an HTTP(S) Hindsight origin without credentials, query or fragment"
            )
        try:
            base_url = str(httpx.URL(base_url))
        except httpx.InvalidURL:
            raise ValueError("Invalid Hindsight endpoint") from None
        self.http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=httpx.Timeout(15, connect=3),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )
        self.known_banks: set[str] = set()

    async def request(
        self, method: str, path: str, body=None, *, params=None, with_status=False
    ):
        """Send a request and return JSON without exposing response bodies in errors.

        Args:
            method: HTTP method.
            path: Relative API path.
            body: Optional JSON request body.
            params: Optional query parameters, encoded by the HTTP client.
            with_status: Return the HTTP status alongside successful JSON.

        Returns:
            Parsed JSON, optionally paired with the successful HTTP status.

        Raises:
            HindsightError: On transport, HTTP or invalid JSON failures.
        """
        if (
            not isinstance(path, str)
            or not path.startswith("/")
            or path.startswith("//")
        ):
            raise HindsightError(kind="invalid_request")
        try:
            response = await self.http.request(method, path, json=body, params=params)
        except httpx.InvalidURL:
            raise HindsightError(kind="invalid_request") from None
        except httpx.HTTPError as exc:
            kinds = {
                httpx.ConnectTimeout: "connect_timeout",
                httpx.ReadTimeout: "read_timeout",
                httpx.WriteTimeout: "write_timeout",
                httpx.PoolTimeout: "pool_timeout",
                httpx.ConnectError: "connect",
                httpx.ProtocolError: "protocol",
            }
            kind = next(
                (value for cls, value in kinds.items() if isinstance(exc, cls)),
                "transport",
            )
            cause = exc
            for _ in range(8):
                if isinstance(cause, ssl.SSLError):
                    kind = "tls"
                    break
                if isinstance(cause, socket.gaierror):
                    kind = "dns"
                    break
                if isinstance(cause, ConnectionRefusedError):
                    kind = "refused"
                    break
                cause = cause.__cause__
                if cause is None:
                    break
            raise HindsightError(kind=kind) from None
        if not 200 <= response.status_code < 300:
            kind = "http"
            # Recognize only the exact bank-specific response. A proxy's generic
            # 404 must never appear as a healthy, not-yet-created memory bank.
            parts = path.split("/")
            if response.status_code == 404:
                content_type = (
                    response.headers.get("content-type", "")
                    .partition(";")[0]
                    .strip()
                    .lower()
                )
                if content_type.startswith("text/html"):
                    kind = "proxy_404"
                elif len(parts) >= 5 and parts[1:4] == ["v1", "default", "banks"]:
                    try:
                        body = response.json()
                        if (
                            isinstance(body, dict)
                            and body.get("detail")
                            == f"Bank '{unquote(parts[4])}' not found"
                        ):
                            kind = "bank_missing"
                            self.known_banks.discard(unquote(parts[4]))
                    except ValueError:
                        pass
            raise HindsightError(response.status_code, kind=kind)
        try:
            result = response.json() if response.content else {}
            if not isinstance(result, dict):
                raise ValueError("Expected a JSON object")
            return (result, response.status_code) if with_status else result
        except ValueError:
            raise HindsightError(
                response.status_code, kind="invalid_response"
            ) from None

    async def diagnose(self, bank_id: str):
        """Check the authenticated stats endpoint without model calls or writes.

        Args:
            bank_id: Only the current UMO's derived bank identity.

        Returns:
            Sanitized connectivity, timing, HTTP status, guidance and bank stats.
        """
        started = time.monotonic()
        result = {
            "state": "ok",
            "label": "连接正常",
            "detail": "API 和鉴权正常，当前记忆库可访问。",
            "hint": "",
            "http_status": 200,
            "stats": {},
            "endpoint": str(
                self.http.base_url.copy_with(
                    username=None,
                    password=None,
                    path="/",
                    query=None,
                    fragment=None,
                )
            ),
        }
        try:
            async with asyncio.timeout(3):
                data, code = await self.request(
                    "GET",
                    f"/v1/default/banks/{quote(bank_id, safe='')}/stats",
                    with_status=True,
                )
            result["http_status"] = code
            if (
                data.get("bank_id") != bank_id
                or not isinstance(data.get("total_nodes"), int)
                or not isinstance(data.get("nodes_by_fact_type"), dict)
            ):
                raise HindsightError(code, kind="invalid_response")
            result["stats"] = data
        except (HindsightError, TimeoutError) as exc:
            result["state"] = "error"
            result["http_status"] = (
                (exc.status or None) if isinstance(exc, HindsightError) else None
            )
            kind = exc.kind if isinstance(exc, HindsightError) else "timeout"
            messages = {
                "bank_missing": (
                    "API 可达",
                    "当前记忆库尚未创建。",
                    "首次提交记忆时自动创建。",
                ),
                "dns": (
                    "域名解析失败",
                    "无法解析 API 地址中的主机名。",
                    "检查地址拼写和 AstrBot 容器的 DNS 配置。",
                ),
                "tls": (
                    "TLS 校验失败",
                    "HTTPS 连接或证书校验失败。",
                    "检查协议、证书域名、有效期和容器信任的 CA。",
                ),
                "refused": (
                    "连接被拒绝",
                    "目标端口拒绝连接。",
                    "检查 API 地址、端口、Service 暴露及服务是否启动。",
                ),
                "connect": (
                    "无法建立连接",
                    "无法连接 API 服务。",
                    "检查地址、端口、容器路由和防火墙。",
                ),
                "connect_timeout": (
                    "连接超时",
                    "连接 API 服务超时。",
                    "检查网络路由、防火墙和服务监听地址。",
                ),
                "read_timeout": (
                    "响应超时",
                    "连接后未及时收到响应。",
                    "检查 Hindsight API 负载及服务日志。",
                ),
                "write_timeout": (
                    "发送超时",
                    "发送请求超时。",
                    "检查网络和 API 服务状态。",
                ),
                "pool_timeout": (
                    "本地连接繁忙",
                    "等待可用 HTTP 连接超时。",
                    "稍后重试，并检查并发请求是否持续积压。",
                ),
                "timeout": (
                    "检测超时",
                    "检查未在 3 秒内完成。",
                    "检查网络与服务负载。",
                ),
                "protocol": (
                    "协议异常",
                    "请求或响应不符合 HTTP 协议。",
                    "检查 HTTP/HTTPS、反向代理和密钥格式。",
                ),
                "invalid_response": (
                    "响应内容异常",
                    "收到的内容不是预期的 Hindsight 统计响应。",
                    "检查是否填成控制台地址、登录页或错误的代理入口。",
                ),
                "transport": (
                    "网络请求失败",
                    "连接在请求过程中发生异常。",
                    "检查容器网络、API 服务和反向代理。",
                ),
            }
            code = result["http_status"]
            if kind in messages:
                label, detail, hint = messages[kind]
                if kind == "bank_missing":
                    result["state"] = "empty"
            elif code == 401:
                label, detail, hint = (
                    "鉴权失败",
                    "API 拒绝了当前密钥。",
                    "检查 Hindsight API Key。",
                )
            elif code == 403:
                label, detail, hint = (
                    "权限不足",
                    "当前请求被禁止访问。",
                    "检查 API Key 权限、Bank 访问策略及代理访问限制。",
                )
            elif code == 404:
                label, detail, hint = (
                    "接口不存在",
                    "统计接口返回 404。",
                    "检查 API 端口和根地址。",
                )
            elif code == 429:
                label, detail, hint = (
                    "请求受限",
                    "API 返回限流状态。",
                    "稍后重试，并检查服务或代理的限流设置。",
                )
            elif code and code >= 500:
                label, detail, hint = (
                    "服务端异常",
                    "API 或反向代理返回服务器错误。",
                    "检查 Hindsight API、网关和数据库的运行状态及日志。",
                )
            elif code and 300 <= code < 400:
                label, detail, hint = (
                    "地址发生重定向",
                    "服务返回了重定向响应。",
                    "填写最终 API 根地址，检查 HTTP/HTTPS 和登录代理。",
                )
            else:
                label, detail, hint = (
                    "接口请求失败",
                    "API 拒绝了统计查询。",
                    "检查 Hindsight API 版本、服务配置和访问规则。",
                )
            result.update(label=label, detail=detail, hint=hint)
        result.update(
            elapsed_ms=round((time.monotonic() - started) * 1000),
            checked_at=time.time(),
        )
        return result

    async def ensure_bank(self, bank_id: str, label: str):
        """Create a missing bank or upgrade only an unchanged plugin default mission.

        Args:
            bank_id: Plugin-derived isolated bank identifier.
            label: Human-readable source label.
        """
        if not bank_id or bank_id in {".", ".."} or "/" in bank_id:
            raise HindsightError(kind="invalid_request")
        if bank_id in self.known_banks:
            return
        path = f"/v1/default/banks/{quote(bank_id, safe='')}"
        try:
            data = await self.request("GET", path + "/config")
        except HindsightError as exc:
            if exc.status != 404 or exc.kind == "proxy_404":
                raise
            await self.request(
                "PUT",
                path,
                {
                    "name": label,
                    **RETAIN_DEFAULTS,
                    "enable_observations": True,
                },
            )
        else:
            config = data.get("config")
            overrides = data.get("overrides")
            config = config if isinstance(config, dict) else {}
            overrides = overrides if isinstance(overrides, dict) else {}
            legacy = (
                overrides.get("retain_mission") == LEGACY_RETAIN_MISSION
                and config.get("retain_extraction_mode") == "concise"
                and not config.get("retain_custom_instructions")
            )
            previous = (
                overrides.get("retain_mission") == V031_RETAIN_MISSION
                and config.get("retain_extraction_mode") == "custom"
                and overrides.get("retain_custom_instructions")
                in (
                    V023_RETAIN_INSTRUCTIONS,
                    V024_RETAIN_INSTRUCTIONS,
                    V031_RETAIN_INSTRUCTIONS,
                )
            )
            if (legacy or previous) and not config.get("retain_strategies"):
                updates = {
                    key: value
                    for key, value in RETAIN_DEFAULTS.items()
                    if key != "retain_chunk_size"
                }
                if config.get("consolidation_strategies") or config.get(
                    "observations_mission"
                ) not in (
                    None,
                    "",
                    V024_OBSERVATIONS_MISSION,
                    V031_OBSERVATIONS_MISSION,
                ):
                    # A human-authored consolidation policy remains authoritative.
                    updates.pop("observations_mission")
                if (
                    "retain_chunk_size" not in overrides
                    and config.get("retain_chunk_size") == 3000
                ):
                    # Our documents are already bounded; keep their corrections together.
                    updates["retain_chunk_size"] = 12000
                await self.request(
                    "PATCH",
                    path + "/config",
                    {"updates": updates},
                )
        self.known_banks.add(bank_id)

    async def recall(
        self,
        bank_id: str,
        query: str,
        max_tokens: int = 1200,
    ):
        """Recall existing memories without creating banks on read.

        Args:
            bank_id: Current UMO's bank.
            query: Bounded current input.
            max_tokens: Server-side result budget.

        Returns:
            Recall results, or an empty list for a bank not created yet.
        """
        body = {
            "query": query,
            "budget": "low",
            "max_tokens": max_tokens,
            "prefer_observations": True,
            # A minimal content budget still returns the observation's source IDs.
            "include": {"entities": None, "source_facts": {"max_tokens": 1}},
        }
        try:
            data = await self.request(
                "POST",
                f"/v1/default/banks/{quote(bank_id, safe='')}/memories/recall",
                body,
            )
        except HindsightError as exc:
            if exc.status == 404:
                self.known_banks.discard(bank_id)
                return []
            raise
        return data.get("results", [])

    async def close(self):
        """Close pooled connections."""
        await self.http.aclose()

    async def list_memories(
        self,
        bank_id: str,
        *,
        query: str = "",
        page: int = 1,
        kind: str = "",
        limit: int = 5,
        entity: str = "",
    ):
        """Read a bounded page without running semantic recall or creating a bank.

        Args:
            bank_id: Current UMO's derived bank identity.
            query: Optional literal text search.
            page: One-based page number.
            kind: Fact type or the failed consolidation filter.
            limit: Page size for the calling view.
            entity: Optional entity ID selected in the co-occurrence graph.

        Returns:
            The memory page, or an empty page when the bank does not exist.
        """
        params = {
            "limit": limit,
            "offset": (page - 1) * limit,
            "time_field": "created_at",
            "state": "valid",
        }
        if query:
            params["q"] = query
        if kind:
            params["consolidation_state" if kind == "failed" else "type"] = kind
        if entity:
            params["entity_id"] = entity
        try:
            return await self.request(
                "GET",
                f"/v1/default/banks/{quote(bank_id, safe='')}/memories/list",
                params=params,
            )
        except HindsightError as exc:
            if exc.status == 404:
                self.known_banks.discard(bank_id)
                return {"items": [], "total": 0}
            raise

    async def stats(self, bank_id: str):
        """Read current bank counters without forcing a costly recomputation.

        Args:
            bank_id: Current UMO's derived bank identity.

        Returns:
            Bank counters, or an empty dictionary for a missing bank.
        """
        try:
            return await self.request(
                "GET", f"/v1/default/banks/{quote(bank_id, safe='')}/stats"
            )
        except HindsightError as exc:
            if exc.status == 404:
                self.known_banks.discard(bank_id)
                return {}
            raise
