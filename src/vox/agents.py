"""The agents and their Inboxes, kept on disk so they survive a Daemon restart.

An agent is one running session of a harness. The store hands out names (the repo,
then "vox 2"), keeps a closed session's messages until it resumes, and deletes what is
older than the lifetime. It knows nothing of harnesses beyond their name.
"""

import json
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePath
from uuid import uuid4

from vox.protocol import InboxMessage, MessageKind

# The Daemon writes from its event loop, so every wait for the disk holds up every key
# and every Surface. With the default journal each commit waits several times, and on a
# busy Windows disk one request outlasted the client's timeout (#153).
# With a write-ahead log and NORMAL, only opening, closing and the rare checkpoint wait:
# a crash of vox loses nothing, a power cut can lose the last few commits but never
# damages the file.
_PRAGMAS = ("PRAGMA synchronous = NORMAL", "PRAGMA journal_mode = WAL")

# One transaction, not one per statement.
_SCHEMA = """
BEGIN;
CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    harness TEXT NOT NULL,
    session TEXT,
    folder TEXT NOT NULL,
    tty TEXT,
    env TEXT NOT NULL,
    lineage TEXT NOT NULL DEFAULT '[]',
    closed_at INTEGER,
    UNIQUE (harness, session)
);
CREATE TABLE IF NOT EXISTS messages (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    question_id TEXT,
    text TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    delivered_at INTEGER,
    reply_aloud INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS messages_by_agent ON messages (agent_id, seq);
CREATE TABLE IF NOT EXISTS questions (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    agent_id TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER,
    state TEXT NOT NULL DEFAULT 'pending',
    open_mic INTEGER NOT NULL DEFAULT 0
);
COMMIT;
"""


@dataclass(frozen=True)
class Agent:
    """One registered session."""

    id: str
    name: str
    harness: str
    """The harness's name; empty for a manual registration."""
    session: str | None
    folder: str
    tty: str | None
    env: dict[str, str] = field(default_factory=dict)
    lineage: tuple[int, ...] = ()
    """The agent's process, its parent and so on up: which app it runs under."""


@dataclass(frozen=True)
class Question:
    """A Question an agent asked, still waiting for its answer."""

    id: str
    agent_id: str
    text: str
    time: datetime
    expires_at: datetime | None = None
    open_mic: bool = False
    """Whether the mic opens by itself after the Question is spoken."""


def _stamp(moment: datetime) -> int:
    return int(moment.timestamp() * 1_000_000)


def _moment(stamp: int) -> datetime:
    return datetime.fromtimestamp(stamp / 1_000_000, UTC)


def _base_name(folder: str) -> str:
    return PurePath(folder).name or "agent"


def _set_up(connection: sqlite3.Connection) -> None:
    """Bring a file, new or from an older vox, up to the current schema."""
    for pragma in _PRAGMAS:
        connection.execute(pragma)
    with connection:
        connection.executescript(_SCHEMA)
        columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(questions)")
        }
        if "open_mic" not in columns:  # a file from before open-mic Questions
            connection.execute(
                "ALTER TABLE questions ADD COLUMN open_mic INTEGER NOT NULL DEFAULT 0"
            )
        columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(agents)")
        }
        if "lineage" not in columns:  # a file from before routing
            connection.execute(
                "ALTER TABLE agents ADD COLUMN lineage TEXT NOT NULL DEFAULT '[]'"
            )
        message_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(messages)")
        }
        if "reply_aloud" not in message_columns:  # from before speaking order
            connection.execute(
                "ALTER TABLE messages ADD COLUMN reply_aloud INTEGER NOT NULL DEFAULT 0"
            )


class AgentStore:
    """Agents and their messages in one SQLite file; safe to call from any thread."""

    def __init__(self, path: Path) -> None:
        """Remember `path`; the file is opened (and made) by `open`, or on first use."""
        self._path = path
        self._lock = threading.RLock()
        self._connection: sqlite3.Connection | None = None

    @property
    def _db(self) -> sqlite3.Connection:
        """The open file; callers hold the lock."""
        if self._connection is None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self._path, check_same_thread=False)
            connection.row_factory = sqlite3.Row
            try:
                _set_up(connection)
            except sqlite3.Error:
                connection.close()  # half set up: the next use tries again
                raise
            self._connection = connection
        return self._connection

    def open(self) -> None:
        """Open the file (and make it) now. Blocking, on the disk: call from a thread."""
        with self._lock:
            _ = self._db

    def close(self) -> None:
        """Close the file if it was opened."""
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

    # --- agents --------------------------------------------------------------

    def register(  # noqa: PLR0913  # each is one thing the session tells us
        self,
        *,
        harness: str,
        session: str | None,
        folder: str,
        tty: str | None,
        env: dict[str, str],
        lineage: list[int] | None = None,
    ) -> tuple[Agent, bool]:
        """The agent for this session, new or resumed; True when it was resumed.

        The name is picked inside the same lock as the insert, so two sessions
        registering at the same moment never share one.
        """
        with self._lock, self._db:
            row = (
                self._db.execute(
                    "SELECT id FROM agents WHERE harness = ? AND session = ?",
                    (harness, session),
                ).fetchone()
                if session is not None
                else None
            )
            if row:
                self._db.execute(
                    "UPDATE agents SET folder = ?, tty = ?, env = ?, lineage = ?,"
                    " closed_at = NULL WHERE id = ?",
                    (
                        folder,
                        tty,
                        json.dumps(env),
                        json.dumps(lineage or []),
                        row["id"],
                    ),
                )
                return self._known(row["id"]), True
            agent_id = uuid4().hex[:8]
            self._db.execute(
                "INSERT INTO agents (id, name, harness, session, folder, tty, env,"
                " lineage) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    agent_id,
                    self._free_name(_base_name(folder)),
                    harness,
                    session,
                    folder,
                    tty,
                    json.dumps(env),
                    json.dumps(lineage or []),
                ),
            )
            return self._known(agent_id), False

    def get(self, agent_id: str) -> Agent | None:
        """The agent with this ID, if any."""
        with self._lock:
            return self._agent(agent_id)

    def running(self) -> list[Agent]:
        """Every agent whose session is open, in the order they registered."""
        with self._lock:
            rows = self._db.execute(
                "SELECT id FROM agents WHERE closed_at IS NULL ORDER BY rowid"
            ).fetchall()
            return [self._known(row["id"]) for row in rows]

    def rename(self, agent_id: str, name: str) -> Agent:
        """Call the agent `name`, or `name 2` and so on if another agent has it."""
        with self._lock, self._db:
            current = self._known(agent_id)
            if current.name.casefold() != name.casefold():
                self._db.execute(
                    "UPDATE agents SET name = ? WHERE id = ?",
                    (self._free_name(name), agent_id),
                )
            elif current.name != name:  # only the case changed
                self._db.execute(
                    "UPDATE agents SET name = ? WHERE id = ?", (name, agent_id)
                )
            return self._known(agent_id)

    def close_session(self, agent_id: str, now: datetime) -> None:
        """Mark the session closed; its messages wait for it to resume."""
        with self._lock, self._db:
            self._db.execute(
                "UPDATE agents SET closed_at = ? WHERE id = ?", (_stamp(now), agent_id)
            )

    def _free_name(self, base: str) -> str:
        taken = {
            row["name"].casefold()
            for row in self._db.execute("SELECT name FROM agents")
        }
        name, number = base, 1
        while name.casefold() in taken:
            number += 1
            name = f"{base} {number}"
        return name

    def _known(self, agent_id: str) -> Agent:
        agent = self._agent(agent_id)
        assert agent is not None  # just written in this transaction
        return agent

    def _agent(self, agent_id: str) -> Agent | None:
        row = self._db.execute(
            "SELECT * FROM agents WHERE id = ?", (agent_id,)
        ).fetchone()
        if row is None:
            return None
        return Agent(
            id=row["id"],
            name=row["name"],
            harness=row["harness"],
            session=row["session"],
            folder=row["folder"],
            tty=row["tty"],
            env=json.loads(row["env"]),
            lineage=tuple(json.loads(row["lineage"])),
        )

    # --- messages ------------------------------------------------------------

    def add_message(  # noqa: PLR0913  # one column each, keyword-only flag
        self,
        agent_id: str,
        kind: MessageKind,
        text: str,
        question_id: str | None,
        now: datetime,
        *,
        reply_aloud: bool = False,
    ) -> InboxMessage:
        """Put a message in the agent's Inbox."""
        message = InboxMessage(
            id=uuid4().hex[:8],
            kind=kind,
            question_id=question_id,
            text=text,
            time=now,
            reply_aloud=reply_aloud,
        )
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO messages (id, agent_id, kind, question_id, text,"
                " created_at, reply_aloud) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    message.id,
                    agent_id,
                    kind,
                    question_id,
                    text,
                    _stamp(now),
                    int(reply_aloud),
                ),
            )
        return message

    def messages(self, agent_id: str, *, include_read: bool) -> list[InboxMessage]:
        """The agent's messages, oldest first; unread only unless `include_read`."""
        query = "SELECT * FROM messages WHERE agent_id = ?"
        if not include_read:
            query += " AND delivered_at IS NULL"
        with self._lock:
            rows = self._db.execute(query + " ORDER BY seq", (agent_id,)).fetchall()
        return [
            InboxMessage(
                id=row["id"],
                kind=row["kind"],
                question_id=row["question_id"],
                text=row["text"],
                time=_moment(row["created_at"]),
                reply_aloud=bool(row["reply_aloud"]),
            )
            for row in rows
        ]

    def mark_delivered(self, message_ids: list[str], now: datetime) -> None:
        """Remember these messages were delivered; they stay re-readable."""
        with self._lock, self._db:
            self._db.executemany(
                "UPDATE messages SET delivered_at = COALESCE(delivered_at, ?)"
                " WHERE id = ?",
                [(_stamp(now), message_id) for message_id in message_ids],
            )

    # --- questions -----------------------------------------------------------

    def add_question(
        self,
        agent_id: str,
        text: str,
        now: datetime,
        timeout_seconds: float,
        *,
        open_mic: bool = False,
    ) -> Question:
        """Queue a Question; `timeout_seconds` of 0 means it never expires."""
        expires = now + timedelta(seconds=timeout_seconds) if timeout_seconds else None
        question = Question(uuid4().hex[:8], agent_id, text, now, expires, open_mic)
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO questions"
                " (id, agent_id, text, created_at, expires_at, open_mic)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    question.id,
                    agent_id,
                    text,
                    _stamp(now),
                    _stamp(expires) if expires else None,
                    int(open_mic),
                ),
            )
        return question

    def pending_questions(self) -> list[Question]:
        """Every Question still waiting, oldest first."""
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM questions WHERE state = 'pending' ORDER BY seq"
            ).fetchall()
        return [
            Question(
                id=row["id"],
                agent_id=row["agent_id"],
                text=row["text"],
                time=_moment(row["created_at"]),
                expires_at=_moment(row["expires_at"]) if row["expires_at"] else None,
                open_mic=bool(row["open_mic"]),
            )
            for row in rows
        ]

    def close_question(self, question_id: str, state: str) -> bool:
        """Mark a pending Question answered, cancelled or expired; False if it was not pending."""
        with self._lock, self._db:
            done = self._db.execute(
                "UPDATE questions SET state = ? WHERE id = ? AND state = 'pending'",
                (state, question_id),
            )
        return done.rowcount > 0

    def purge(self, now: datetime, lifetime_days: int) -> None:
        """Delete messages older than the lifetime, and sessions closed that long."""
        cutoff = _stamp(now - timedelta(days=lifetime_days))
        with self._lock, self._db:
            self._db.execute("DELETE FROM messages WHERE created_at < ?", (cutoff,))
            self._db.execute(
                "DELETE FROM messages WHERE agent_id IN"
                " (SELECT id FROM agents WHERE closed_at < ?)",
                (cutoff,),
            )
            self._db.execute("DELETE FROM questions WHERE created_at < ?", (cutoff,))
            self._db.execute("DELETE FROM agents WHERE closed_at < ?", (cutoff,))
