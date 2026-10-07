"""SQLite outbox with immutable batches and persistent source deduplication."""

import asyncio
import hashlib
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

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
            CREATE TABLE IF NOT EXISTS scopes (
                umo TEXT PRIMARY KEY, last_activity REAL NOT NULL, force_flush INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS sources (
                umo TEXT NOT NULL, source_id TEXT NOT NULL, PRIMARY KEY (umo, source_id)
            );
            CREATE TABLE IF NOT EXISTS turns (
                id TEXT PRIMARY KEY, umo TEXT NOT NULL, conversation_id TEXT NOT NULL,
                created REAL NOT NULL, content TEXT NOT NULL, chars INTEGER NOT NULL,
                raw_chars INTEGER NOT NULL, batch_id TEXT
            );
            CREATE INDEX IF NOT EXISTS pending_turns ON turns (umo, batch_id, created);
            CREATE TABLE IF NOT EXISTS batches (
                id TEXT PRIMARY KEY, umo TEXT NOT NULL, bank_id TEXT NOT NULL, payload TEXT,
                state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt REAL NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '',
                created REAL NOT NULL
            );
        """)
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
                    "INSERT INTO turns VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                    (
                        turn_id,
                        umo,
                        conversation_id,
                        now,
                        content,
                        len(content),
                        raw_chars,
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
            rounds: Completed nonempty turns required to trigger submission.
            idle_seconds: Inactivity since the last completed turn.
            chars: Compacted material threshold, not raw context size.
            max_batch_chars: Bound for each frozen document, including labels.
        """
        async with self.lock:
            await self.db.execute("BEGIN IMMEDIATE")
            try:
                cursor = await self.db.execute(
                    "SELECT s.*, COUNT(t.id) AS rounds, SUM(t.chars) AS chars FROM scopes s "
                    "JOIN turns t ON t.umo=s.umo AND t.batch_id IS NULL AND t.chars>0 GROUP BY s.umo"
                )
                for scope in await cursor.fetchall():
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
                    cursor = await self.db.execute(
                        "SELECT * FROM turns WHERE umo=? AND batch_id IS NULL AND chars>0 ORDER BY created, id",
                        (umo,),
                    )
                    pending = await cursor.fetchall()
                    selected, blocks, size = [], [], 0
                    for turn in pending:
                        timestamp = datetime.fromtimestamp(
                            turn["created"], UTC
                        ).isoformat()
                        block = f"[Conversation turn at {timestamp}]\n{turn['content']}"
                        if selected and size + len(block) + 2 > max_batch_chars:
                            break
                        selected.append(turn)
                        blocks.append(block)
                        size += len(block) + 2
                    batch_id = str(uuid.uuid4())
                    payload = {
                        "async": True,
                        "operation_id": batch_id,
                        "items": [
                            {
                                "document_id": f"astrbot-batch-{batch_id}",
                                "content": "\n\n".join(blocks),
                                "context": "Model-visible conversation increments. Assistant answers are attributed reports. Tool results and reasoning are excluded.",
                                "timestamp": datetime.fromtimestamp(
                                    selected[-1]["created"], UTC
                                ).isoformat(),
                                "metadata": {
                                    "source": "astrbot",
                                    "umo": umo,
                                    "conversation_id": selected[-1]["conversation_id"],
                                },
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
            except BaseException:
                await self.db.rollback()
                raise

    async def due_jobs(self, now: float):
        """Read pending submission or status work.

        Args:
            now: Current epoch seconds.

        Returns:
            Due queue entries as dictionaries.
        """
        async with self.lock:
            cursor = await self.db.execute(
                "SELECT * FROM batches WHERE state IN ('queued', 'submitted', 'retry') "
                "AND next_attempt<=? ORDER BY next_attempt, created",
                (now,),
            )
            return [dict(row) for row in await cursor.fetchall()]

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
        async with self.lock:
            await self.db.execute("BEGIN IMMEDIATE")
            try:
                await self.db.execute(
                    "UPDATE batches SET state=?, attempts=?, next_attempt=?, error=? WHERE id=?",
                    (state, attempts, next_attempt, error, job_id),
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
                "UPDATE batches SET state=CASE WHEN state='failed' THEN 'retry' ELSE 'queued' END, "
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
                "SELECT COUNT(*) AS rounds, COALESCE(SUM(chars),0) AS chars FROM turns "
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
            page: One-based page number with five turns per page.

        Returns:
            Unfinished turn count and bounded snippets with their local states.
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
        if self.db:
            await self.db.close()
