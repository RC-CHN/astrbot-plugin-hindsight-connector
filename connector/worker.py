"""Bounded, retryable outbox processing without extra model calls."""

import json
import time
from urllib.parse import quote

from .client import HindsightError


class OutboxWorker:
    """Submit retained increments and follow their asynchronous operations."""

    def __init__(self, store, client, config, enabled, active):
        self.store = store
        self.client = client
        self.config = config
        self.enabled = enabled
        self.active = active

    async def tick(self, now: float | None = None):
        """Process one bounded queue pass.

        Args:
            now: Optional test clock in epoch seconds.
        """
        clock = (lambda: time.time()) if now is None else (lambda: now)
        tick_now = clock()
        await self.store.prepare_batches(
            enabled=self.enabled,
            active=self.active(),
            now=tick_now,
            rounds=int(self.config.get("batch_rounds", 15)),
            idle_seconds=float(self.config.get("idle_minutes", 15)) * 60,
            chars=int(self.config.get("batch_chars", 6000)),
        )
        if self.client is None:
            return
        for job in await self.store.due_jobs(tick_now, enabled=self.enabled, limit=20):
            if not self.enabled(job["umo"]):
                continue
            state, job_id = job["state"], job["id"]
            bank_seg = quote(job["bank_id"], safe="")
            job_seg = quote(job_id, safe="")
            path = f"/v1/default/banks/{bank_seg}"
            try:
                if state == "queued":
                    payload = json.loads(job["payload"])
                    if not isinstance(payload, dict):
                        raise ValueError("Invalid batch payload")
                    await self.client.ensure_bank(
                        job["bank_id"], f"AstrBot · {job['umo']}"
                    )
                    if not self.enabled(job["umo"]):
                        continue
                    # A timeout must retry the exact persisted body and operation UUID.
                    result = await self.client.request(
                        "POST", path + "/memories", payload
                    )
                    if result.get("operation_id") != job_id:
                        await self.store.update_job(
                            job_id, "blocked", error="Unexpected operation identity"
                        )
                        continue
                    await self.store.update_job(
                        job_id, "submitted", next_attempt=clock() + 10
                    )
                elif state == "retry":
                    # A retry acknowledgement can also be lost. Check first so
                    # the same administrator request cannot restart a running job.
                    result = await self.client.request(
                        "GET", path + f"/operations/{job_seg}"
                    )
                    status = result.get("status")
                    if status == "failed":
                        if not self.enabled(job["umo"]):
                            continue
                        await self.client.request(
                            "POST", path + f"/operations/{job_seg}/retry"
                        )
                        await self.store.update_job(
                            job_id, "submitted", next_attempt=clock() + 10
                        )
                    elif status == "completed":
                        await self.store.update_job(job_id, "completed")
                    elif status in {"pending", "processing"}:
                        await self.store.update_job(
                            job_id, "submitted", next_attempt=clock() + 10
                        )
                    else:
                        await self.store.update_job(
                            job_id, "blocked", error="Operation cannot be retried"
                        )
                else:
                    result = await self.client.request(
                        "GET", path + f"/operations/{job_seg}"
                    )
                    status = result.get("status")
                    if status == "completed":
                        await self.store.update_job(job_id, "completed")
                    elif status in {"failed", "cancelled"}:
                        await self.store.update_job(
                            job_id, "failed", error=f"Server operation {status}"
                        )
                    elif status in {"pending", "processing"}:
                        await self.store.update_job(
                            job_id, "submitted", next_attempt=clock() + 30
                        )
                    else:
                        await self.store.update_job(
                            job_id, "blocked", error="Operation status is unavailable"
                        )
            except HindsightError as exc:
                if state == "queued" and exc.status == 404:
                    self.client.known_banks.discard(job["bank_id"])
                attempts = job["attempts"] + 1
                transient = exc.status in {0, 408, 429} or exc.status >= 500
                current_now = clock()
                if not transient or attempts >= 5:
                    # A status polling outage does not justify re-submitting a retain.
                    failed_state = (
                        "submitted" if state == "submitted" and transient else "blocked"
                    )
                    await self.store.update_job(
                        job_id,
                        failed_state,
                        attempts=attempts,
                        next_attempt=current_now + 300,
                        error=str(exc),
                    )
                else:
                    await self.store.update_job(
                        job_id,
                        state,
                        attempts=attempts,
                        next_attempt=current_now + min(300, 5 * 2**attempts),
                        error=str(exc),
                    )
            except Exception as exc:
                # Isolate malformed payloads or unexpected response shapes so one
                # bad job cannot stall every other session in the outbox.
                await self.store.update_job(
                    job_id,
                    "blocked",
                    attempts=job["attempts"] + 1,
                    next_attempt=clock() + 300,
                    error=f"Local outbox error ({type(exc).__name__})",
                )
