"""PROTOTYPE, throwaway. Who gets what the person says, and who speaks first. No I/O here.

Rules for a Dictation sent with both keys; the first that decides wins:
  1 picked   a number pressed while holding the keys
  2 named    "Travel, ..." / "hey travel ..." / "tell travel to ..."
  3 asked    the agent whose Question was just spoken (or is being spoken)
     spoke   the agent whose update was just spoken
  4 focused  the agent in the focused pane
  5 only     the only agent with a Question waiting, or the only agent running
  6 last     the agent talked to last (only with unsure=last)
  otherwise  nobody: show the list and let the person press a number
"""

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

DEFAULTS = {
    "who": "name",  # how you know who speaks: name | voice | both | none
    "unsure": "ask",  # no rule decides: ask | last
    "question_s": 30,  # how long a spoken Question keeps the next answer
    "update_s": 8,  # the same for an update
    "first": "asked",  # when both apply: asked | focused
}
DIGITS = dict(zip("0123456789", "zero one two three four five six seven eight nine".split(), strict=True))
LEADS = {"hey", "hi", "ok", "okay", "tell", "ask"}


@dataclass
class Target:
    agent: dict | None
    why: str
    choices: list[dict] = field(default_factory=list)  # to pick from when agent is None


def sound(s: str) -> str:
    """"3D", "three d" and "Three-D" all become "threed"."""
    s = "".join(f" {DIGITS[c]} " if c in DIGITS else c for c in s.lower())
    s = re.sub(r"[^a-z]", "", s)
    for a, b in (("ph", "f"), ("ck", "k"), ("oo", "u"), ("c", "k"), ("z", "s")):  # Pooka = Puka
        s = s.replace(a, b)
    return re.sub(r"(.)\1", r"\1", s)


def called(text: str, agents: list[dict]) -> tuple[list[dict], str]:
    """Agents named at the start of the text, and the text without the name."""
    words = list(re.finditer(r"\S+", text))
    lead = 0
    if words and words[0].group().lower().strip(",.") in LEADS:
        lead = 1
    best: list[tuple[float, int, dict]] = []
    for a in agents:
        for name in {a["name"], a["repo"], *a.get("aliases", [])}:
            want = sound(name)
            for n in range(1, min(4, len(words) - lead) + 1):
                part = words[lead:lead + n]
                stop = part[-1].group()[-1] in ",.:;!?" or len(words) == lead + n
                if not (lead or stop):
                    continue  # "travel plans should ..." is not a call
                got = sound("".join(w.group() for w in part))
                r = SequenceMatcher(None, want, got).ratio()
                if r >= (0.82 if len(want) > 3 else 1.0):
                    best.append((r, part[-1].end(), a))
    if not best:
        return [], text
    top = max(r for r, _, _ in best)
    end = max(e for r, e, _ in best if r == top)
    hits = [a for r, e, a in best if r == top and e == end]
    hits = [a for i, a in enumerate(hits) if a not in hits[:i]]
    rest = text[end:].lstrip(" ,.:;!?")
    if words[0].group().lower().startswith(("tell", "ask")):
        rest = re.sub(r"^(to|that)\s+", "", rest)
    return hits, (rest[:1].upper() + rest[1:]) or text


def choose(agents: list[dict], questions: list[dict], *, picked: str | None = None, named: list[dict] = (),
           spoke: tuple[str, str, float] | None = None, focused: str | None = None, last: str | None = None,
           settings: dict = DEFAULTS) -> Target:
    """spoke = (agent id, "question" or "update", seconds since it ended; 0 while speaking)."""
    by_id = {a["id"]: a for a in agents}
    if picked in by_id:
        return Target(by_id[picked], "picked")
    pool = list(named) or agents  # a name shared by two agents narrows it; the other rules finish
    ids = {a["id"] for a in pool}
    if len(named) == 1:
        return Target(named[0], "named")
    rules = []
    if spoke and spoke[0] in ids and spoke[2] <= settings["question_s" if spoke[1] == "question" else "update_s"]:
        rules.append((spoke[0], "asked" if spoke[1] == "question" else "just spoke"))
    if focused in ids:
        rules.append((focused, "focused"))
    if settings["first"] == "focused":
        rules.reverse()
    if rules:
        return Target(by_id[rules[0][0]], rules[0][1])
    asking = {q["agent"] for q in questions} & ids
    if len(asking) == 1:
        return Target(by_id[asking.pop()], "only one asking")
    if len(pool) == 1:
        return Target(pool[0], "only one running")
    if settings["unsure"] == "last" and last in ids:
        return Target(by_id[last], "talked to last")
    return Target(None, "unsure", pool)


def question_for(agent: dict, questions: list[dict], asked: str | None) -> dict | None:
    mine = [q for q in questions if q["agent"] == agent["id"]]
    return next((q for q in mine if q["id"] == asked), mine[0] if mine else None)


def next_to_speak(updates: list[dict], questions: list[dict], focused: str | None) -> tuple[str, dict] | None:
    """Questions before updates; within each, the focused agent first, then the oldest."""
    for kind, items in (("question", questions), ("update", updates)):
        if items:
            return kind, min(items, key=lambda m: (m.get("agent") != focused, m["time"]))
    return None


def unique_name(repo: str, tab: str | None, taken: set[str]) -> str:
    """The repo; if that is taken, repo plus tab name; else a number."""
    taken = {t.lower() for t in taken}
    tries = [repo, *([f"{repo} {tab}"] if tab and not tab.isdigit() and sound(repo) not in sound(tab) else []), *(f"{repo} {n}" for n in range(2, 99))]
    return next(t for t in tries if t.lower() not in taken)


if __name__ == "__main__":  # ./routing.py: quick checks
    A = [{"id": i, "name": n, "repo": r} for i, n, r in
         [("1", "vox", "vox"), ("2", "vox 2", "vox"), ("3", "travel", "travel"), ("4", "3d", "3d"), ("5", "pooka", "pooka")]]
    for t in ["Travel, book the ship.", "Hey travel what's up", "Travel plans should change.", "3D, print it again",
              "Three D, print it again.", "Puka, run the tests.", "Vox two, stop.", "Vox, stop.", "Tell pooka to run the tests.",
              "Run the tests.", "Okay, do it.", "Ask me later.", "Travel", "Yes, the second one."]:
        hits, rest = called(t, A)
        print(f"{t:34} {[a['name'] for a in hits]!s:22} {rest}")
    q = [{"id": "q1", "agent": "3"}]
    show = lambda **k: (lambda t: print(t.agent and t.agent["name"], "|", t.why, k))(choose(A, **({"questions": []} | k)))  # noqa: E731
    show(spoke=("3", "question", 5), focused="5")
    show(spoke=("3", "question", 50), focused="5")
    show(spoke=("3", "update", 5), focused="5")
    show(spoke=("3", "question", 5), focused="5", settings=DEFAULTS | {"first": "focused"})
    show(questions=q)
    show()
    show(last="4", settings=DEFAULTS | {"unsure": "last"})
    show(named=[A[0], A[1]], focused="2")
    show(named=[A[0], A[1]], focused="3")
    show(picked="4", named=[A[2]])
