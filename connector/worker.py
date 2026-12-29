"""Bounded, retryable outbox processing without extra model calls."""

import json
import time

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
        now = time.time() if now is None else now
        await self.store.prepare_batches(
            enabled=self.enabled,
            active=self.active(),
            now=now,
            rounds=int(self.config.get("batch_rounds", 15)),
            idle_seconds=float(self.config.get("idle_minutes", 15)) * 60,
            chars=int(self.config.get("batch_chars", 6000)),
        )
        if self.client is None:
            return
        processed = 0
        for job in await self.store.due_jobs(now):
            if not self.enabled(job["umo"]):
                continue
            if processed >= 20:
                break
            processed += 1
            state, job_id = job["state"], job["id"]
            path = f"/v1/default/banks/{job['bank_id']}"
            try:
                if state == "queued":
                    await self.client.ensure_bank(
                        job["bank_id"], f"AstrBot · {job['umo']}"
                    )
                    if not self.enabled(job["umo"]):
                        continue
                    # A timeout must retry the exact persisted body and operation UUID.
                    result = await self.client.request(
                        "POST", path + "/memories", json.loads(job["payload"])
                    )
                    if result.get("operation_id") != job_id:
                        await self.store.update_job(
                            job_id, "blocked", error="Unexpected operation identity"
                        )
                        continue
                    await self.store.update_job(
                        job_id, "submitted", next_attempt=now + 10
                    )
                elif state == "retry":
                    # A retry acknowledgement can also be lost. Check first so
                    # the same administrator request cannot restart a running job.
                    result = await self.client.request(
                        "GET", path + f"/operations/{job_id}"
                    )
                    status = result.get("status")
                    if status == "failed":
                        if not self.enabled(job["umo"]):
                            continue
                        await self.client.request(
                            "POST", path + f"/operations/{job_id}/retry"
                        )
                        await self.store.update_job(
                            job_id, "submitted", next_attempt=now + 10
                        )
                    elif status == "completed":
                        await self.store.update_job(job_id, "completed")
                    elif status in {"pending", "processing"}:
                        await self.store.update_job(
                            job_id, "submitted", next_attempt=now + 10
                        )
                    else:
                        await self.store.update_job(
                            job_id, "blocked", error="Operation cannot be retried"
                        )
                else:
                    result = await self.client.request(
                        "GET", path + f"/operations/{job_id}"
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
                            job_id, "submitted", next_attempt=now + 30
                        )
                    else:
                        await self.store.update_job(
                            job_id, "blocked", error="Operation status is unavailable"
                        )
            except HindsightError as exc:
                attempts = job["attempts"] + 1
                transient = exc.status in {0, 408, 429} or exc.status >= 500
                if not transient or attempts >= 5:
                    # A status polling outage does not justify re-submitting a retain.
                    failed_state = (
                        "submitted" if state == "submitted" and transient else "blocked"
                    )
                    await self.store.update_job(
                        job_id,
                        failed_state,
                        attempts=attempts,
                        next_attempt=now + 300,
                        error=str(exc),
                    )
                else:
                    await self.store.update_job(
                        job_id,
                        state,
                        attempts=attempts,
                        next_attempt=now + min(300, 5 * 2**attempts),
                        error=str(exc),
                    )
