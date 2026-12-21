"""The routing rules and name matching, alone (no Daemon)."""

import pytest

from vox.agents import Agent
from vox.engine import Focus
from vox.routing import Spoke, agent_in_focus, called, choose, sound
from vox.settings import Routing


def agent(
    id_: str,
    name: str,
    folder: str | None = None,
    *,
    tty: str | None = None,
    env: dict[str, str] | None = None,
    lineage: tuple[int, ...] = (),
) -> Agent:
    return Agent(
        id=id_,
        name=name,
        harness="",
        session=None,
        folder=folder or f"/work/{name.split()[0]}",
        tty=tty,
        env=env or {},
        lineage=lineage,
    )


VOX, VOX2, TRAVEL, THREE_D, POOKA = (
    agent("1", "vox"),
    agent("2", "vox 2", "/work/vox"),
    agent("3", "travel"),
    agent("4", "3d"),
    agent("5", "pooka"),
)
ALL = [VOX, VOX2, TRAVEL, THREE_D, POOKA]
RULES = Routing()


def names(text: str, *, loose: bool = False) -> list[str]:
    return [a.name for a in called(text, ALL, loose=loose)[0]]


def test_numbers_and_spellings_sound_alike() -> None:
    assert sound("3D") == sound("three d") == sound("Three-D")


@pytest.mark.parametrize(
    ("said", "reaches"),
    [
        ("Travel, book the ship.", ["travel"]),
        ("Hey travel what's up", ["travel"]),
        ("Puka, run the tests.", ["pooka"]),
        ("Tell pooka to run the tests.", ["pooka"]),
        ("3D, print it again", ["3d"]),
        ("Three D, print it again.", ["3d"]),
        ("Vox two, stop.", ["vox 2"]),
        ("Travel", ["travel"]),
    ],
)
def test_a_name_said_first_reaches_the_agent_by_sound(
    said: str, reaches: list[str]
) -> None:
    assert names(said) == reaches


def test_vox_alone_does_not_reach_vox_2() -> None:
    assert names("Vox, stop.") == ["vox"]


def test_a_renamed_agent_is_reached_by_its_new_name_and_its_folders() -> None:
    renamed = agent("6", "docs", "/work/handbook")
    assert [a.name for a in called("Handbook, update it", [renamed])[0]] == ["docs"]
    assert [a.name for a in called("Docs, update it", [renamed])[0]] == ["docs"]


@pytest.mark.parametrize(
    "said",
    [
        "Travel plans should change.",
        "Run the tests.",
        "Okay, do it.",
        "Ask me later.",
        "Yes, the second one.",
        "Pooky bear, hello.",
    ],
)
def test_words_that_only_look_like_a_name_are_not_a_call(said: str) -> None:
    assert names(said) == []


def test_the_name_is_cut_from_the_words() -> None:
    assert called("Tell pooka to run the tests.", ALL)[1] == "Run the tests."
    assert called("Travel, book the ship.", ALL)[1] == "Book the ship."


def test_loose_matching_lets_a_near_miss_through() -> None:
    assert names("Travail, book it.") == []
    assert names("Travail, book it.", loose=True) == ["travel"]


def decide(**what: object) -> tuple[str | None, str]:
    target = choose(
        ALL, rules=what.pop("rules", RULES), asking=what.pop("asking", set()), **what
    )  # type: ignore[arg-type]
    return (target.agent.name if target.agent else None, target.why)


def test_a_number_beats_a_name_and_the_focus() -> None:
    assert decide(picked="4", named=[TRAVEL], focused="5") == ("3d", "picked")


def test_a_spoken_name_beats_the_focus() -> None:
    assert decide(named=[TRAVEL], focused="5") == ("travel", "named")


def test_the_focus_can_beat_the_name_by_setting() -> None:
    rules = Routing(spoken_name_beats_focus=False)
    assert decide(named=[TRAVEL], focused="5", rules=rules) == ("pooka", "in focus")


def test_a_name_two_agents_share_is_finished_by_the_focus() -> None:
    assert decide(named=[VOX, VOX2], focused="2") == ("vox 2", "in focus")
    assert decide(named=[VOX, VOX2], focused="3")[0] is None


def test_the_agent_in_focus_beats_one_that_just_spoke() -> None:
    spoke = Spoke("3", "question", 5)
    assert decide(spoke=spoke, focused="5") == ("pooka", "in focus")


@pytest.mark.parametrize(
    ("kind", "ago", "reached"),
    [
        ("question", 30, "travel"),
        ("question", 31, None),
        ("update", 8, "travel"),
        ("update", 9, None),
        ("update", 0, "travel"),
    ],
)
def test_who_just_spoke_gets_the_words_inside_its_window(
    kind: str, ago: float, reached: str | None
) -> None:
    assert decide(spoke=Spoke("3", kind, ago))[0] == reached


def test_the_windows_are_settings() -> None:
    rules = Routing(question_target_seconds=60, update_target_seconds=2)
    assert decide(spoke=Spoke("3", "question", 50), rules=rules)[0] == "travel"
    assert decide(spoke=Spoke("3", "update", 3), rules=rules)[0] is None


def test_the_only_agent_asking_gets_the_words() -> None:
    assert decide(asking={"3"}) == ("travel", "only one asking")
    assert decide(asking={"3", "5"})[0] is None


def test_the_only_agent_running_gets_the_words() -> None:
    assert choose([TRAVEL], rules=RULES, asking=set()).why == "only one running"


def test_with_no_rule_deciding_vox_asks() -> None:
    target = choose(ALL, rules=RULES, asking=set())
    assert (target.agent, target.why, target.choices) == (None, "unsure", ALL)


def test_unsure_can_fall_back_to_the_last_agent_talked_to() -> None:
    rules = Routing(unsure="last")
    assert decide(last="4", rules=rules) == ("3d", "talked to last")


@pytest.mark.parametrize(
    ("switch", "kwargs"),
    [
        ("use_focus", {"focused": "5"}),
        ("use_just_spoke", {"spoke": Spoke("3", "update", 1)}),
        ("use_only_asking", {"asking": {"3"}}),
        ("spoken_names", {"named": [TRAVEL]}),
    ],
)
def test_each_rule_can_be_switched_off(switch: str, kwargs: dict[str, object]) -> None:
    assert decide(rules=Routing(**{switch: False}), **kwargs)[0] is None  # type: ignore[arg-type]
    assert decide(**kwargs)[0] is not None


def test_only_running_can_be_switched_off() -> None:
    rules = Routing(use_only_running=False)
    assert choose([TRAVEL], rules=rules, asking=set()).agent is None


def test_focus_is_joined_by_tty_pane_or_process() -> None:
    a = agent("a", "a", tty="ttys003")
    b = agent("b", "b", env={"HC_TERMINAL_ID": "w1-p2"})
    c = agent("c", "c", lineage=(100, 50, 7))
    d = agent("d", "d", lineage=(200, 50, 7))
    here = [a, b, c, d]
    assert agent_in_focus(Focus("x", tty="/dev/ttys003"), here) == a
    assert agent_in_focus(Focus("x", pane_id="w1-p2"), here) == b
    assert agent_in_focus(Focus("app", pid=7), [c]) == c


def test_focus_that_fits_several_agents_or_none_finds_no_agent() -> None:
    c = agent("c", "c", lineage=(100, 50, 7))
    d = agent("d", "d", lineage=(200, 50, 7))
    assert agent_in_focus(Focus("app", pid=7), [c, d]) is None
    assert agent_in_focus(Focus("app", pid=8), [c, d]) is None
    assert agent_in_focus(Focus("x", tty="ttys9"), [c]) is None
    assert agent_in_focus(Focus("x"), [c]) is None


def test_a_pane_the_terminal_names_is_never_matched_by_app_process() -> None:
    c = agent("c", "c", lineage=(100, 7))
    assert agent_in_focus(Focus("x", pane_id="p9", pid=7), [c]) is None


def test_a_terminal_that_tells_only_a_folder_finds_the_one_agent_in_it() -> None:
    travel = agent("a1", "travel", "/w/travel")
    pooka = agent("a2", "pooka", "/w/pooka")
    focus = Focus("ghostty", pane_id="G-1", folder="/w/pooka/")
    assert agent_in_focus(focus, [travel, pooka]) == pooka


def test_two_agents_in_the_focused_folder_leave_focus_to_the_routing_rules() -> None:
    first = agent("a1", "one", "/w/travel")
    second = agent("a2", "two", "/w/travel")
    focus = Focus("ghostty", pane_id="G-1", folder="/w/travel")
    assert agent_in_focus(focus, [first, second]) is None


def test_a_tty_beats_the_folder() -> None:
    first = agent("a1", "one", "/w/travel", tty="ttys003")
    second = agent("a2", "two", "/w/travel", tty="ttys004")
    focus = Focus("iterm2", tty="/dev/ttys004", folder="/w/travel")
    assert agent_in_focus(focus, [first, second]) == second
