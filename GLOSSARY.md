# vox

Local voice dictation: speech in, text out, on the person's own machine, usable by people and by agents.

## Language

**Dictation**:
One cycle of capturing speech, transcribing it, and delivering the resulting text.
_Avoid_: Recording, transcription (for the whole cycle)

**Engine**:
The cross-platform library that performs **Dictation**; every **Surface** is built on it.
_Avoid_: Core, backend, SDK

**Surface**:
Anything a person or an agent uses vox through, built on the **Engine**: the CLI, the desktop app, the agent interface.
_Avoid_: Frontend, client, UI (for the general idea)
