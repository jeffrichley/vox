# vox

Local voice between people and their agents, on the person's own machine: the person's speech in as text, and agent text out as speech.

## Language

**Dictation**:
One cycle of capturing speech, transcribing it, and delivering the resulting text.
_Avoid_: Recording, transcription (for the whole cycle)

**Engine**:
The cross-platform library that performs **Dictation**; the **Daemon** runs it for every **Surface**.
_Avoid_: Core, backend, SDK

**Daemon**:
The one background process per person that runs the **Engine** and alone holds the microphone; every **Surface** talks to it.
_Avoid_: Server, service, backend

**Surface**:
Anything a person or an agent uses vox through, by talking to the **Daemon**: the CLI, the desktop app, the agent interface.
_Avoid_: Frontend, client, UI (for the general idea)

**Voice reply**:
A **Question** or a short update from an agent, spoken aloud to the person by vox.
_Avoid_: TTS, readout

**Conversation**:
A running, full-duplex exchange between a person and an agent, made of **Dictations** and **Voice replies**, where either side can speak at any time.
_Avoid_: Session, chat, call

**Capture**:
The part of a **Dictation** that reads the mic while the key is held, cuts the audio into speech segments at the person's pauses and transcribes each as it finishes, so only the last words wait for key release.
_Avoid_: Recording, streaming

**Barge-in**:
The person starting to speak, or pressing a dictation key, during a **Voice reply**, which cuts the reply off.
_Avoid_: Interrupt (as the term)

**Inbox**:
Where **Dictations** addressed to one agent wait until they are delivered to it, so the person can speak to an agent at any time, even while it is working.
_Avoid_: Queue, mailbox

**Question**:
Something an agent asks the person, which waits until the person answers, the agent withdraws it, or it times out.
_Avoid_: Request, prompt, ask (as a noun)

**Harness adapter**:
The piece of vox for one agent harness that registers its sessions with the **Daemon** and delivers their **Inbox** messages.
_Avoid_: Integration, plugin, connector (for the general idea)

**Terminal adapter**:
The piece of vox for one terminal that tells the **Daemon** which agent is in focus.
_Avoid_: Integration, focus provider
