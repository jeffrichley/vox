"""Who gets a Dictation sent with the agent keys. Pure: no I/O, no clock.

The rules, in order; the first that decides wins, and each can be switched off or
tuned in `[routing]`:

1. a number pressed while the keys were held;
2. a name spoken first ("Travel, ...", "hey travel ...", "tell travel to ...");
3. the agent in focus;
4. no agent in focus: the one that just spoke (a Question's window is longer than an
   update's), else the only one asking, else the only one running;
5. otherwise nobody: vox keeps the words and asks for a number.
"""

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from vox.agents import Agent
from vox.engine import Focus
from vox.settings import Routing

_DIGITS = dict(
    zip(
        "0123456789",
        [
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
        ],
        strict=True,
    )
)
_LEADS = {"hey", "hi", "ok", "okay", "tell", "ask"}
_STOPS = ",.:;!?"
_STRICT, _LOOSE = 0.82, 0.7
_SHORT = 3
"""Names this short or shorter must match exactly: one letter off is another word."""


def sound(text: str) -> str:
    """How `text` sounds: "3D", "three d" and "Three-D" all become "threed"; "Pooka" is "puka"."""
    spelled = "".join(f" {_DIGITS[c]} " if c in _DIGITS else c for c in text.lower())
    letters = re.sub(r"[^a-z]", "", spelled)
    for a, b in (("ph", "f"), ("ck", "k"), ("oo", "u"), ("c", "k"), ("z", "s")):
        letters = letters.replace(a, b)
    return re.sub(r"(.)\1", r"\1", letters)


def repo_of(agent: Agent) -> str:
    """The name of the folder the agent works in."""
    return re.split(r"[\\/]", agent.folder.rstrip("\\/"))[-1]


def _handles(agent: Agent, agents: list[Agent]) -> set[str]:
    """What can be said to reach `agent`: its name, and its folder's name unless taken.

    A folder's name belongs to the agent that bears it as its name, so "vox" never
    reaches "vox 2".
    """
    names = {agent.name}
    repo = repo_of(agent)
    if repo and not any(
        other.id != agent.id and sound(other.name) == sound(repo) for other in agents
    ):
        names.add(repo)
    return names


def _matches(
    words: list[re.Match[str]], lead: int, agents: list[Agent], *, loose: bool
) -> list[tuple[float, int, Agent]]:
    """Every (closeness, where the name ends, agent) for names starting the words."""
    best: list[tuple[float, int, Agent]] = []
    for agent in agents:
        for name in _handles(agent, agents):
            want = sound(name)
            if not want:
                continue
            bar = (_LOOSE if loose else _STRICT) if len(want) > _SHORT else 1.0
            for count in range(1, min(4, len(words) - lead) + 1):
                part = words[lead : lead + count]
                ends_clause = (
                    part[-1].group()[-1] in _STOPS or len(words) == lead + count
                )
                if not (lead or ends_clause):
                    continue
                got = sound("".join(w.group() for w in part))
                ratio = SequenceMatcher(None, want, got).ratio()
                if ratio >= bar:
                    best.append((ratio, part[-1].end(), agent))
    return best


def called(
    text: str, agents: list[Agent], *, loose: bool = False
) -> tuple[list[Agent], str]:
    """The agents named at the start of `text`, and `text` without the name.

    Without a lead word ("hey", "tell"...) the name must end a clause, so "travel
    plans should change" is not a call. A name two agents share returns both.
    """
    words = list(re.finditer(r"\S+", text))
    lead = 1 if words and words[0].group().lower().strip(_STOPS) in _LEADS else 0
    best = _matches(words, lead, agents, loose=loose)
    if not best:
        return [], text
    top = max(r for r, _, _ in best)
    end = max(e for r, e, _ in best if r == top)
    hits: list[Agent] = []
    for ratio, stop, agent in best:
        if ratio == top and stop == end and agent not in hits:
            hits.append(agent)
    rest = text[end:].lstrip(" " + _STOPS)
    if words[0].group().lower().startswith(("tell", "ask")):
        rest = re.sub(r"^(to|that)\s+", "", rest)
    return hits, rest[:1].upper() + rest[1:]


def agent_in_focus(focus: Focus, agents: list[Agent]) -> Agent | None:
    """The one agent `focus` is, or None if it is none or could be several.

    A pane or tty the terminal reports is matched against the agents' registered tty
    and terminal environment; a terminal that gives neither (the generic fallback)
    is matched by the process it reports being an ancestor of the agent. A terminal
    that gives only a folder (Ghostty) finds the agent only if it is the one in that
    folder; two in one folder leave routing to its other rules.
    """
    found: list[Agent] = []
    if focus.tty or focus.pane_id:
        found = [
            a
            for a in agents
            if (focus.tty and a.tty and _tty(a.tty) == _tty(focus.tty))
            or (focus.pane_id and focus.pane_id in a.env.values())
        ]
    if not found and focus.folder and not focus.tty:
        found = [a for a in agents if _folder(a.folder) == _folder(focus.folder)]
    elif focus.pid is not None and not (focus.tty or focus.pane_id or focus.folder):
        found = [a for a in agents if focus.pid in a.lineage]
    return found[0] if len(found) == 1 else None


def _folder(folder: str) -> str:
    return folder.rstrip("/")


def _tty(tty: str) -> str:
    return tty.removeprefix("/dev/")


@dataclass(frozen=True)
class Spoke:
    """The agent vox spoke for last, and whether it is speaking still."""

    agent_id: str
    kind: str
    """`question` or `update`."""
    seconds_ago: float
    """0 while it is still speaking."""


@dataclass(frozen=True)
class Target:
    """Who the words go to, and why; `agent` is None when vox must ask."""

    agent: Agent | None
    why: str
    choices: list[Agent] = field(default_factory=list)
    """Who to pick from when `agent` is None."""


def choose(  # noqa: PLR0911, PLR0913  # one return per rule, in order; the rules' inputs are keyword-only
    agents: list[Agent],
    *,
    rules: Routing,
    asking: set[str],
    picked: str | None = None,
    named: list[Agent] | None = None,
    spoke: Spoke | None = None,
    focused: str | None = None,
    last: str | None = None,
) -> Target:
    """Who gets the words, by the rules in this module's docstring."""
    by_id = {a.id: a for a in agents}
    if picked in by_id:
        return Target(by_id[picked], "picked")
    named = [a for a in (named or []) if rules.spoken_names and a.id in by_id]
    pool = named or agents
    ids = {a.id for a in pool}
    if len(named) == 1 and rules.spoken_name_beats_focus:
        return Target(named[0], "named")
    if rules.use_focus and focused in (ids if rules.spoken_name_beats_focus else by_id):
        return Target(by_id[focused or ""], "in focus")
    if len(named) == 1:
        return Target(named[0], "named")
    if rules.use_just_spoke and spoke and spoke.agent_id in ids:
        window = (
            rules.question_target_seconds
            if spoke.kind == "question"
            else rules.update_target_seconds
        )
        if spoke.seconds_ago <= window:
            return Target(
                by_id[spoke.agent_id],
                "asked" if spoke.kind == "question" else "just spoke",
            )
    only_asking = asking & ids
    if rules.use_only_asking and len(only_asking) == 1:
        return Target(by_id[next(iter(only_asking))], "only one asking")
    if rules.use_only_running and len(pool) == 1:
        return Target(pool[0], "only one running")
    if rules.unsure == "last" and last in ids:
        return Target(by_id[last or ""], "talked to last")
    return Target(None, "unsure", pool)
