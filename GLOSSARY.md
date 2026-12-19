# vox

Local voice between people and their agents, on the person's own machine: the person's speech in as text, and agent text out as speech.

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

**Voice reply**:
An agent's text, spoken aloud to the person by vox.
_Avoid_: TTS, readout

**Conversation**:
A running, full-duplex exchange between a person and an agent, made of **Dictations** and **Voice replies**, where either side can speak at any time.
_Avoid_: Session, chat, call

**Barge-in**:
The person starting to speak during a **Voice reply**, which cuts the reply off.
_Avoid_: Interrupt (as the term)

**Inbox**:
Where **Dictations** addressed to one agent wait until that agent next picks them up, so the person can speak to an agent at any time, even while it is working.
_Avoid_: Queue, mailbox
