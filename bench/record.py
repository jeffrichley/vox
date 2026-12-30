"""`just bench-record`: record the bench's 33 known-text lines with the real speech model.

Each line is shown, read aloud while a key is held (or between two presses of Enter),
transcribed with the real speech model, and scored. A good take is saved to the clip
folder with its text in `manifest.json`, which is what `just bench` loads. Saving is per
line, so running again carries on where the last run stopped.
"""

import contextlib
import json
import select
import sys
import threading
import wave
from pathlib import Path
from typing import Annotated, Protocol, TextIO

import typer

from bench import LONG_LIMIT_SECONDS, word_error_rate
from vox.audio import SoundDeviceAudioIn
from vox.connection import vox_home
from vox.engine import (
    SAMPLE_RATE,
    AccessibilityPermissionError,
    AudioIn,
    Hotkeys,
    MicPermissionError,
    SpeechToText,
    VoiceDetector,
)
from vox.models import ensure_speech_model, ensure_voice_model
from vox.speech import SherpaSpeechToText, SherpaVoiceDetector

app = typer.Typer(add_completion=False, help="Record the bench's known-text lines.")
DEFAULT_CLIPS = Path(__file__).parent / "clips"
DICTATION_KEY = "right_command"
MIN_SECONDS = 0.3
"""A take shorter than this is a slip of the key, not a reading."""
POLL_SECONDS = 0.05

_READ = {
    "short": [
        "Run the tests again.",
        "Commit that and push it.",
        "Show me the diff.",
        "Why did CI fail?",
        "Open the pull request.",
        "Yes, that looks good, keep going.",
        "Close the pop-up first.",
        "Restart the daemon.",
    ],
    "medium": [
        "Rename the config loader, then update every import that still points at the old module.",
        "Run pytest on the parser tests only, and stop at the first failure.",
        "The regex matches too much, so make it non-greedy and add a test for an empty string.",
        "Make the fetch function async, and await both calls at the same time instead of one after the other.",
        "Check whether the webhook retries when the server returns a five hundred error.",
        "Add a dry run flag to the CLI that prints what it would delete without deleting anything.",
        "The Docker image is too big, so find out which layer adds the most and tell me before you change it.",
        "Use ruff and mypy on the files you touched, and fix whatever they complain about.",
        "Write a SQL query that counts new users per week, and put an index on the created at column.",
        "Rebase my branch on main, and if there is a merge conflict, show me both sides before you pick one.",
    ],
    "long": [
        "I want the Inbox to survive a restart. Right now the messages live in memory, so when the daemon stops we lose everything that was not delivered. Write each message to disk before you send it, mark it as read after delivery, and load whatever is left when the process starts again.",
        "Look at how we handle errors in the API client. Some functions raise an exception, some return None, and one of them just logs and carries on. Pick one approach, tell me which one and why, and then list the places that would have to change, but do not edit anything yet.",
        "The settings page feels slow when you open it the first time. I think it loads the whole JSON file and then renders every row. Measure it first, then try loading only what is on the screen, and compare the two numbers so we know whether it was worth it.",
        "Before we release, go through the README as if you had never seen this project. Follow the install steps in a clean folder, write down every place where you had to guess, and send me that list. Do not fix the wording yet, because I want to see the problems first.",
    ],
    "very_long": [
        "Here is what I am thinking for the next version. The app should sit in the menu bar and stay out of the way until I press the key. When I hold it, I want a small indicator near the cursor, so I know it is listening, and when I let go the text should just be there. If an agent is waiting for an answer, show me the question and who is asking, and let me answer from wherever I am. I do not want to switch windows for that. Start with a plan, keep it short, and tell me which part you are least sure about, because that is the part we should prototype first.",
        "Something strange is going on with the nightly job. It passed for two weeks, then it failed on Monday, passed on Tuesday, and failed again last night. The log says the token expired, but the token is supposed to refresh every hour, so either the refresh is not running or it runs too late. Check the cron schedule, check the time zone, and look at what changed in the repo on Sunday. If you find the cause, explain it to me in plain words before you change anything, and then write a test that fails without the fix.",
        "Let us talk about how we test this. I do not want a hundred tiny tests that only repeat the code. I want a few that act like a real person, so start the program, send it some input, and check what comes out. Where we talk to the network, use a fake server instead of mocking every function. Keep the whole suite under a minute, because otherwise nobody runs it. If a test is flaky, do not just retry it, find out why. And when you are done, show me one bug that the old tests would have missed and the new ones catch.",
    ],
}
_ASKED = [
    "What did you work on today?",
    "Think of a bug that annoyed you lately. What happened?",
    "When would you rather type than talk to an agent?",
    "What bothers you most about FluidVoice?",
    "What made vox feel good, or bad, so far?",
    "How should vox let you know that an agent has a question?",
    "Should the mic open by itself when an agent asks something? Why, or why not?",
    "Tell an agent, in your own words, to build a small feature you want in vox.",
]


class Line:
    """One line to record: read aloud, or a question answered in the speaker's own words."""

    def __init__(self, id: str, kind: str, text: str, *, asked: bool) -> None:
        """A line called `id` of `kind` with `text`; `asked` marks a question to answer."""
        self.id = id
        self.kind = kind
        self.text = text
        self.asked = asked

    @property
    def file(self) -> str:
        """The clip's file name in the folder."""
        return f"{self.id}.wav"


LINES: tuple[Line, ...] = (
    *(
        Line(f"{kind}-{n}", kind, text, asked=False)
        for kind, texts in _READ.items()
        for n, text in enumerate(texts, 1)
    ),
    *(
        Line(f"question-{n}", "question", text, asked=True)
        for n, text in enumerate(_ASKED, 1)
    ),
)


class Taker(Protocol):
    """Records one take, from the start the speaker signals to the stop they signal."""

    def take(self) -> bytes:
        """The audio of one take; raises EOFError when the speaker is done."""
        ...


class Console(Protocol):
    """What the speaker sees and answers."""

    def say(self, text: str) -> None:
        """Show `text`."""
        ...

    def ask(self, prompt: str) -> str:
        """Show `prompt` and return the line typed; raises EOFError when input ends."""
        ...


class Recorder:
    """Walks the lines not yet saved, one take at a time, saving each good one."""

    def __init__(  # noqa: PLR0913, PLR0917 - one collaborator each; bundling them hides the seams
        self,
        folder: Path,
        taker: Taker,
        voice_detector: VoiceDetector,
        speech_to_text: SpeechToText,
        console: Console,
        lines: tuple[Line, ...] = LINES,
    ) -> None:
        """Save the clips of `lines` into `folder`, recorded by `taker`."""
        self.folder = folder
        self.taker = taker
        self.voice_detector = voice_detector
        self.speech_to_text = speech_to_text
        self.console = console
        self.lines = lines

    def run(self) -> int:
        """Record every line not yet saved; the number saved now. Ends at `q` or no input."""
        saved = 0
        with contextlib.suppress(EOFError, _Quit):
            for number, line in enumerate(self.lines, 1):
                if line.file in self._manifest():
                    continue
                saved += self._record(line, number)
        return saved

    def done(self) -> int:
        """How many of the lines are saved, from this run or an earlier one."""
        saved = self._manifest()
        return sum(line.file in saved for line in self.lines)

    def _manifest(self) -> dict[str, str]:
        path = self.folder / "manifest.json"
        return json.loads(path.read_text()) if path.exists() else {}

    def _record(self, line: Line, number: int) -> int:
        while True:
            self._show(line, number)
            audio = self.taker.take()
            heard = self._heard(audio)
            if heard is None:
                continue
            self.console.say(f"heard: {heard}")
            if not line.asked:
                self.console.say(
                    f"word error rate: {word_error_rate(line.text, heard):.0%}"
                )
            answer = self.console.ask(self._options(line)).strip()
            while answer and not line.asked and answer.lower() not in ("r", "s", "q"):
                answer = self.console.ask(
                    self._options(line)
                ).strip()  # only the letters
            if answer.lower() == "r":
                continue
            if answer.lower() == "s":
                return 0
            if answer.lower() == "q":
                raise _Quit
            self._save(line, audio, answer or (heard if line.asked else line.text))
            return 1

    def _show(self, line: Line, number: int) -> None:
        header = f"\n{number}/{len(self.lines)} {line.kind}"
        if line.asked:
            self.console.say(
                f"{header}: QUESTION, DON'T READ IT ALOUD, ANSWER IT\n  {line.text}"
            )
        else:
            self.console.say(f"{header}: read aloud\n  {line.text}")

    @staticmethod
    def _options(line: Line) -> str:
        if line.asked:
            return "Enter = heard right, or type what you said; r = redo, s = skip, q = quit: "
        return "Enter = save, r = redo (you misread it), s = skip, q = quit: "

    def _heard(self, audio: bytes) -> str | None:
        """What the model heard, or None (after saying why) when the take is unusable."""
        seconds = len(audio) / 2 / SAMPLE_RATE
        if seconds < MIN_SECONDS:
            self.console.say("too short, try again")
            return None
        if seconds > LONG_LIMIT_SECONDS:
            self.console.say(
                f"longer than {LONG_LIMIT_SECONDS:g} s, say it faster or try again"
            )
            return None
        speech = self.voice_detector.speech_only(audio)
        if not speech:
            self.console.say("no speech heard, try again")
            return None
        return self.speech_to_text.transcribe(speech)

    def _save(self, line: Line, audio: bytes, text: str) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        with wave.open(str(self.folder / line.file), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(SAMPLE_RATE)
            wav.writeframes(audio)
        manifest = self._manifest()
        manifest[line.file] = text
        temporary = self.folder / "manifest.json.tmp"
        temporary.write_text(json.dumps(manifest, indent=2) + "\n")
        temporary.replace(self.folder / "manifest.json")


class _Quit(Exception):  # noqa: N818 - control flow inside `run`, never escapes
    """The speaker typed `q`."""


class TerminalConsole:
    """The terminal: prints, and reads a line with `input`."""

    def say(self, text: str) -> None:
        """Print `text`."""
        typer.echo(text)

    def ask(self, prompt: str) -> str:
        """Read a line after `prompt`."""
        return input(prompt)


class KeyOrEnterTaker:
    """One take, held while the dictation key is down, or between two presses of Enter."""

    def __init__(
        self,
        audio_in: AudioIn,
        hotkeys: Hotkeys,
        console: Console,
        stdin: TextIO | None = None,
    ) -> None:
        """Record from the open `audio_in`, started by `hotkeys` or Enter on `stdin`."""
        self._audio_in = audio_in
        self._console = console
        self._stdin = stdin or sys.stdin
        self._down = threading.Event()
        self._up = threading.Event()
        try:
            hotkeys.listen(self._on_key)
        except AccessibilityPermissionError:
            console.say(
                "keys are not allowed here, so press Enter to start and again to stop"
            )

    def _on_key(self, key: str, down: bool) -> None:
        if key == DICTATION_KEY:
            (self._down if down else self._up).set()

    def _enter(self, wait: float) -> bool:
        """Whether Enter was pressed within `wait` seconds (a line is read)."""
        ready, _, _ = select.select([self._stdin], [], [], wait)
        if not ready:
            return False
        if not self._stdin.readline():
            raise EOFError
        return True

    def take(self) -> bytes:
        """Wait for a start, record until the matching stop, and hand over the audio."""
        self._down.clear()
        self._up.clear()
        self._console.say(
            "  hold right Command and read it, or press Enter, read it, Enter again"
        )
        while not self._down.is_set() and not self._enter(POLL_SECONDS):
            pass
        by_key = self._down.is_set()
        self._audio_in.start()
        while not (self._up.is_set() if by_key else self._enter(POLL_SECONDS)):
            pass
        self._wait_for_delivery()
        self._audio_in.stop()
        return self._audio_in.read()

    def _wait_for_delivery(self) -> None:
        threading.Event().wait(self._audio_in.delivery_delay())


def audio_in_for(mic: str | None) -> AudioIn:
    """The real mic: the one whose name contains `mic`, the system's default if None."""
    return SoundDeviceAudioIn(mic)


def open_mic(mic: str | None) -> AudioIn:
    """The real mic, open; a name that fits no mic or several, or a refusal, ends the run."""
    audio_in = audio_in_for(mic)
    try:
        audio_in.open()
    except (ValueError, MicPermissionError) as error:
        typer.echo(f"cannot open the mic {mic or '(default)'}: {error}")
        raise typer.Exit(1) from error
    return audio_in


def build_session(folder: Path, mic: str | None) -> Recorder:
    """A Recorder on the real mic, models and keys; loads the speech model."""
    from vox.mac import MacHotkeys  # noqa: PLC0415 - the Mac's frameworks load only when recording

    models = vox_home() / "models"
    ensure_voice_model(models)
    ensure_speech_model(models)
    voice_detector = SherpaVoiceDetector(models)
    speech_to_text = SherpaSpeechToText(models)
    typer.echo("loading the speech model...")
    voice_detector.prepare()
    speech_to_text.prepare()
    audio_in = open_mic(mic)
    console = TerminalConsole()
    taker = KeyOrEnterTaker(audio_in, MacHotkeys(), console)
    return Recorder(folder, taker, voice_detector, speech_to_text, console)


@app.command()
def record(
    clips: Annotated[
        Path, typer.Option(help="The clip folder to save into.")
    ] = DEFAULT_CLIPS,
    mic: Annotated[
        str | None,
        typer.Option(help="Part of the mic's name; the Mac's default if left out."),
    ] = None,
) -> None:
    """Record the 33 lines for `just bench`; run again to carry on where you stopped."""
    session = build_session(clips, mic)
    saved = session.run()
    typer.echo(
        f"saved {saved} now, {session.done()} of {len(session.lines)} in {clips}"
    )


if __name__ == "__main__":
    app()
