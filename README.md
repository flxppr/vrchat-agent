# vrchat-agent

An AI that hangs out in VRChat. It walks up to people, listens, talks back with a real voice, and uses its avatar's face and gestures to react.

It's the sibling of [gmod-agent](https://github.com/360900/gmod-agent). That project plays Garry's Mod TTT; this one plays the social game. In VRChat the conversation is the gameplay, so most of the work goes into hearing well, answering fast, and being good company.

> **Status: M1 in progress.** Moving, turning, chatting and the panic stop work over OSC, from a desktop menu (`vrchat-agent.exe`) or the command line. The voice loop (hear, transcribe, speak) works with a fixed reply; there's no AI yet. [docs/DESIGN.md](docs/DESIGN.md) has the plan, the VRChat facts it rests on, and the build order.

## What it should have

**Body**

- Movement through VRChat's built-in OSC: walk, strafe, turn, run, jump. These aren't faked keypresses, so the window doesn't need focus. That still has to be confirmed (see the design doc).
- Social movement: walk to whoever is talking, face them, keep a polite distance, follow when invited, wander when nobody is around.
- A panic stop that halts all input and mutes the mic straight away.

**Voice**

- Hears the instance by capturing VRChat's own audio (not YouTube or other apps) and transcribing it locally.
- Speaks through text-to-speech sent to a virtual audio cable, which VRChat uses as the microphone. Optional voice conversion (RVC) gives it a character voice.
- It doesn't hear itself: VRChat doesn't play your own mic back, and only VRChat is captured.
- Lets people interrupt it, and stops talking when they do.
- Falls back to the chatbox (144 characters) when voice isn't an option, and shows the typing indicator while it thinks.

**Eyes**

- Window capture that works while VRChat is in the background.
- Local detection of players and their nameplates, so it knows who is in front of it and who is speaking.

**Avatar**

- Drives avatar parameters over OSC: expressions, gestures and toggles.
- Ships a parameter set (`Mood`, `Emote`, `Talking`) that any avatar can add, so the AI can smile, wave or look confused on cue.

**Brain**

- Event driven: the model runs when someone speaks to it, not on a timer. Idle behaviour is plain code.
- A personality file and a per-player memory, so it remembers people between sessions.
- Cheap by default: a small model for chat and an optional local model for the eyes. There's an hourly token budget with a hard cap.

**Operator panel**

- A local page with the live transcript, what the AI is about to say, token spend, and a kill switch.

**Rules it follows**

- Runs on its own account and says it's an AI in its name and status.
- Keeps transcripts only, never recordings, and deletes them after a set number of days.
- Leaves people alone when they ask, and stops following anyone who walks away.

## Requirements (planned)

- Windows 10 or 11 and VRChat on desktop, with OSC turned on (Action Menu > OSC > Enabled).
- Python 3.11+.
- A virtual mic: Voicemod, VB-CABLE or Virtual Audio Cable. VRChat set to push-to-talk.
- An NVIDIA GPU, recommended for local speech recognition and vision.
- A Claude account or API key for the brain.

## Control menu (vrchat-agent.exe)

A desktop window to run the agent from, no terminal needed:

- **Move:** forward, back, strafe left and right by a distance (walk or run), turn 45, 90 or 180 degrees, jump, or type a line like `go 3; turn 90; go -1`.
- **Voice:** pick a voice, start or stop the voice loop, or type a line for it to say out loud with push-to-talk.
- **Chatbox:** send text (long text goes out in 144-character pages) and toggle the typing indicator.
- **Stop and Panic:** Panic also releases push-to-talk and cuts the voice. Ctrl+Alt+End does the same from any window, and Esc in the menu stops moving.
- **Status and transcript:** VRChat's connection, the voice loop, the mic and the running move, with a live transcript of everything heard, said and done.

Build it once:

```powershell
.venv\Scripts\pip install -e .[build]
.venv\Scripts\python tools\build_exe.py
```

The menu is then `dist\vrchat-agent\vrchat-agent.exe`. Keep the whole `dist\vrchat-agent` folder together, because the .exe loads its libraries from there. The speech models aren't inside: they download once on first use, or are reused from gmod-agent. Without building, `.venv\Scripts\vrchat-agent-menu` opens the same window.

## Try M0

No AI and no tokens: this only drives the body over OSC. Turn OSC on in VRChat first (Action Menu > Options > OSC > Enabled).

```powershell
py -3.13 -m venv .venv
.venv\Scripts\pip install -e .[dev]
.venv\Scripts\vrchat-agent go 2
.venv\Scripts\vrchat-agent go 2 --back --run
.venv\Scripts\vrchat-agent turn 90
.venv\Scripts\vrchat-agent jump
.venv\Scripts\vrchat-agent say "hello from OSC"
.venv\Scripts\vrchat-agent drive
.venv\Scripts\vrchat-agent panic
```

- `go` walks a distance in metres.
- `drive` takes moves one line at a time (`go 3; turn 90; go -1`) into a single queue, where `stop` and `panic` act at once; a watchdog process releases everything if it's killed.
- `panic` releases every input and lets go of push-to-talk; use `--mic toggle` if VRChat is set to Toggle Mic.
- Timed moves are `walk`, `run`, `strafe` and `look` (seconds).

`vrchat-agent listen` prints what VRChat sends back. `vrchat-agent measure probe|turn|focus|chatbox` runs the M0 tests; results go to `%LOCALAPPDATA%\vrchat-agent\`, and `turn` stops on VRChat's own turn rate (`AngularY`), so it needs no calibration. [docs/DESIGN.md](docs/DESIGN.md#m0-findings) has the M0 results.

## Try the voice loop

Still no AI and no tokens. Speech models download once (about 1 GB), or are reused from gmod-agent.

```powershell
.venv\Scripts\vrchat-agent hear
.venv\Scripts\vrchat-agent speak "hello, I'm a test voice"
.venv\Scripts\vrchat-agent echo
```

- `hear` prints what is said in VRChat.
- `speak` says one line with push-to-talk held.
- `echo` answers every line with "I heard you say ...". It stops when someone talks over it.

## Operator panel and kill switch

`drive` and `echo` open a local page at http://127.0.0.1:8770 with:

- the live transcript: what it heard, what it said, how each move went
- the running move, the queue and the mic state
- **Stop** and **Panic** buttons

**Ctrl+Alt+End** is a kill switch that works even with VRChat focused. It stops every move, lets go of push-to-talk, clears the chatbox queue and cuts the voice off. Change it with `--hotkey`, or turn things off with `--hotkey none` and `--no-panel`.

## Licence

GPL-3.0, since parts are copied from [gmod-agent](https://github.com/360900/gmod-agent). The speech models have their own licences (Pocket TTS CC-BY-4.0 by Kyutai, Parakeet CC-BY-4.0, Silero VAD MIT).

