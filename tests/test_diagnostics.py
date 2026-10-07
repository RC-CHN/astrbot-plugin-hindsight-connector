"""Read-only connectivity probes distinguish API, auth and network failures."""

import json
import socket
import ssl
from unittest.mock import AsyncMock

import httpx
import pytest

from connector.client import HindsightClient


async def probe(response=None, error=None):
    requests = []

    def respond(request):
        requests.append(request)
        if error:
            raise error
        return response

    client = HindsightClient(
        "https://memory.example/proxy", "test-secret", httpx.MockTransport(respond)
    )
    try:
        result = await client.diagnose("current-bank")
        assert len(requests) == 1
        assert requests[0].method == "GET" and not requests[0].content
        assert requests[0].url.path == "/proxy/v1/default/banks/current-bank/stats"
        assert requests[0].headers["Authorization"] == "Bearer test-secret"
        assert result["elapsed_ms"] >= 0 and result["checked_at"] > 0
        assert result["endpoint"] == "https://memory.example/"
        assert "test-secret" not in json.dumps(result)
        assert "SENSITIVE" not in json.dumps(result)
        assert not client.known_banks
        return result
    finally:
        await client.close()


async def test_healthy_probe_reads_current_bank_and_preserves_counters():
    data = {
        "bank_id": "current-bank",
        "total_nodes": 7,
        "nodes_by_fact_type": {"world": 7},
        "total_observations": 2,
    }
    result = await probe(httpx.Response(200, json=data))
    assert result["state"] == "ok" and result["http_status"] == 200
    assert result["stats"] == data


@pytest.mark.parametrize(
    "detail,expected",
    [
        ("Bank 'current-bank' not found", "empty"),
        ("Bank 'another-bank' not found", "error"),
        ("Not Found", "error"),
    ],
)
async def test_only_exact_missing_bank_response_counts_as_reachable(detail, expected):
    result = await probe(httpx.Response(404, json={"detail": detail}))
    assert result["state"] == expected and result["http_status"] == 404
    assert result["label"] == ("API 可达" if expected == "empty" else "接口不存在")


@pytest.mark.parametrize(
    "code,label",
    [
        (401, "鉴权失败"),
        (403, "权限不足"),
        (429, "请求受限"),
        (500, "服务端异常"),
        (503, "服务端异常"),
        (302, "地址发生重定向"),
        (400, "接口请求失败"),
    ],
)
async def test_http_failures_are_actionable_and_never_echo_response_body(code, label):
    result = await probe(
        httpx.Response(
            code,
            text="SENSITIVE test-secret",
            headers={"Location": "https://another.example/SENSITIVE"},
        )
    )
    assert result["state"] == "error" and result["http_status"] == code
    assert result["label"] == label and result["hint"]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="<html>SENSITIVE</html>"),
        httpx.Response(200, json=["SENSITIVE"]),
        httpx.Response(200, json={"message": "SENSITIVE"}),
        httpx.Response(
            200,
            json={
                "bank_id": "other-bank",
                "total_nodes": 1,
                "nodes_by_fact_type": {},
            },
        ),
        httpx.Response(204),
    ],
)
async def test_successful_http_status_requires_a_valid_stats_response(response):
    result = await probe(response)
    assert result["state"] == "error" and result["label"] == "响应内容异常"
    assert result["http_status"] == response.status_code


@pytest.mark.parametrize(
    "error,cause,label",
    [
        (httpx.ConnectTimeout, None, "连接超时"),
        (httpx.ReadTimeout, None, "响应超时"),
        (httpx.WriteTimeout, None, "发送超时"),
        (httpx.PoolTimeout, None, "本地连接繁忙"),
        (httpx.RemoteProtocolError, None, "协议异常"),
        (httpx.ConnectError, None, "无法建立连接"),
        (httpx.ConnectError, socket.gaierror("SENSITIVE"), "域名解析失败"),
        (httpx.ConnectError, ssl.SSLError("SENSITIVE"), "TLS 校验失败"),
        (httpx.ConnectError, ConnectionRefusedError("SENSITIVE"), "连接被拒绝"),
    ],
)
async def test_network_failures_use_typed_causes_without_echoing_exceptions(
    error, cause, label
):
    exception = error("SENSITIVE test-secret")
    exception.__cause__ = cause
    result = await probe(error=exception)
    assert result["state"] == "error" and result["http_status"] is None
    assert result["label"] == label


async def test_overall_deadline_is_reported_without_claiming_a_network_cause():
    client = HindsightClient("https://memory.example", "test-secret")
    client.request = AsyncMock(side_effect=TimeoutError)
    try:
        result = await client.diagnose("current-bank")
        assert result["label"] == "检测超时" and result["http_status"] is None
    finally:
        await client.close()
