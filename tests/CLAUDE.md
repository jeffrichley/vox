# Tests

The rules every test is written and reviewed against. A breach is a review finding;
cite the rule by its bold name. They sit on the handbook's `testing.md`, whose two house
rules hold here: **never test third-party code**, and **every layer alone with its
neighbours mocked or faked, then integration on top**.

- **Test each deep module at its interface.** Logic is tested alone through its
  module's public interface, its neighbours faked; helpers below that interface stay
  free to change.
- **Drive the CLI for integration.** On top, a test runs `vox` through the `cli`
  fixture and observes what a user could: the exit code, the output, the files written.
  (clippers#50)
- **Assert on meaning, not prose.** Pin the fact a user relies on: an exit code, a
  refusal's kind, a value in a file or in `--json` output. When text is the fact, match
  the shortest fragment that identifies it (a command name, a key), never a sentence.
  Rewording a message or restyling output leaves every test green.
- **A refusal is pinned by its identity.** Assert a refusal's exit code or error kind;
  its one-line message is for people. A refusal with no identity a test can hold gets
  one in the PR that tests it.
- **The environment is pinned once.** `conftest.py` fixes colour, terminal width and
  CI detection for the whole suite, so output reads the same on a laptop and in CI. A
  test that needs a different environment sets it with `monkeypatch`, inside that test.
  Typer colouring help under `GITHUB_ACTIONS` broke CI and nothing else. (clippers#50)
- **Fixtures first.** Look in `conftest.py` and `helpers.py` before writing setup.
  Setup a second test needs becomes a fixture in `conftest.py`. A builder or a double
  goes in `tests/helpers.py`. Temp dirs come from `tmp_path`, env changes from
  `monkeypatch`. A helper wanted from another test file moves to one of those homes
  and both files import it. A test body holds only what makes its case different.
  (stagehand#159)
- **Every spec line gets a test, the "unchanged" lines too.** A ticket sentence that
  says what must happen, or what must still happen, is pinned by a test that would fail
  without it. A test covers what its name says, and its name is its docstring.
  (stagehand#156, stagehand#161)
