import os
import sys

import pytest

from vox.engine import Focus, NoProcesses
from vox.processes import PsProcesses
from vox.terminals import GenericTerminal, terminal_adapters


def test_the_generic_terminal_reports_the_front_app_and_no_pane() -> None:
    assert GenericTerminal(lambda: 42).focused() == Focus(kind="app", pid=42)


def test_the_generic_terminal_reports_nothing_when_the_front_app_is_unknown() -> None:
    assert GenericTerminal(lambda: None).focused() is None


def test_the_generic_fallback_comes_last_in_the_shipped_list() -> None:
    assert terminal_adapters(lambda: None)[-1].name == "generic"


def test_a_process_with_no_process_tree_stands_alone() -> None:
    assert NoProcesses().lineage(5) == [5]


@pytest.mark.skipif(sys.platform == "win32", reason="walks the tree with ps")
def test_a_processs_lineage_runs_from_itself_up_through_its_parent() -> None:
    chain = PsProcesses().lineage(os.getpid())
    assert chain[0] == os.getpid()
    assert chain[1] == os.getppid()


def test_the_real_query_runner_gives_nothing_for_a_missing_tool() -> None:
    from vox.terminal_query import run_query

    assert run_query(["vox-no-such-tool-135"]) is None


def test_the_real_query_runner_gives_output_or_nothing_by_exit_code() -> None:
    from vox.terminal_query import run_query

    assert run_query([sys.executable, "-c", "print('ok')"]) == "ok\n"
    assert run_query([sys.executable, "-c", "raise SystemExit(1)"]) is None
