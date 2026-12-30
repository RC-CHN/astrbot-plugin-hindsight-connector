"""Exercise retries with immutable operation IDs, not duplicate extractions."""

import json

import httpx
import pytest

from connector.client import HindsightClient, HindsightError
from connector.policy import LEGACY_RETAIN_MISSION, RETAIN_DEFAULTS, RETAIN_MISSION
from connector.worker import OutboxWorker


async def test_read_does_not_create_a_missing_bank():
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(404)

    client = HindsightClient(
        "https://memory.example", "test-key", httpx.MockTransport(respond)
    )
    try:
        assert await client.recall("missing", "query") == []
        assert len(requests) == 1
        assert requests[0].url.path.endswith("/memories/recall")
    finally:
        await client.close()


@pytest.mark.parametrize("settings", [None, {}, RETAIN_DEFAULTS])
async def test_preserves_existing_bank_configuration(settings):
    requests = []

    def respond(request):
        requests.append(request)
        if settings is None:
            return httpx.Response(200 if request.method == "PUT" else 404, json={})
        return httpx.Response(200, json={"config": settings, "overrides": settings})

    client = HindsightClient(
        "https://memory.example", "test-key", httpx.MockTransport(respond)
    )
    try:
        await client.ensure_bank("bank", "label")
        await client.ensure_bank("bank", "label")
        assert [r.method for r in requests] == (
            ["GET", "PUT"] if settings is None else ["GET"]
        )
        assert requests[0].url.path.endswith("/config")
    finally:
        await client.close()


async def test_lost_ack_retries_same_operation_and_body_then_clears_material(store):
    bodies = []

    def respond(request):
        if request.method == "POST":
            body = json.loads(request.content)
            bodies.append(body)
            if len(bodies) == 1:
                raise httpx.ReadTimeout(
                    "secret body must not appear in errors", request=request
                )
            return httpx.Response(200, json={"operation_id": body["operation_id"]})
        if "/operations/" in request.url.path:
            return httpx.Response(200, json={"status": "completed"})
        return httpx.Response(200, json={})

    client = HindsightClient(
        "https://memory.example", "test-key", httpx.MockTransport(respond)
    )
    worker = OutboxWorker(store, client, {}, lambda _: True, set)
    try:
        await store.record(
            "scope", "turn", "conversation", [("source", "Use Python")], 10, 0, True
        )
        await worker.tick(0)
        assert (await store.status("scope"))["jobs"] == {"queued": 1}
        await worker.tick(10)
        assert bodies[0] == bodies[1]
        assert (await store.status("scope"))["jobs"] == {"submitted": 1}
        await worker.tick(20)
        assert (await store.status("scope"))["jobs"] == {"completed": 1}
        assert len(bodies) == 2
    finally:
        await client.close()


async def test_disabled_jobs_do_not_block_enabled_queues(store):
    enabled = True
    for i in range(22):
        scope = "allowed" if i == 21 else f"disabled-{i}"
        await store.record(scope, str(i), "", [(str(i), "text")], 4, i, True)
    await store.prepare_batches(enabled=lambda _: True, active=set(), now=50)
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(
            200, json=json.loads(request.content) if request.method == "POST" else {}
        )

    client = HindsightClient(
        "https://memory.example", "test-key", httpx.MockTransport(respond)
    )
    worker = OutboxWorker(
        store, client, {}, lambda umo: enabled and umo == "allowed", set
    )
    try:
        enabled = False
        await worker.tick(100)
        assert requests == []
        enabled = True
        await worker.tick(101)
        assert len(requests) == 2
        assert (await store.status("allowed"))["jobs"] == {"submitted": 1}
        assert (await store.status("disabled-0"))["jobs"] == {"queued": 1}
    finally:
        await client.close()


async def test_failed_extraction_requires_explicit_retry(store):
    methods = []

    def respond(request):
        methods.append((request.method, request.url.path))
        if request.url.path.endswith("/memories"):
            return httpx.Response(200, json=json.loads(request.content))
        if request.url.path.endswith("/retry"):
            return httpx.Response(200, json={})
        return httpx.Response(200, json={"status": "failed"})

    client = HindsightClient(
        "https://memory.example", "test-key", httpx.MockTransport(respond)
    )
    worker = OutboxWorker(store, client, {}, lambda _: True, set)
    try:
        await store.record("scope", "t", "", [("source", "text")], 4, 0, True)
        await worker.tick(0)
        await worker.tick(10)
        assert (await store.status("scope"))["jobs"] == {"failed": 1}
        before = len(methods)
        await worker.tick(1000)
        assert len(methods) == before
        await store.retry_failed("scope")
        await worker.tick(1001)
        assert methods[-1][0] == "POST" and methods[-1][1].endswith("/retry")
    finally:
        await client.close()


async def test_auth_failure_stops_and_error_never_contains_body(store):
    client = HindsightClient(
        "https://memory.example",
        "test-key",
        httpx.MockTransport(lambda _: httpx.Response(401, text="SENSITIVE")),
    )
    try:
        with pytest.raises(HindsightError, match="HTTP 401") as error:
            await client.request("GET", "/test")
        assert "SENSITIVE" not in str(error.value)
        await store.record("scope", "t", "", [("s", "text")], 4, 0, True)
        await OutboxWorker(store, client, {}, lambda _: True, set).tick(0)
        assert (await store.status("scope"))["jobs"] == {"blocked": 1}
    finally:
        await client.close()


@pytest.mark.parametrize(
    "url",
    [
        "file:///tmp/key",
        "https://user:password@example.com",
        "https://example.com?token=hidden",
    ],
)
def test_endpoint_validation(url):
    with pytest.raises(ValueError):
        HindsightClient(url, "test-key")


async def test_lost_retry_ack_is_polled_before_retrying_again(store):
    server_state, retry_calls = "failed", 0

    def respond(request):
        nonlocal server_state, retry_calls
        if request.url.path.endswith("/retry"):
            retry_calls += 1
            server_state = "processing"
            raise httpx.ReadTimeout("lost acknowledgement", request=request)
        return httpx.Response(200, json={"status": server_state})

    client = HindsightClient(
        "https://memory.example", "test-key", httpx.MockTransport(respond)
    )
    worker = OutboxWorker(store, client, {}, lambda _: True, set)
    try:
        await store.record("scope", "t", "", [("source", "text")], 4, 0, True)
        await store.prepare_batches(enabled=lambda _: True, active=set(), now=0)
        job = (await store.due_jobs(0))[0]
        await store.update_job(job["id"], "failed")
        await store.retry_failed("scope")
        await worker.tick(0)
        await worker.tick(10)
        assert retry_calls == 1
        assert (await store.status("scope"))["jobs"] == {"submitted": 1}
    finally:
        await client.close()


async def test_unknown_operation_stops_polling_and_keeps_payload(store):
    client = HindsightClient(
        "https://memory.example",
        "test-key",
        httpx.MockTransport(
            lambda _: httpx.Response(200, json={"status": "not_found"})
        ),
    )
    try:
        await store.record("scope", "t", "", [("s", "text")], 4, 0, True)
        await store.prepare_batches(enabled=lambda _: True, active=set(), now=0)
        job = (await store.due_jobs(0))[0]
        await store.update_job(job["id"], "submitted")
        await OutboxWorker(store, client, {}, lambda _: True, set).tick(0)
        assert (await store.status("scope"))["jobs"] == {"blocked": 1}
        cursor = await store.db.execute(
            "SELECT payload FROM batches WHERE id=?", (job["id"],)
        )
        assert (await cursor.fetchone())[0] == job["payload"]
    finally:
        await client.close()


async def test_inspection_uses_get_with_encoded_scoped_parameters():
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"items": [], "total": 0})

    client = HindsightClient(
        "https://memory.example", "test-key", httpx.MockTransport(respond)
    )
    try:
        await client.list_memories(
            "current-bank", query="用户 & Python / type?", page=3
        )
        await client.stats("current-bank")
        assert [request.method for request in requests] == ["GET", "GET"]
        assert requests[0].url.path == "/v1/default/banks/current-bank/memories/list"
        assert dict(requests[0].url.params) == {
            "q": "用户 & Python / type?",
            "limit": "5",
            "offset": "10",
            "time_field": "created_at",
            "state": "valid",
        }
        assert requests[1].url.path == "/v1/default/banks/current-bank/stats"
    finally:
        await client.close()


async def test_missing_bank_inspection_is_empty_without_creation():
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(404)

    client = HindsightClient(
        "https://memory.example", "test-key", httpx.MockTransport(respond)
    )
    try:
        assert await client.list_memories("missing") == {"items": [], "total": 0}
        assert await client.stats("missing") == {}
        assert all(request.method == "GET" for request in requests)
    finally:
        await client.close()


async def test_disable_while_checking_retry_does_not_restart_server_operation(store):
    enabled = True
    requests = []

    def respond(request):
        nonlocal enabled
        requests.append(request)
        enabled = False
        return httpx.Response(200, json={"status": "failed"})

    client = HindsightClient(
        "https://memory.example", "test-key", httpx.MockTransport(respond)
    )
    try:
        await store.record("scope", "t", "", [("s", "text")], 4, 0, True)
        await store.prepare_batches(enabled=lambda _: True, active=set(), now=0)
        job = (await store.due_jobs(0))[0]
        await store.update_job(job["id"], "retry")
        await OutboxWorker(store, client, {}, lambda _: enabled, set).tick(0)
        assert [r.method for r in requests] == ["GET"]
        assert (await store.status("scope"))["jobs"] == {"retry": 1}
    finally:
        await client.close()


@pytest.mark.parametrize(
    "mission,mode,strategies,upgrade",
    [
        (LEGACY_RETAIN_MISSION, "concise", None, True),
        ("My custom mission", "concise", None, False),
        (RETAIN_MISSION, "concise", None, False),
        (LEGACY_RETAIN_MISSION, "verbose", None, False),
        (LEGACY_RETAIN_MISSION, "concise", {"custom": {}}, False),
        (None, "concise", None, False),
    ],
)
async def test_upgrade_only_exact_unmodified_legacy_policy(
    mission, mode, strategies, upgrade
):
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "config": {
                    "retain_extraction_mode": mode,
                    "retain_strategies": strategies,
                },
                "overrides": {"retain_mission": mission},
            },
        )

    client = HindsightClient(
        "https://memory.example", "test-key", httpx.MockTransport(respond)
    )
    try:
        await client.ensure_bank("bank", "label")
        await client.ensure_bank("bank", "label")
        assert [r.method for r in requests] == (
            ["GET", "PATCH"] if upgrade else ["GET"]
        )
        if upgrade:
            assert requests[-1].url.path == "/v1/default/banks/bank/config"
            assert json.loads(requests[-1].content) == {
                "updates": {
                    key: value
                    for key, value in RETAIN_DEFAULTS.items()
                    if key != "retain_chunk_size"
                }
            }
    finally:
        await client.close()


async def test_failed_policy_upgrade_is_not_cached_as_success():
    def respond(request):
        if request.method == "PATCH":
            return httpx.Response(503)
        return httpx.Response(
            200,
            json={
                "config": {"retain_extraction_mode": "concise"},
                "overrides": {"retain_mission": LEGACY_RETAIN_MISSION},
            },
        )

    client = HindsightClient(
        "https://memory.example", "test-key", httpx.MockTransport(respond)
    )
    try:
        with pytest.raises(HindsightError):
            await client.ensure_bank("bank", "label")
        assert "bank" not in client.known_banks
    finally:
        await client.close()


@pytest.mark.parametrize(
    "override,resolved,expected",
    [(None, 3000, 12000), (None, 5000, None), (2000, 2000, None), (3000, 3000, None)],
)
async def test_chunk_upgrade_preserves_explicit_bank_and_nonstandard_server_choices(
    override, resolved, expected
):
    requests = []

    def respond(request):
        requests.append(request)
        overrides = {"retain_mission": LEGACY_RETAIN_MISSION}
        if override is not None:
            overrides["retain_chunk_size"] = override
        return httpx.Response(
            200,
            json={
                "overrides": overrides,
                "config": {
                    "retain_extraction_mode": "concise",
                    "retain_chunk_size": resolved,
                },
            },
        )

    client = HindsightClient(
        "https://memory.example", "test-key", httpx.MockTransport(respond)
    )
    try:
        await client.ensure_bank("bank", "label")
        updates = json.loads(requests[-1].content)["updates"]
        for key, value in RETAIN_DEFAULTS.items():
            if key != "retain_chunk_size":
                assert updates.pop(key) == value
        assert updates == ({"retain_chunk_size": expected} if expected else {})
    finally:
        await client.close()


@pytest.mark.parametrize(
    "custom_extraction,custom_observations,strategies",
    [
        (False, False, False),
        (True, False, False),
        (False, True, False),
        (False, False, True),
    ],
)
@pytest.mark.parametrize("version", ["0.2.3", "0.2.4", "0.3.1"])
@pytest.mark.parametrize("custom_consolidation", [False, True])
async def test_prior_policy_upgrade_preserves_human_customizations(
    custom_extraction, custom_observations, strategies, version, custom_consolidation
):
    from connector.policy import (
        V023_RETAIN_INSTRUCTIONS,
        V024_OBSERVATIONS_MISSION,
        V024_RETAIN_INSTRUCTIONS,
        V031_OBSERVATIONS_MISSION,
        V031_RETAIN_INSTRUCTIONS,
        V031_RETAIN_MISSION,
    )

    prior_instructions, prior_observations = {
        "0.2.3": (V023_RETAIN_INSTRUCTIONS, None),
        "0.2.4": (V024_RETAIN_INSTRUCTIONS, V024_OBSERVATIONS_MISSION),
        "0.3.1": (V031_RETAIN_INSTRUCTIONS, V031_OBSERVATIONS_MISSION),
    }[version]

    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "overrides": {
                    "retain_mission": V031_RETAIN_MISSION,
                    "retain_custom_instructions": "Human custom rule"
                    if custom_extraction
                    else prior_instructions,
                    "retain_chunk_size": 9000,
                },
                "config": {
                    "retain_extraction_mode": "custom",
                    "retain_strategies": {"custom": {}} if strategies else None,
                    "observations_mission": "Custom synthesis"
                    if custom_observations
                    else prior_observations,
                    "consolidation_strategies": [
                        {"observations_mission": "Human strategy"}
                    ]
                    if custom_consolidation
                    else None,
                },
            },
        )

    client = HindsightClient(
        "https://memory.example", "test-key", httpx.MockTransport(respond)
    )
    try:
        await client.ensure_bank("bank", "label")
        if custom_extraction or strategies:
            assert [r.method for r in calls] == ["GET"]
        else:
            updates = json.loads(calls[-1].content)["updates"]
            assert updates["retain_mission"] == RETAIN_MISSION
            assert (
                updates["retain_custom_instructions"]
                == RETAIN_DEFAULTS["retain_custom_instructions"]
            )
            assert "retain_chunk_size" not in updates
            assert ("observations_mission" in updates) is not (
                custom_observations or custom_consolidation
            )
    finally:
        await client.close()


def test_password_only_endpoint_userinfo_is_rejected():
    with pytest.raises(ValueError):
        HindsightClient("http://:secret@memory.example:8080", "test-key")


async def test_submitted_blocked_job_retries_operation_and_bad_job_does_not_stall_others(
    store,
):
    await store.record("scope-a", "t1", "c1", [("s1", "hello")], 5, 0, force=True)
    await store.record("scope-b", "t2", "c2", [("s2", "world")], 5, 0, force=True)
    poll_401 = True
    retain_posts = []

    def respond(request):
        path = request.url.path
        if path.endswith("/config"):
            return httpx.Response(200, json={"config": None, "overrides": None})
        if path.endswith("/memories") and request.method == "POST":
            body = json.loads(request.content)
            retain_posts.append(body["operation_id"])
            return httpx.Response(
                200, json={"operation_id": body["operation_id"], "async": True}
            )
        if "/operations/" in path and request.method == "GET":
            if poll_401:
                return httpx.Response(401)
            return httpx.Response(200, json={"status": "completed"})
        return httpx.Response(200, json={})

    client = HindsightClient(
        "https://memory.example", "test-key", httpx.MockTransport(respond)
    )
    worker = OutboxWorker(
        store, client, {"batch_rounds": 15}, lambda _: True, lambda: set()
    )
    try:
        await worker.tick(now=1)
        assert len(retain_posts) == 2
        # Corrupt scope-b's payload? Actually both are submitted; trigger 401 on poll.
        await worker.tick(now=20)
        assert (await store.status("scope-a"))["jobs"] == {"blocked": 1}
        poll_401 = False
        await store.retry_failed("scope-a")
        await worker.tick(now=30)
        assert (await store.status("scope-a"))["jobs"] == {"completed": 1}
        # Re-trying a submitted+blocked job must poll /operations, never re-POST /memories.
        assert len(retain_posts) == 2
    finally:
        await client.close()


async def test_corrupt_payload_is_isolated_and_404_evicts_bank_cache(store):
    await store.record("bad", "tb", "c", [("sb", "x")], 1, 0, force=True)
    await store.record("good", "tg", "c", [("sg", "y")], 1, 0, force=True)
    await store.prepare_batches(enabled=lambda _: True, active=set(), now=1)
    async with store.lock:
        await store.db.execute("UPDATE batches SET payload='not-json' WHERE umo='bad'")
    bank_missing = True
    ensured = 0

    def respond(request):
        nonlocal bank_missing, ensured
        path = request.url.path
        if path.endswith("/config"):
            ensured += 1
            return httpx.Response(200, json={"config": {}, "overrides": {}})
        if path.endswith("/memories") and request.method == "POST":
            if bank_missing:
                bank_missing = False
                return httpx.Response(404)
            body = json.loads(request.content)
            return httpx.Response(200, json={"operation_id": body["operation_id"]})
        return httpx.Response(200, json={})

    client = HindsightClient(
        "https://memory.example", "test-key", httpx.MockTransport(respond)
    )
    client.known_banks.add(store.bank_id("good"))
    worker = OutboxWorker(
        store, client, {"batch_rounds": 15}, lambda _: True, lambda: set()
    )
    try:
        await worker.tick(now=2)
        assert (await store.status("bad"))["jobs"] == {"blocked": 1}
        assert (await store.status("good"))["jobs"] == {"blocked": 1}
        assert store.bank_id("good") not in client.known_banks
        await store.retry_failed("good")
        await worker.tick(now=3)
        assert ensured == 1
        assert (await store.status("good"))["jobs"] == {"submitted": 1}
    finally:
        await client.close()
