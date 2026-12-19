#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = ["numpy", "sherpa-onnx", "sounddevice", "pyobjc-framework-Quartz", "pyobjc-framework-Cocoa", "pyobjc-framework-ApplicationServices"]
# ///
"""PROTOTYPE, throwaway. A guided set of Dictations with known text: speed and accuracy.

./drill.py               run it; stop any time with Ctrl-C and it resumes where you left off
./drill.py --save-audio  also keep the recordings, on this Mac only, to compare models later
./drill.py --quick       only the 18 short and medium lines, about 4 minutes
./drill.py --mic MacBook use a mic by part of its name, whatever the Mac's default is
./drill.py --run NAME    a separate try, for example another mic
./drill.py report        the numbers so far

Quit daemon.py first: both listen to the same keys.
"""

import json
import os
import queue
import re
import sys
import threading
import time
import wave
from pathlib import Path

import numpy as np
import sounddevice as sd

sys.path.insert(0, str(Path(__file__).parent))
import daemon as dm
from daemon import DIM, GREEN, OFF, RED, YELLOW

# --run NAME keeps a second try apart from the first
RUN = sys.argv[sys.argv.index("--run") + 1] if "--run" in sys.argv else ""
OUT = dm.vox.HOME / ("drill" + (f"-{RUN}" if RUN else ""))
LOG = OUT / "drill.jsonl"

# {braces} mark the terms that are scored on their own.
READ = {
    "short": [
        "Run the tests again.",
        "Commit that and push it.",
        "Show me the {diff}.",
        "Why did {CI} fail?",
        "Open the {pull request}.",
        "Yes, that looks good, keep going.",
        "Close the {pop-up} first.",
        "Restart the {daemon}.",
    ],
    "medium": [
        "Rename the {config} loader, then update every {import} that still points at the old {module}.",
        "Run {pytest} on the {parser} tests only, and stop at the first failure.",
        "The {regex} matches too much, so make it {non-greedy} and add a test for an empty string.",
        "Make the fetch function {async}, and {await} both calls at the same time instead of one after the other.",
        "Check whether the {webhook} retries when the server returns a five hundred error.",
        "Add a {dry run} flag to the {CLI} that prints what it would delete without deleting anything.",
        "The {Docker} image is too big, so find out which {layer} adds the most and tell me before you change it.",
        "Use {ruff} and {mypy} on the files you touched, and fix whatever they complain about.",
        "Write a {SQL} query that counts new users per week, and put an {index} on the created at column.",
        "{Rebase} my branch on main, and if there is a {merge conflict}, show me both sides before you pick one.",
    ],
    "long": [
        "I want the {Inbox} to survive a restart. Right now the messages live in memory, so when the {daemon} stops we lose everything that was not delivered. Write each message to disk before you send it, mark it as read after delivery, and load whatever is left when the process starts again.",
        "Look at how we handle errors in the {API} client. Some functions raise an {exception}, some return {None}, and one of them just logs and carries on. Pick one approach, tell me which one and why, and then list the places that would have to change, but do not edit anything yet.",
        "The settings page feels slow when you open it the first time. I think it loads the whole {JSON} file and then renders every row. Measure it first, then try loading only what is on the screen, and compare the two numbers so we know whether it was worth it.",
        "Before we release, go through the {README} as if you had never seen this project. Follow the install steps in a clean folder, write down every place where you had to guess, and send me that list. Do not fix the wording yet, because I want to see the problems first.",
    ],
    "very long": [
        "Here is what I am thinking for the next version. The app should sit in the menu bar and stay out of the way until I press the key. When I hold it, I want a small indicator near the cursor, so I know it is listening, and when I let go the text should just be there. If an {agent} is waiting for an answer, show me the question and who is asking, and let me answer from wherever I am. I do not want to switch windows for that. Start with a plan, keep it short, and tell me which part you are least sure about, because that is the part we should {prototype} first.",
        "Something strange is going on with the nightly job. It passed for two weeks, then it failed on Monday, passed on Tuesday, and failed again last night. The {log} says the {token} expired, but the {token} is supposed to refresh every hour, so either the refresh is not running or it runs too late. Check the {cron} schedule, check the {time zone}, and look at what changed in the {repo} on Sunday. If you find the cause, explain it to me in plain words before you change anything, and then write a test that fails without the fix.",
        "Let us talk about how we test this. I do not want a hundred tiny tests that only repeat the code. I want a few that act like a real person, so start the program, send it some input, and check what comes out. Where we talk to the network, use a {fake server} instead of {mocking} every function. Keep the whole suite under a minute, because otherwise nobody runs it. If a test is {flaky}, do not just retry it, find out why. And when you are done, show me one bug that the old tests would have missed and the new ones catch.",
    ],
}
ASK = [
    "What did you work on today?",
    "Think of a bug that annoyed you lately. What happened?",
    "When would you rather type than talk to an agent?",
    "What bothers you most about FluidVoice?",
    "What made vox feel good, or bad, so far?",
    "How should vox let you know that an agent has a question?",
    "Should the mic open by itself when an agent asks something? Why, or why not?",
    "Tell an agent, in your own words, to build a small feature you want in vox.",
]
ITEMS = [
    {"id": f"{kind}-{n}", "kind": kind, "text": t}
    for kind, texts in [*READ.items(), ("question", ASK)] for n, t in enumerate(texts, 1)
]


def words(text: str) -> list[str]:
    text = text.lower().replace("\N{RIGHT SINGLE QUOTATION MARK}", "'").replace("-", " ")
    return re.sub(r"[^\w\s']", " ", text).split()


def errors(ref: list[str], hyp: list[str]) -> int:
    """Word edits (wrong, missing, extra) between what was said and what was heard."""
    row = list(range(len(hyp) + 1))
    for i, a in enumerate(ref, 1):
        prev, row[0] = row[0], i
        for j, b in enumerate(hyp, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (a != b))
    return row[-1]


def squash(text: str) -> str:
    return "".join(words(text)).replace("'", "")


def rows() -> list[dict]:
    """The last row of each item: a redo replaces the one before it."""
    if not LOG.exists():
        return []
    last = {}
    for line in LOG.read_text().splitlines():
        row = json.loads(line)
        last[row["id"]] = row
    return list(last.values())


class Drill(dm.Daemon):
    save = False
    kinds = (*READ, "question")

    def record(self) -> tuple[np.ndarray, float] | None:
        """Wait for one held-key Dictation. None if it was cancelled or too short."""
        while True:
            kind, at, _ = self.events.get()
            if kind == "start":
                self.start(at)
            elif kind == "cancel":
                self.close_mic()
                return None
            elif self.stream:
                audio = self.tail()
                return (audio, at) if len(audio) > dm.RATE * 0.3 and audio.any() else None

    def run(self) -> None:
        try:
            self.steps()
        except Exception as e:
            print(f"{RED}{type(e).__name__}: {e}{OFF}")
        finally:
            os._exit(0)

    def steps(self) -> None:
        done = {r["id"] for r in rows()}
        chosen = [i for i in ITEMS if i["kind"] in self.kinds]
        todo = [i for i in chosen if i["id"] not in done]
        n = 0
        while n < len(todo):
            item = todo[n]
            asking = item["kind"] == "question"
            plain = item["text"].replace("{", "").replace("}", "")
            count = f"\n{DIM}{len(chosen) - len(todo) + n + 1}/{len(chosen)} {item['kind']}{OFF}  "
            if asking:
                print(f"{count}{RED}QUESTION, DON'T READ IT ALOUD{OFF}\n  {plain}\n"
                      f"  {RED}Hold the key and say YOUR ANSWER, a few sentences.{OFF}")
            else:
                print(f"{count}{YELLOW}Read aloud:{OFF} {plain}")
            while not self.events.empty():
                self.events.get()
            got = self.record()
            if not got:
                self.close_mic()
                print(f"\r{DIM}nothing usable, try again{OFF}")
                continue
            audio, released = got
            t = time.perf_counter()
            heard = dm.transcribe(self.rec, audio)
            ready = time.perf_counter()
            self.close_mic()
            total = (ready - released) * 1000
            print(f"\r{GREEN if total < 500 else YELLOW}{total:4.0f} ms{OFF}  heard: {heard}")
            row = {
                "id": item["id"], "kind": item["kind"], "audio_s": round(len(audio) / dm.RATE, 2),
                "stt_ms": round((ready - t) * 1000, 1), "total_ms": round(total, 1),
                "mic_open_ms": round(self.mic_open_ms, 1), "heard": heard,
                "mic": sd.query_devices(dm.MIC, "input")["name"],
            }
            if asking:
                fix = input("Enter = all correct, r = redo, or type what you said: ").strip()
                said = fix or heard
            else:
                fix = input("Enter = next, r = redo (only if you misread it): ").strip()
                said = plain
            if fix.lower() == "r":
                continue
            row |= self.score(item, said, heard)
            if self.save:
                with wave.open(str(OUT / f"{item['id']}.wav"), "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(dm.RATE)
                    w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
            with open(LOG, "a") as f:
                f.write(json.dumps(row) + "\n")
            n += 1
        report()

    @staticmethod
    def score(item: dict, said: str, heard: str) -> dict:
        ref = words(said)
        terms = re.findall(r"\{(.+?)\}", item["text"])
        missed = [t for t in dict.fromkeys(terms) if squash(t) not in squash(heard)]
        return {"said": said, "words": len(ref), "errors": errors(ref, words(heard)),
                "terms": len(set(terms)), "missed": missed}


def report() -> None:
    data = rows()
    if not data:
        print("nothing recorded yet")
        return
    print(f"\n{len(data)} of {len(ITEMS)} done. Times are key release to text ready, before the paste.")
    print(f"{'':10} {'n':>3} {'audio s':>8} {'median ms':>10} {'max ms':>7} {'words':>6} {'wrong':>6}")
    for kind in [*READ, "question", "all"]:
        r = [x for x in data if kind in (x["kind"], "all")]
        if not r:
            continue
        ms, n_words, wrong = [x["total_ms"] for x in r], sum(x["words"] for x in r), sum(x["errors"] for x in r)
        print(f"{kind:10} {len(r):3} {np.median([x['audio_s'] for x in r]):8.1f} {np.median(ms):10.0f} "
              f"{max(ms):7.0f} {n_words:6} {100 * wrong / max(n_words, 1):5.1f}%")
    slow = sum(x["total_ms"] >= 500 for x in data)
    terms, missed = sum(x["terms"] for x in data), [m for x in data for m in x["missed"]]
    print(f"500 ms or slower: {slow} of {len(data)}")
    print(f"developer terms heard: {terms - len(missed)} of {terms}" + (f"; missed: {', '.join(missed)}" if missed else ""))
    for x in data:
        if x["errors"]:
            print(f"{DIM}{x['id']}{OFF}\n  said:  {x['said']}\n  heard: {x['heard']}")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    if "report" in sys.argv:
        return report()
    print("loading the speech model...")
    d = Drill(dm.load_model())
    d.save = "--save-audio" in sys.argv
    if "--quick" in sys.argv:
        d.kinds = ("short", "medium")
    dm.listen(d, d.run, "Hold right Command, read or answer out loud, let go. Talk the way you normally do.")


if __name__ == "__main__":
    main()
