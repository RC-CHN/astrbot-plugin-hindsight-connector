"""Small HTTP client for Hindsight's existing API."""

from urllib.parse import quote, urlsplit

import httpx

RETAIN_MISSION = (
    "Extract explicit preferences, relationships, project states, decisions and agreements "
    "from the supplied conversation. Preserve speaker attribution. Distinguish user statements, "
    "assistant suggestions and confirmed decisions. Assistant claims are reports, not independent "
    "proof of tool execution. Ignore greetings, control instructions and repeated statements. "
    "Do not invent facts or reconstruct omitted code, logs or tool results."
)


class HindsightError(Exception):
    """Sanitized HTTP failure that never includes keys or conversation bodies."""

    def __init__(self, status: int = 0):
        self.status = status
        super().__init__(
            f"Hindsight HTTP {status}" if status else "Hindsight transport error"
        )


class HindsightClient:
    """Use an explicit endpoint without forwarding secrets through redirects."""

    def __init__(self, base_url: str, api_key: str, transport=None):
        url = urlsplit(base_url)
        if (
            url.scheme not in {"http", "https"}
            or not url.netloc
            or url.username
            or url.query
            or url.fragment
        ):
            raise ValueError(
                "Use an HTTP(S) Hindsight origin without credentials, query or fragment"
            )
        self.http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=httpx.Timeout(15, connect=3),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )
        self.known_banks: set[str] = set()

    async def request(self, method: str, path: str, body=None, *, params=None):
        """Send a request and return JSON without exposing response bodies in errors.

        Args:
            method: HTTP method.
            path: Relative API path.
            body: Optional JSON request body.
            params: Optional query parameters, encoded by the HTTP client.

        Returns:
            Parsed response JSON or an empty dictionary for empty responses.

        Raises:
            HindsightError: On transport, HTTP or invalid JSON failures.
        """
        try:
            response = await self.http.request(method, path, json=body, params=params)
        except httpx.HTTPError:
            raise HindsightError() from None
        if not 200 <= response.status_code < 300:
            raise HindsightError(response.status_code)
        try:
            result = response.json() if response.content else {}
            if not isinstance(result, dict):
                raise ValueError("Expected a JSON object")
            return result
        except ValueError:
            raise HindsightError(response.status_code) from None

    async def ensure_bank(self, bank_id: str, label: str):
        """Create a missing bank once, preserving existing bank settings.

        Args:
            bank_id: Plugin-derived isolated bank identifier.
            label: Human-readable source label.
        """
        if bank_id in self.known_banks:
            return
        path = f"/v1/default/banks/{quote(bank_id, safe='')}"
        try:
            await self.request("GET", path + "/config")
        except HindsightError as exc:
            if exc.status != 404:
                raise
            await self.request(
                "PUT",
                path,
                {
                    "name": label,
                    "retain_mission": RETAIN_MISSION,
                    "retain_extraction_mode": "concise",
                    "enable_observations": True,
                },
            )
        self.known_banks.add(bank_id)

    async def recall(self, bank_id: str, query: str, max_tokens: int = 1200):
        """Recall existing memories without creating banks on read.

        Args:
            bank_id: Current UMO's bank.
            query: Bounded current input.
            max_tokens: Server-side result budget.

        Returns:
            Recall results, or an empty list for a bank not created yet.
        """
        try:
            data = await self.request(
                "POST",
                f"/v1/default/banks/{quote(bank_id, safe='')}/memories/recall",
                {"query": query, "budget": "low", "max_tokens": max_tokens},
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

    async def list_memories(self, bank_id: str, *, query: str = "", page: int = 1):
        """Read a bounded page without running semantic recall or creating a bank.

        Args:
            bank_id: Current UMO's derived bank identity.
            query: Optional literal text search.
            page: One-based page number, with five results per page.

        Returns:
            The memory page, or an empty page when the bank does not exist.
        """
        params = {
            "limit": 5,
            "offset": (page - 1) * 5,
            "time_field": "created_at",
            "state": "valid",
        }
        if query:
            params["q"] = query
        try:
            return await self.request(
                "GET",
                f"/v1/default/banks/{quote(bank_id, safe='')}/memories/list",
                params=params,
            )
        except HindsightError as exc:
            if exc.status == 404:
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
                return {}
            raise
