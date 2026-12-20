# PROTOTYPE: speak to Claude Code

Several agents at once: see `ROUTING.md`.

Throwaway code for [Prototype the speak-to-Claude-Code loop](https://github.com/jeffrichley/vox/issues/94). Never merged. Mac with Apple Silicon only.

Needs [uv](https://docs.astral.sh/uv/) and Claude Code. Everything runs on your machine. Audio is not saved, unless you run the drill with `--save-audio`. Messages to an agent, Questions and timings are kept in `~/.vox-prototype-wipe-me`.

```sh
git clone -b prototype/speak-loop https://github.com/jeffrichley/vox.git vox-prototype
cd vox-prototype/prototypes/speak-loop
./daemon.py                              # terminal 1; downloads a 488 MB model once
claude --plugin-dir "$PWD/plugin"        # terminal 2, from any project (use the full path there)
```

macOS asks for Microphone, Input Monitoring and Accessibility for your terminal app. Allow them, then quit and reopen the terminal.

| Hold, talk, let go | What happens |
|---|---|
| right Command | pastes at the cursor |
| right Option | pastes, then presses Enter |
| both | goes to the agent, even while it works; answers the oldest Question if there is one |

Pressing any other key while holding cancels.

Pressing a key while vox speaks cuts it off.

## Claude talks back

For [Prototype Claude Code speaking through vox](https://github.com/jeffrichley/vox/issues/104). Claude speaks its Questions, and short updates when long work is done or it is stuck. After a Question the mic opens by itself: two rising tones mean talk, two falling tones mean it stopped listening. Stop talking for 1.5 s to send.

| Option of `daemon.py` | |
|---|---|
| `--voice anna` | a stock voice, a `.wav` to clone, or a saved `.safetensors` voice |
| `--no-open-mic` | don't open the mic after a Question |
| `--pause 1.5` | how long a silence ends your answer |

`./voices.py` plays the stock voices so you can pick one. `plugin/bin/vox mute` and `unmute` stop and resume speaking. `plugin/bin/vox stats` lists everything that was spoken.

Voice: [Pocket TTS](https://github.com/kyutai-labs/pocket-tts) by Kyutai (MIT code, CC BY 4.0 model). Cloning needs its terms accepted on Hugging Face. A cloned voice is saved in `~/.vox-prototype-wipe-me/voices`, never in this repo.

Try: "Ask me by voice what to name the function, and keep working on the tests meanwhile."

`plugin/bin/vox stats` shows your latency and how many Dictations you made each day.

## The drill

`./drill.py` walks you through 33 Dictations, short to very long, and scores speed, wrong words and developer terms. Quit `daemon.py` first: both listen to the same keys. Ctrl-C stops it, and running it again resumes. `./drill.py report` shows the numbers. `--quick` is a 4-minute version, `--mic MacBook` picks a mic by name (also for `daemon.py`), and `--run NAME` keeps a separate try. What it heard is kept in `~/.vox-prototype-wipe-me/drill`; `--save-audio` keeps the recordings there too, to try other speech models on the same voice.
