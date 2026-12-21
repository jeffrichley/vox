"""Routing's memory: what the Daemon noted when the agent keys went down.

`vox.routing` holds the rules and is pure; this holds what they are applied to: who is
in focus (asked of the Terminal adapters), who vox spoke for last, who got the last
Dictation, and the words vox kept while it asks for a number.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from vox import routing
from vox.agents import Agent, AgentStore
from vox.engine import Engine
from vox.routing import Spoke, Target
from vox.settings import SettingsStore

logger = logging.getLogger("vox.router")

MAX_NUMBERED = 9
"""Agents beyond the ninth have no number key."""


@dataclass
class Look:
    """What was true when the agent keys went down; reused when they come up."""

    agents: list[Agent]
    """Every running agent; the number key `n` picks `agents[n - 1]`."""
    focused: str | None
    spoke: Spoke | None
    picked: str | None = None


@dataclass(frozen=True)
class Unsent:
    """Words vox kept because it could not tell who they were for."""

    text: str
    until: datetime


@dataclass(frozen=True)
class _SpokeRecord:
    agent_id: str
    kind: str
    ended: datetime | None


class Router:
    """Takes a Look when the keys go down and picks the target when they come up."""

    def __init__(
        self, engine: Engine, agents: AgentStore, settings: SettingsStore
    ) -> None:
        """Build on the Engine's Terminal adapters, the agents and the settings."""
        self._engine = engine
        self._agents = agents
        self._settings = settings
        self._spoke: _SpokeRecord | None = None
        self.last: str | None = None
        """The agent that got the last Dictation."""
        self.unsent: Unsent | None = None

    def note_spoke(self, agent_id: str, kind: str, *, speaking: bool = False) -> None:
        """Record that vox spoke a Question or update for the agent.

        Call it when speech starts (`speaking=True`, the window stays open) and
        again when it ends, which starts the window.
        """
        ended = None if speaking else self._engine.clock.now()
        self._spoke = _SpokeRecord(agent_id, kind, ended)

    def look(self) -> Look:
        """Note the agents, who is in focus and who just spoke. May block briefly."""
        agents = self._agents.running()
        now = self._engine.clock.now()
        spoke = None
        if self._spoke:
            ago = (
                0.0
                if self._spoke.ended is None
                else (now - self._spoke.ended).total_seconds()
            )
            spoke = Spoke(self._spoke.agent_id, self._spoke.kind, ago)
        return Look(agents, self._focused(agents), spoke)

    def focused_agent(self) -> str | None:
        """The ID of the agent in focus now, or None. May block briefly."""
        return self._focused(self._agents.running())

    def _focused(self, agents: list[Agent]) -> str | None:
        settings = self._settings.current
        for terminal in self._engine.terminals:
            if not settings.adapters.is_enabled(terminal.name):
                continue
            try:
                focus = terminal.focused()
            except Exception:  # a terminal that fails must not stop routing
                logger.exception("terminal adapter %s failed", terminal.name)
                continue
            if (
                focus is not None
            ):  # the first to know decides, even if it finds no agent
                agent = routing.agent_in_focus(focus, agents)
                return agent.id if agent else None
        return None

    def pick(self, look: Look, number: int) -> Agent | None:
        """Mark the agent the number key names; None if no agent has that number."""
        if 1 <= number <= min(len(look.agents), MAX_NUMBERED):
            look.picked = look.agents[number - 1].id
            return look.agents[number - 1]
        return None

    def target(
        self, look: Look, asking: set[str], named: list[Agent] | None = None
    ) -> Target:
        """Who gets the words, by the `[routing]` rules."""
        return routing.choose(
            look.agents,
            rules=self._settings.current.routing,
            asking=asking,
            picked=look.picked,
            named=named,
            spoke=look.spoke,
            focused=look.focused,
            last=self.last,
        )

    def called(self, look: Look, text: str) -> tuple[list[Agent], str]:
        """The agents named at the start of `text`, and `text` without the name."""
        rules = self._settings.current.routing
        if not rules.spoken_names or look.picked:
            return [], text
        return routing.called(text, look.agents, loose=rules.name_matching == "loose")

    def keep(self, text: str) -> None:
        """Hold `text` for the `[routing] unsent_seconds` while the person picks a number."""
        seconds = self._settings.current.routing.unsent_seconds
        self.unsent = Unsent(
            text, self._engine.clock.now() + timedelta(seconds=seconds)
        )

    def take_unsent(self) -> str | None:
        """The kept words if still held; they are let go either way."""
        unsent, self.unsent = self.unsent, None
        if unsent and unsent.until >= self._engine.clock.now():
            return unsent.text
        return None

    def has_unsent(self) -> bool:
        """Whether kept words are still waiting for a number."""
        return bool(self.unsent and self.unsent.until >= self._engine.clock.now())

    def describe(self, look: Look, asking: dict[str, str]) -> tuple[str, str]:
        """The label for the held keys: the target, and every agent's number and name.

        `asking` maps an agent ID to the text of its oldest waiting Question.
        """
        if not look.agents:
            return "no agent is registered with vox", ""
        target = self.target(look, set(asking))
        listing = "   ".join(
            f"{n} {a.name}" for n, a in enumerate(look.agents[:MAX_NUMBERED], 1)
        )
        if target.agent is None:
            return "→ who? say a name or press a number", listing
        lines = (
            [f"answers: {asking[target.agent.id]}"] if target.agent.id in asking else []
        )
        return f"→ {target.agent.name}  ({target.why})", "\n".join([*lines, listing])
