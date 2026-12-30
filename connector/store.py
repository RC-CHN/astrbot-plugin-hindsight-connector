"""SQLite outbox with immutable batches and persistent source deduplication."""

import asyncio
import hashlib
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiosqlite


class MemoryStore:
    """Keep unsent material and job identities across plugin restarts."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = asyncio.Lock()
        self.db: aiosqlite.Connection | None = None
        self.instance_id = ""

    async def open(self):
        """Open the protected database and create the initial schema."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.parent.chmod(0o700)
        self.db = await aiosqlite.connect(self.path, isolation_level=None)
        self.path.chmod(0o600)
        self.db.row_factory = aiosqlite.Row
        await self.db.executescript("""
            PRAGMA busy_timeout=5000;
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS summary_scopes (
                origin TEXT NOT NULL, umo TEXT NOT NULL, PRIMARY KEY (origin, umo)
            );
            CREATE TABLE IF NOT EXISTS summary_rebuilds (
                origin TEXT NOT NULL, umo TEXT NOT NULL, previous_operation TEXT,
                PRIMARY KEY (origin, umo)
            );
            CREATE TABLE IF NOT EXISTS scopes (
                umo TEXT PRIMARY KEY, last_activity REAL NOT NULL, force_flush INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS sources (
                umo TEXT NOT NULL, source_id TEXT NOT NULL, PRIMARY KEY (umo, source_id)
            );
            CREATE TABLE IF NOT EXISTS turns (
                id TEXT PRIMARY KEY, umo TEXT NOT NULL, conversation_id TEXT NOT NULL,
                created REAL NOT NULL, content TEXT NOT NULL, chars INTEGER NOT NULL,
                raw_chars INTEGER NOT NULL, batch_id TEXT,
                round_count INTEGER NOT NULL DEFAULT 1,
                source_meta TEXT NOT NULL DEFAULT '{}'
            );
            CREATE INDEX IF NOT EXISTS pending_turns ON turns (umo, batch_id, created);
            CREATE INDEX IF NOT EXISTS turns_batch_id ON turns (batch_id);
            CREATE TABLE IF NOT EXISTS batches (
                id TEXT PRIMARY KEY, umo TEXT NOT NULL, bank_id TEXT NOT NULL, payload TEXT,
                state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt REAL NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '',
                created REAL NOT NULL, submitted INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS batches_due ON batches (state, next_attempt, created);
            CREATE INDEX IF NOT EXISTS batches_umo_created ON batches (umo, created DESC);
        """)
        columns = await self.db.execute("PRAGMA table_info(turns)")
        existing = {row["name"] for row in await columns.fetchall()}
        for column, definition in (
            ("round_count", "INTEGER NOT NULL DEFAULT 1"),
            ("source_meta", "TEXT NOT NULL DEFAULT '{}'"),
        ):
            if column not in existing:
                # Preserve legacy round counts without inventing source times.
                await self.db.execute(
                    f"ALTER TABLE turns ADD COLUMN {column} {definition}"
                )
        batch_columns = await self.db.execute("PRAGMA table_info(batches)")
        existing_batch_cols = {row["name"] for row in await batch_columns.fetchall()}
        if "submitted" not in existing_batch_cols:
            await self.db.execute("BEGIN IMMEDIATE")
            try:
                await self.db.execute(
                    "ALTER TABLE batches ADD COLUMN submitted INTEGER NOT NULL DEFAULT 0"
                )
                await self.db.execute(
                    "UPDATE batches SET submitted=1 WHERE state IN ('submitted', 'failed', 'retry', 'completed')"
                )
                await self.db.commit()
            except BaseException:
                await self.db.rollback()
                raise
        await self.db.execute(
            "INSERT OR IGNORE INTO settings VALUES ('instance_id', ?)",
            (uuid.uuid4().hex[:12],),
        )
        cursor = await self.db.execute(
            "SELECT value FROM settings WHERE key='instance_id'"
        )
        self.instance_id = (await cursor.fetchone())[0]

    def bank_id(self, umo: str) -> str:
        """Derive a stable bank ID from the persisted instance and exact UMO.

        Args:
            umo: AstrBot's final unified message origin.

        Returns:
            An isolated bank name safe for URL path segments.
        """
        return f"astrbot_{self.instance_id}_{hashlib.sha256(umo.encode()).hexdigest()[:32]}"

    async def record(
        self,
        umo: str,
        turn_id: str,
        conversation_id: str,
        material: list[tuple[str, str]],
        raw_chars: int,
        now: float,
        force: bool = False,
        *,
        allowed=None,
        round_count: int = 1,
        source_metadata: dict[str, str] | None = None,
    ) -> bool:
        """Atomically capture only unseen sources from a completed turn.

        Args:
            umo: Exact current session scope.
            turn_id: Stable platform event identity.
            conversation_id: Source conversation, not a memory isolation key.
            material: Source IDs and compact text blocks.
            raw_chars: Eligible source characters before compaction.
            now: Completion timestamp in UTC epoch seconds.
            force: Whether to flush after this completed turn.
            allowed: Optional live guard, rechecked before committing a turn.
            round_count: Observed new user message boundaries in this increment.
            source_metadata: Platform message identity, time and capture start.

        Returns:
            Whether any new material was recorded.
        """
        async with self.lock:
            if allowed is not None and not allowed():
                return False
            await self.db.execute("BEGIN IMMEDIATE")
            try:
                cursor = await self.db.execute(
                    "SELECT 1 FROM turns WHERE id=?", (turn_id,)
                )
                if await cursor.fetchone():
                    await self.db.rollback()
                    return False
                texts = []
                for source_id, text in material:
                    cursor = await self.db.execute(
                        "INSERT OR IGNORE INTO sources VALUES (?, ?)",
                        (umo, source_id),
                    )
                    if cursor.rowcount and text.strip():
                        texts.append(text)
                content = "\n\n".join(texts)
                await self.db.execute(
                    "INSERT INTO turns (id, umo, conversation_id, created, content, chars, raw_chars, batch_id, round_count, source_meta) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)",
                    (
                        turn_id,
                        umo,
                        conversation_id,
                        now,
                        content,
                        len(content),
                        raw_chars,
                        max(0, int(round_count)),
                        json.dumps(source_metadata or {}, ensure_ascii=False),
                    ),
                )
                await self.db.execute(
                    "INSERT INTO scopes VALUES (?, ?, ?) ON CONFLICT(umo) DO UPDATE SET "
                    "last_activity=excluded.last_activity, force_flush=MAX(force_flush, excluded.force_flush)",
                    (umo, now, int(force)),
                )
                if allowed is not None and not allowed():
                    await self.db.rollback()
                    return False
                await self.db.commit()
                return bool(content)
            except BaseException:
                await self.db.rollback()
                raise

    async def force_flush(self, umo: str):
        """Mark existing material for immediate batching.

        Args:
            umo: Exact session selected by the plugin, never by an LLM argument.
        """
        async with self.lock:
            await self.db.execute("UPDATE scopes SET force_flush=1 WHERE umo=?", (umo,))

    async def resume_scope(self, umo: str, now: float):
        """Restart idle timing while preserving every existing buffer and job.

        Args:
            umo: Scope explicitly re-enabled by an administrator.
            now: Current epoch seconds.
        """
        async with self.lock:
            await self.db.execute(
                "UPDATE scopes SET last_activity=? WHERE umo=?", (now, umo)
            )

    async def prepare_batches(
        self,
        *,
        enabled,
        active: set[str],
        now: float,
        rounds: int = 15,
        idle_seconds: float = 1800,
        chars: int = 6000,
        max_batch_chars: int = 12000,
    ):
        """Freeze due increments into immutable, idempotent async retain requests.

        Args:
            enabled: Predicate checking the current whitelist.
            active: UMOs currently running an agent turn.
            now: Current UTC epoch seconds.
            rounds: New user rounds from nonempty increments required to submit.
            idle_seconds: Inactivity since the last completed turn.
            chars: Compacted material threshold, not raw context size.
            max_batch_chars: Bound for each frozen document, including labels.
        """
        async with self.lock:
            cursor = await self.db.execute(
                "SELECT s.*, SUM(t.round_count) AS rounds, SUM(t.chars) AS chars FROM scopes s "
                "JOIN turns t ON t.umo=s.umo AND t.batch_id IS NULL AND t.chars>0 GROUP BY s.umo"
            )
            scopes = await cursor.fetchall()
            for scope in scopes:
                umo = scope["umo"]
                if not enabled(umo) or umo in active:
                    continue
                if not (
                    scope["force_flush"]
                    or scope["rounds"] >= rounds
                    or scope["chars"] >= chars
                    or now - scope["last_activity"] >= idle_seconds
                ):
                    continue
                await self.db.execute("BEGIN IMMEDIATE")
                try:
                    cursor = await self.db.execute(
                        "SELECT * FROM turns WHERE umo=? AND batch_id IS NULL AND chars>0 ORDER BY created, id",
                        (umo,),
                    )
                    pending = await cursor.fetchall()
                    if not pending:
                        await self.db.rollback()
                        continue
                    selected, blocks, origins, size = [], [], [], 0
                    for turn in pending:
                        try:
                            origin = json.loads(turn["source_meta"])
                        except (TypeError, ValueError):
                            origin = {}
                        if not isinstance(origin, dict):
                            origin = {}
                        origin.setdefault(
                            "chat_type",
                            {"GroupMessage": "group", "FriendMessage": "private"}.get(
                                umo.split(":", 2)[1] if ":" in umo else "", "unknown"
                            ),
                        )
                        origin.update(
                            turn_id=turn["id"],
                            conversation_id=turn["conversation_id"],
                            capture_completed_at=datetime.fromtimestamp(
                                turn["created"], UTC
                            ).isoformat(),
                            user_rounds=str(turn["round_count"]),
                        )
                        message_at = origin.get("user_message_at")
                        if isinstance(message_at, str) and message_at:
                            tz_name = str(origin.get("timezone") or "UTC")
                            try:
                                tz = ZoneInfo(tz_name)
                            except (ValueError, ZoneInfoNotFoundError):
                                tz_name = "UTC"
                                tz = UTC
                            try:
                                local_time = (
                                    datetime.fromisoformat(message_at)
                                    .astimezone(tz)
                                    .isoformat()
                                )
                                time_label = f"User message at {local_time} ({tz_name})"
                            except (TypeError, ValueError):
                                origin.pop("user_message_at", None)
                                time_label = "User message time unknown"
                        else:
                            origin.pop("user_message_at", None)
                            time_label = "User message time unknown"
                        block = (
                            f"[Conversation increment; chat_type={origin['chat_type']}: {time_label}; "
                            f"capture completed at {origin['capture_completed_at']}]\n{turn['content']}"
                        )
                        if selected and size + len(block) + 2 > max_batch_chars:
                            break
                        selected.append(turn)
                        blocks.append(block)
                        origins.append(origin)
                        size += len(block) + 2
                    batch_id = str(uuid.uuid4())
                    conversation_ids = sorted(
                        {
                            turn["conversation_id"]
                            for turn in selected
                            if turn["conversation_id"]
                        }
                    )
                    message_times = [
                        origin["user_message_at"]
                        for origin in origins
                        if origin.get("user_message_at")
                    ]
                    metadata = {
                        "source": "astrbot",
                        "umo": umo,
                        "source_schema": "4",
                        "chat_type": origins[0]["chat_type"],
                        "participant_ids": json.dumps(
                            sorted(
                                {
                                    origin["participant_id"]
                                    for origin in origins
                                    if origin.get("participant_id")
                                }
                            )
                        ),
                        "assistant_participant_ids": json.dumps(
                            sorted(
                                {
                                    origin["assistant_participant_id"]
                                    for origin in origins
                                    if origin.get("assistant_participant_id")
                                }
                            )
                        ),
                        "conversation_ids": json.dumps(conversation_ids),
                        "user_rounds": str(
                            sum(turn["round_count"] for turn in selected)
                        ),
                        "capture_completed_at": origins[-1]["capture_completed_at"],
                        "batched_at": datetime.fromtimestamp(now, UTC).isoformat(),
                        "message_time_coverage": "complete"
                        if len(message_times) == len(origins)
                        else "partial",
                        "source_increments": json.dumps(
                            origins, ensure_ascii=False, separators=(",", ":")
                        ),
                    }
                    if len(conversation_ids) == 1:
                        metadata["conversation_id"] = conversation_ids[0]
                    if message_times:
                        metadata.update(
                            first_message_at=min(message_times),
                            last_message_at=max(message_times),
                        )
                    payload = {
                        "async": True,
                        "operation_id": batch_id,
                        "items": [
                            {
                                "document_id": f"astrbot-batch-{batch_id}",
                                "content": "\n\n".join(blocks),
                                "context": (
                                    "Model-visible conversation increments. Assistant answers are attributed reports. "
                                    "Assistant final answer blocks are the bot's own statements: I/me in those blocks "
                                    "refers to their labeled assistant account, never the triggering human. "
                                    "Tool results and reasoning are excluded. Resolve relative dates using each block's "
                                    "user-message time and explicit timezone. Capture and batching times describe processing, "
                                    "not when the described events happened. Do not infer missing event times."
                                    " Each Current user message has its own speaker label, which does not apply to "
                                    "Additional model-visible context or quotations. Preserve their own authors; "
                                    "do not guess IDs from nicknames. Group members are separate subjects, not one user. "
                                    "Legacy User context blocks may mix authors; source metadata identifies the "
                                    "triggering event only, not the authors of all background text."
                                ),
                                "timestamp": max(
                                    origin.get(
                                        "user_message_at",
                                        origin["capture_completed_at"],
                                    )
                                    for origin in origins
                                ),
                                "metadata": metadata,
                            }
                        ],
                    }
                    await self.db.execute(
                        "INSERT INTO batches (id, umo, bank_id, payload, state, created) VALUES (?, ?, ?, ?, 'queued', ?)",
                        (
                            batch_id,
                            umo,
                            self.bank_id(umo),
                            json.dumps(payload, ensure_ascii=False),
                            now,
                        ),
                    )
                    await self.db.executemany(
                        "UPDATE turns SET batch_id=? WHERE id=?",
                        [(batch_id, t["id"]) for t in selected],
                    )
                    if len(selected) == len(pending):
                        await self.db.execute(
                            "UPDATE scopes SET force_flush=0 WHERE umo=?", (umo,)
                        )
                    await self.db.commit()
                except Exception:
                    # Isolate one malformed scope so other sessions still batch.
                    await self.db.rollback()
                    continue
                except BaseException:
                    await self.db.rollback()
                    raise

    async def due_jobs(self, now: float, *, enabled=None, limit: int | None = None):
        """Read pending submission or status work without loading skipped payloads.

        Args:
            now: Current epoch seconds.
            enabled: Optional predicate filtering enabled scopes before payload load.
            limit: Optional maximum number of jobs to return.

        Returns:
            Due queue entries as dictionaries.
        """
        if limit is not None and limit <= 0:
            return []
        async with self.lock:
            cursor = await self.db.execute(
                "SELECT id, umo, bank_id, state, attempts, next_attempt, error, created, submitted "
                "FROM batches WHERE state IN ('queued', 'submitted', 'retry') "
                "AND next_attempt<=? ORDER BY next_attempt, created",
                (now,),
            )
            jobs = []
            for row in await cursor.fetchall():
                if enabled is not None and not enabled(row["umo"]):
                    continue
                jobs.append(dict(row))
                if limit is not None and len(jobs) >= limit:
                    break
            queued_ids = [
                job["id"] for job in jobs if job["state"] == "queued" or enabled is None
            ]
            payloads: dict[str, str | None] = {}
            for start in range(0, len(queued_ids), 500):
                chunk = queued_ids[start : start + 500]
                placeholders = ",".join("?" for _ in chunk)
                payload_cursor = await self.db.execute(
                    f"SELECT id, payload FROM batches WHERE id IN ({placeholders})",
                    chunk,
                )
                for row in await payload_cursor.fetchall():
                    payloads[row["id"]] = row["payload"]
            for job in jobs:
                job["payload"] = payloads.get(job["id"])
            return jobs

    async def update_job(
        self, job_id: str, state: str, *, attempts=0, next_attempt=0, error=""
    ):
        """Persist a safe job status, clearing material only after server completion.

        Args:
            job_id: Fixed operation identity.
            state: Local job state.
            attempts: Current network attempt count.
            next_attempt: Earliest subsequent polling or retry time.
            error: Sanitized status text, never server bodies.
        """
        was_submitted = int(state in {"submitted", "failed", "retry", "completed"})
        async with self.lock:
            await self.db.execute("BEGIN IMMEDIATE")
            try:
                await self.db.execute(
                    "UPDATE batches SET state=?, attempts=?, next_attempt=?, error=?, "
                    "submitted=MAX(submitted, ?) WHERE id=?",
                    (state, attempts, next_attempt, error, was_submitted, job_id),
                )
                if state == "completed":
                    await self.db.execute(
                        "UPDATE batches SET payload=NULL WHERE id=?", (job_id,)
                    )
                    await self.db.execute(
                        "UPDATE turns SET content='' WHERE batch_id=?", (job_id,)
                    )
                await self.db.commit()
            except BaseException:
                await self.db.rollback()
                raise

    async def retry_failed(self, umo: str):
        """Re-enable failed jobs for an explicit administrator retry.

        Args:
            umo: Current scope, never an arbitrary user-supplied bank.
        """
        async with self.lock:
            await self.db.execute(
                "UPDATE batches SET state=CASE WHEN state='failed' OR submitted=1 THEN 'retry' ELSE 'queued' END, "
                "attempts=0, next_attempt=0, error='' WHERE umo=? AND state IN ('failed', 'blocked')",
                (umo,),
            )

    async def status(self, umo: str):
        """Read counters without exposing the material itself.

        Args:
            umo: Current exact scope.

        Returns:
            Buffer counts, job counts and aggregate character counters.
        """
        async with self.lock:
            cursor = await self.db.execute(
                "SELECT COALESCE(SUM(round_count),0) AS rounds, COALESCE(SUM(chars),0) AS chars FROM turns "
                "WHERE umo=? AND batch_id IS NULL AND chars>0",
                (umo,),
            )
            result = dict(await cursor.fetchone())
            cursor = await self.db.execute(
                "SELECT state, COUNT(*) AS n FROM batches WHERE umo=? GROUP BY state",
                (umo,),
            )
            result["jobs"] = {row["state"]: row["n"] for row in await cursor.fetchall()}
            cursor = await self.db.execute(
                "SELECT COALESCE(SUM(raw_chars),0), COALESCE(SUM(chars),0) FROM turns WHERE umo=?",
                (umo,),
            )
            result["original_chars"], result["material_chars"] = await cursor.fetchone()
            cursor = await self.db.execute(
                "SELECT last_activity, force_flush FROM scopes WHERE umo=?", (umo,)
            )
            scope = await cursor.fetchone()
            result["last_activity"] = scope["last_activity"] if scope else None
            result["force_flush"] = bool(scope["force_flush"]) if scope else False
            cursor = await self.db.execute(
                "SELECT state, created, error FROM batches WHERE umo=? ORDER BY created DESC, rowid DESC LIMIT 1",
                (umo,),
            )
            last_job = await cursor.fetchone()
            result["last_job"] = dict(last_job) if last_job else None
            cursor = await self.db.execute(
                "SELECT error FROM batches WHERE umo=? AND error<>'' ORDER BY created DESC, rowid DESC LIMIT 1",
                (umo,),
            )
            error = await cursor.fetchone()
            result["last_error"] = error["error"] if error else ""
            return result

    async def pending(self, umo: str, page: int = 1):
        """Read previews of unfinished material without mutating the outbox.

        Args:
            umo: Exact administrator-selected current scope.
            page: One-based page number with five source increments per page.

        Returns:
            Unfinished increment count and bounded snippets with local states.
        """
        async with self.lock:
            cursor = await self.db.execute(
                "SELECT COUNT(*) FROM turns WHERE umo=? AND content<>''", (umo,)
            )
            total = (await cursor.fetchone())[0]
            cursor = await self.db.execute(
                "SELECT t.created, SUBSTR(t.content,1,201) AS preview, t.chars, "
                "COALESCE(b.state,'buffered') AS state FROM turns t LEFT JOIN batches b ON b.id=t.batch_id "
                "WHERE t.umo=? AND t.content<>'' ORDER BY t.created DESC, t.rowid DESC LIMIT 5 OFFSET ?",
                (umo, (page - 1) * 5),
            )
            return {
                "total": total,
                "items": [dict(row) for row in await cursor.fetchall()],
            }

    async def close(self):
        """Close the database after stopping the background worker."""
        async with self.lock:
            if self.db:
                await self.db.close()
                self.db = None
