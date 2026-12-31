import logging
from pathlib import Path

import pytest

from vox.settings import (
    ChangeEvent,
    SettingsError,
    SettingsStore,
    config_dir,
)


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "cfg" / "config.toml"


def test_no_file_runs_on_defaults_and_writes_version_1(path: Path) -> None:
    store = SettingsStore(path)
    assert store.current.speaking.voice == "anna"
    assert store.current.routing.question_target_seconds == 30
    assert store.error is None
    assert "version = 1" in path.read_text()


def test_every_section_exists(path: Path) -> None:
    sections = set(SettingsStore(path).current.model_dump())
    assert sections >= {
        "keys",
        "routing",
        "speaking",
        "questions",
        "inbox",
        "adapters",
        "engine",
        "daemon",
    }


def test_set_changes_value_and_keeps_comments(path: Path) -> None:
    path.parent.mkdir(parents=True)
    path.write_text('version = 1\n# my note\n[speaking]\nvoice = "anna"  # fav\n')
    store = SettingsStore(path)
    store.set("speaking.voice", "alba", who="cli")
    text = path.read_text()
    assert 'voice = "alba"' in text
    assert "# my note" in text
    assert "# fav" in text
    assert store.current.speaking.voice == "alba"


def test_set_into_a_missing_section_creates_it(path: Path) -> None:
    store = SettingsStore(path)
    store.set("inbox.waiting_call_seconds", 40, who="cli")
    assert SettingsStore(path).current.inbox.waiting_call_seconds == 40


def test_set_rejects_unknown_key_and_bad_value(path: Path) -> None:
    store = SettingsStore(path)
    with pytest.raises(SettingsError) as unknown:
        store.set("speaking.nope", 1, who="cli")
    assert unknown.value.kind == "unknown_setting"
    with pytest.raises(SettingsError) as bad:
        store.set("inbox.waiting_call_seconds", "soon", who="cli")
    assert bad.value.kind == "invalid_setting"
    assert store.current.inbox.waiting_call_seconds == 55


def test_adapters_accept_any_name_as_on_or_off(path: Path) -> None:
    store = SettingsStore(path)
    assert store.current.adapters.is_enabled("claude_code") is True
    store.set("adapters.claude_code", False, who="cli")
    assert store.current.adapters.is_enabled("claude_code") is False


def test_get_and_list_flatten_to_dotted_keys(path: Path) -> None:
    store = SettingsStore(path)
    assert store.get("keys.number_keys") is True
    assert store.flat()["speaking.order"] == ["questions", "focused", "oldest"]


def test_hand_edit_is_picked_up_and_notifies(path: Path) -> None:
    store = SettingsStore(path)
    seen: list[ChangeEvent] = []
    store.subscribe(seen.append)
    path.write_text('version = 1\n[speaking]\nvoice = "bob"\n')
    assert store.reload_if_changed() is True
    assert store.current.speaking.voice == "bob"
    assert [(e.key, e.new, e.who) for e in seen] == [
        ("speaking.voice", "bob", "hand edit")
    ]
    assert store.reload_if_changed() is False


def test_own_write_notifies_with_who_and_does_not_reload(path: Path) -> None:
    store = SettingsStore(path)
    seen: list[ChangeEvent] = []
    store.subscribe(seen.append)
    store.set("speaking.voice", "alba", who="agent Travel")
    assert [(e.old, e.new, e.who) for e in seen] == [("anna", "alba", "agent Travel")]
    assert store.reload_if_changed() is False
    assert len(seen) == 1


def test_unsubscribe_stops_notifications(path: Path) -> None:
    store = SettingsStore(path)
    seen: list[ChangeEvent] = []
    stop = store.subscribe(seen.append)
    stop()
    store.set("speaking.voice", "alba", who="cli")
    assert seen == []


def test_invalid_file_keeps_last_good_and_reports_error(path: Path) -> None:
    store = SettingsStore(path)
    store.set("speaking.voice", "alba", who="cli")
    path.write_text("version = 1\n[speaking]\nvoice = 5\n")
    store.reload_if_changed()
    assert store.current.speaking.voice == "alba"
    assert store.error is not None
    assert "speaking.voice" in store.error
    path.write_text("not = [valid")
    store.reload_if_changed()
    assert store.error is not None
    assert store.current.speaking.voice == "alba"
    path.write_text('version = 1\n[speaking]\nvoice = "ok"\n')
    store.reload_if_changed()
    assert store.error is None
    assert store.current.speaking.voice == "ok"


def test_invalid_file_at_start_runs_on_defaults_with_error(path: Path) -> None:
    path.parent.mkdir(parents=True)
    path.write_text("[[[")
    store = SettingsStore(path)
    assert store.error is not None
    assert store.current.speaking.voice == "anna"


def test_set_refuses_while_file_is_invalid(path: Path) -> None:
    path.parent.mkdir(parents=True)
    path.write_text("[[[")
    store = SettingsStore(path)
    with pytest.raises(SettingsError) as refused:
        store.set("speaking.voice", "alba", who="cli")
    assert refused.value.kind == "settings_invalid"
    assert path.read_text() == "[[["


def test_file_without_version_is_migrated_to_1(path: Path) -> None:
    path.parent.mkdir(parents=True)
    path.write_text('# mine\n[speaking]\nvoice = "bob"\n')
    store = SettingsStore(path)
    assert store.current.speaking.voice == "bob"
    text = path.read_text()
    assert "version = 1" in text
    assert "# mine" in text


def test_an_edit_read_while_half_saved_is_not_written_over(path: Path) -> None:
    store = SettingsStore(path)
    with path.open("w") as saving:  # an editor empties the file, then writes it
        store.reload_if_changed()
        saving.write('version = 1\n[speaking]\nvoice = "bob"\n')
    store.reload_if_changed()
    assert store.current.speaking.voice == "bob"


def test_newer_file_warns_about_unknown_keys_instead_of_rejecting(
    path: Path,
) -> None:
    path.parent.mkdir(parents=True)
    path.write_text(
        'version = 2\nshiny = 1\n[speaking]\nvoice = "bob"\nglow = true\n'
        "[future]\nx = 1\n"
    )
    store = SettingsStore(path)
    assert store.error is None
    assert store.current.speaking.voice == "bob"
    joined = " ".join(store.warnings)
    assert "shiny" in joined
    assert "speaking.glow" in joined
    assert "future" in joined
    assert "version" in joined


def test_restart_only_settings_say_so_and_do_not_apply(path: Path) -> None:
    store = SettingsStore(path)
    assert store.restart_only("engine.speech_model") is True
    assert store.restart_only("daemon.socket") is True
    assert store.restart_only("speaking.voice") is False
    store.set("engine.speech_model", "big", who="cli")
    assert store.pending_restart() == ["engine.speech_model"]


def test_every_change_is_logged_with_who(
    path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    store = SettingsStore(path)
    with caplog.at_level(logging.INFO, logger="vox.settings"):
        store.set("speaking.voice", "alba", who="agent Travel")
    assert "speaking.voice" in caplog.text
    assert "agent Travel" in caplog.text


def test_config_dir_override_and_os_defaults(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("VOX_CONFIG_HOME", str(tmp_path))
    assert config_dir() == tmp_path
    monkeypatch.delenv("VOX_CONFIG_HOME")
    assert config_dir().name == "vox"
