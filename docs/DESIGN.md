# Design

How vrchat-agent should work, what VRChat gives us to build on, and the order to build it in.

## What VRChat gives us

VRChat has OSC built in. These facts come from docs.vrchat.com, in pages last updated 2025-11-13.

- **Ports:** VRChat receives on `9000` and sends on `9001`. The launch option `--osc=inPort:senderIP:outPort` overrides them; the default is `--osc=9000:127.0.0.1:9001`.
- **Turning it on:** Action Menu > OSC > Enabled.

### Input (we send to 9000)

Axes take floats from -1 to 1 and go back to 0 when released. Buttons take ints: 1 for pressed, 0 for released, and they have to be reset to 0.

| Use | Address | Type |
|---|---|---|
| Walk forward/back | `/input/Vertical` | axis |
| Strafe | `/input/Horizontal` | axis |
| Turn | `/input/LookHorizontal` | axis |
| Step in one direction | `/input/MoveForward`, `MoveBackward`, `MoveLeft`, `MoveRight` | button |
| Snap turn | `/input/LookLeft`, `LookRight` | button |
| Jump | `/input/Jump` | button |
| Run | `/input/Run` | button |
| Mic (push-to-talk: 1 = talking; Toggle Mic: 0 to 1 toggles) | `/input/Voice` | button |
| Safe mode | `/input/PanicButton` | button |
| Quick menu | `/input/QuickMenuToggleLeft`, `Right` | button |

Use, grab and drop are VR only.

### Chatbox

- `/chatbox/input s b n`
  - `s` is the text.
  - `b` set to true sends it now; false opens the keyboard with the text.
  - `n` set to false skips the notification sound.
  - The limit is 144 characters and 9 lines.
- `/chatbox/typing b` turns the typing indicator on or off.
- The docs give no rate limit. M0 found none down to one message every 0.5 s (see M0 findings).

### Output (we listen on 9001)

- `/avatar/change` carries the avatar ID when our avatar loads.
- `/avatar/parameters/<name>` carries parameter values as they change.

### What OSC does not give us

- **Looking up or down: maybe.** The docs list no vertical look axis, but VRChat's OSCQuery tree has `/input/LookVertical`. It hasn't been checked on desktop yet. Until it is, the design keeps the camera level and works from that.
- **No position.** Nothing tells us where we are in the world. VRChat worlds are Unity asset bundles we can't parse the way gmod-agent parses BSP maps, so there's no map. Movement is local and visual: turn toward a person, walk until they're close.
- **No heading.** Nothing gives the direction we face, but the built-in `AngularY` parameter gives the turn rate, and that's enough to turn by an exact angle (see M0 findings).

The two unknowns from the docs are answered below: input works with the window unfocused, and OSCQuery isn't needed to send or receive, though it's the way to read a value's current state.

## M0 findings

Measured 2026-11-29 with VRChat on desktop, in the Home world, with OSC on and the default ports. The tools are `vrchat-agent measure probe|turn|spin|focus|chatbox`.

### OSC round trip

- VRChat sends its built-in avatar parameters on 9001 with no setup: `VelocityX/Y/Z`, `VelocityMagnitude`, `AngularY`, `Grounded`, `Upright` and the rest. A jump and a short walk produced 407 messages in about 3 seconds.
- The same names are listed in the avatar's OSC config at `%USERPROFILE%\AppData\LocalLow\VRChat\VRChat\OSC\usr_…\Avatars\avtr_….json`.
- The parameters are VRChat's own measure of what the body did, so the tests check movement without any screen capture.
- **OSCQuery isn't needed to send or receive.** Plain 9001 receives everything.
- **OSCQuery is how to read current values.** OSC only sends a value when it changes, so at startup we don't know, for example, whether the mic is muted. VRChat runs an OSCQuery HTTP server on a random port:
  - Its log names the port: `Advertising Service ... of type OSCQuery on <port>`.
  - `GET http://127.0.0.1:<port>/avatar/parameters/MuteSelf` returns `{"TYPE": "T", "VALUE": [false]}`.
  - The tree lists every input, avatar parameter, chatbox and camera address, with types and descriptions.
- **`/tracking/vrsystem/head/pose` stays empty on desktop**, so it gives no position or heading there. It's probably filled in VR only.
- VRChat only sends a parameter when it changes, and the values are coarse (`AngularY` peaks land on multiples of 8). Integrate over time; don't trust a single sample.

### Focus

**OSC input works while VRChat is in the background.** In 10 of 10 cycles with Garry's Mod (`gmod.exe`) in front, walking, turning and jumping all registered: `VelocityMagnitude` reached 3.0, `AngularY` peaked at 320–480, and `Grounded` dropped on the jump. Every turn run also worked with the Claude app or a terminal in front, and the probe with VRChat focused worked too. gmod-agent's worst failure doesn't apply here.

### Turning

- **Deadzone.** `LookHorizontal` below about 0.5 does nothing (0.25 and 0.5 gave zero rotation). Above that, speed rises roughly in a straight line:

  | Axis | 0.55 | 0.6 | 0.7 | 0.8 | 0.9 | 1.0 |
  |---|---|---|---|---|---|---|
  | deg/s (one run) | 27 | 57 | 110 | 165 | 240 | 280 |

- **`AngularY` is in real degrees per second.** The operator pressed Enter each time the screen centre passed a landmark while the avatar spun at full axis. Four laps took 1.74–1.82 s, which is 202°/s, and `AngularY` added up to 363.5° per lap (scale 1.01).
- **Turn speed isn't stable.** At full axis it was 286°/s in one run (Garry's Mod in front) and 202–210°/s later (Claude app in front), with the same settings. Frame rate is the suspected cause (VRChat runs at a different frame rate when it's in the background), but that isn't confirmed. Either way, a timed turn from a saved speed can be off by 40%.
- **Closed-loop turning works.** Hold the axis, add up `AngularY` as it arrives, and release when the total plus 12 ms at the current rate reaches the target. VRChat coasts about 3° after release. Over 24 turns of 10–360° in both directions, as measured by `AngularY`:

  | Axis | Mean error | Worst |
  |---|---|---|
  | 1.0 | +1.1° | 2.3° |
  | 0.7 | +0.5° | 1.1° |

  `vrchat-agent turn` does this by default; `--timed` is the open-loop fallback.

### Walking

Speeds in this world (`VelocityMagnitude`; worlds can set their own speeds):

| Input | Speed |
|---|---|
| Walk (`Vertical` 1) | 3.0 m/s |
| Run (`Vertical` 1 + `Run`) | 4.0 m/s |
| Strafe (`Horizontal` 1) | 3.0 m/s |
| Walk at `Vertical` 0.5 | 1.33 m/s |

Since `VelocityMagnitude` is live, walking a set distance can be closed-loop the same way as turning (see Body below).

### Chatbox

- **It works with VRChat in the background**, and all three forms display: `s T F`, `s T` (two arguments) and `s T T` (with the sound).
- **No rate limit showed up down to 0.5 s.** Each round sent 5 messages at a fixed gap, and the operator checked in a mirror whether the last one (`5/5`) was showing 3 s later. That held at every gap tested:

  | Gap between messages | 3 s | 2 s | 1.5 s | 1.25 s | 1 s | 0.75 s | 0.5 s |
  |---|---|---|---|---|---|---|---|
  | Last message shown | yes | yes | yes | yes | yes | yes | yes |

- **What this doesn't prove:**
  - The test only checks the last message of each round, so VRChat could still drop messages in the middle and show the newest.
  - It's the local view only. What other players see goes over the network and may be limited separately.
  - Bursts longer than 5 messages weren't tried.
- **What the agent does:** at most one chatbox message per second. That's for people to have time to read it more than for VRChat. Long replies are split into 144-character pages.
- VRChat doesn't log chatbox messages and sends nothing back about them, so this can only be checked by eye or from a second account.
- On desktop your own chatbox is only visible in a mirror, even with "show my own chatbox" on, and a message fades after a few seconds.

### Body: queue, distance, stop, watchdog

Built and measured in VRChat on 2026-11-29, after M0.

- **Walking a set distance works.** `go` adds up `VelocityX/Z` as they arrive and lets go early by the braking distance:
  - After release VRChat slows the avatar at about 9.6 m/s². That's 0.47 m of coasting from a 3 m/s walk, 0.1 m from 1.33 m/s and 0.83 m from a 4 m/s run.
  - A fixed lead time was right for one speed and wrong for the others.
  - Over 30 walks of 0.5–2 m (walk at axis 1, 0.75 and 0.5, run, strafe, both directions) the mean error was +1.5 cm and the worst 5 cm, as measured by the same velocities.
  - The velocities are taken to be m/s. Unlike `AngularY`, nobody has checked that by eye yet.
- **Blocked check.** A walk that stays under 0.3 m/s for 0.5 s stops and reports `blocked`. It fired once, walking toward the mirror, after 1.36 m; the cause wasn't confirmed.
- **Stop is fast.** Every move goes through one queue (`Driver`). `stop()` drops what's queued, cancels the running step and releases everything. VRChat's velocity was under 0.3 m/s 53 ms after the call.
- **The watchdog covers hard kills.** It's a separate process waiting on the agent's process handle. After `TerminateProcess` on a walking agent, the avatar stopped 51 ms later.
- **The mic depends on VRChat's mic mode.** `/input/Voice` describes itself in OSCQuery: in Toggle Mic, a 0 to 1 change toggles; in push-to-talk, 1 = talking and 0 = muted.
  - The test account is on push-to-talk, so three test presses briefly *opened* the mic instead of muting it.
  - So panic and release-all always send Voice 0, which is safe in both modes.
  - The check-first toggle press (read `MuteSelf` and press only if it's unmuted) runs only with `--mic toggle`, and it's untested in VRChat.
  - Push-to-talk also suits the agent: hold Voice while speaking.
- **Long chatbox replies** are split into pages of up to 144 characters and 9 lines on word boundaries. Each page stays up for about 14 characters a second (2–10 s).

## M1 findings

Built and measured on 2026-11-29, offline and in VRChat on desktop.

- **The ears can hear VRChat alone.** Windows' process loopback (`ActivateAudioInterfaceAsync` on `VAD\Process_Loopback`, the VRChat.exe tree) works from Python through comtypes:
  - It ignores the requested buffer length and gives a 10 ms buffer. Polling from Python lost most of the audio (0.24 s of 4 s), so a thread now waits on WASAPI's event and drains each packet: 3.98 s of 4 s.
  - With another program playing a sound on the same speakers, VRChat's capture didn't change (RMS 0.003 before, during and after).
  - So the ears don't hear YouTube, Discord or other games. They don't hear our own voice either, which is why M1 has no echo canceller.
- **Speech to text and back works offline.** Pocket TTS (as MrHat) into Parakeet: "Hey, I'm an AI. Want to hang out in VRChat?" came back word for word except "VR chat"; numbers and percentages are read out.
  - Speed: synthesis about 2 s per sentence on CPU, transcription 0.25 s per sentence.
  - Synthesized speech fed through the ears' path (48 kHz stereo, 48 → 16 kHz, VAD, transcription) came back exactly.
- **The mouth reaches VRChat.**
  - It picks the output device that feeds the default mic. Here that's "Dummy Output (Voicemod)", so the AI and the user share the Voicemod mic, as in gmod-agent.
  - Played into it with push-to-talk held, VRChat's built-in `Voice` (mic level) parameter went from 0 to 0.85 while speaking and back to 0 after, and `/input/Voice` was released.
  - Replies are synthesized a sentence ahead: the first audio came about 1 s after the call.
- **Not yet tested in game: hearing a real person.** In a private instance nobody else talks. `hear` runs live against VRChat without errors, but has only heard silence. `echo` is ready for a test with a second person.
- **Sharing the mic:** with push-to-talk held for the agent, the user's own Voicemod mic transmits too. An agent on its own account and PC wouldn't have that.

## Operator panel and kill switch

Built on 2026-11-29, ahead of the brain, because the voice-loop test needs a kill switch too. `drive` and `echo` start both.

- **Panel:** `http://127.0.0.1:8770`. It uses only the standard library: an HTTP server pushes Server-Sent Events.
  - It shows the transcript (heard, said, moves, warnings), the running move and queue, and the mic state (push-to-talk held or not).
  - It has **Stop** and **Panic** buttons.
  - It's checked in the built-in browser: a Panic click ran the driver's panic and its line came back over the event stream.
- **Panel security:**
  - It listens on 127.0.0.1 only.
  - It refuses any other `Host` header, so a web page can't reach it by DNS rebinding.
  - Actions need `Content-Type: application/json`, which a cross-site form can't send without a preflight this server never answers.
- **Kill switch:** a global hotkey, Ctrl+Alt+End by default (`--hotkey`). It's registered with `RegisterHotKey` and works whichever window has focus.
  - On `echo` it also cuts the voice off mid-sentence.
  - Tests deliver the `WM_HOTKEY` message directly. A real key press hasn't been tried.
- **Token budget:** waits for the brain.

## Desktop menu

Built on 2026-11-29. A Tkinter window packaged with PyInstaller as `vrchat-agent.exe`. It's the main way to run the agent; the web panel stays for the command-line tools.

- **Layout:** the menu is a view only. `AgentApp` (`app.py`) owns the OSC link, the movement queue, the voice loop and the kill switch, and reports through one event callback. So the brain can later run the same controller without a window.
- **Testing:** tests drive a hidden menu against the fake VRChat. In one run the menu's buttons walked, strafed and ran 1.5 m each to within 3 cm, turned, jumped, sent the chatbox and panicked.
- **Packaging:** a folder build, 98 MB, without the models.
  - `vrchat-agent.exe --selftest <file>` loads speech synthesis, transcription, VRChat capture and the cable without a window. All passed.
  - `--watchdog` makes the .exe its own watchdog, since a packaged app can't run `python -m`.
- **Bug the self-test found:** `soundcard` refuses to load on a thread where comtypes already set up COM. It raises on `S_FALSE` and only forgives a mode change. So the voice failed whenever VRChat capture started first, which is exactly the voice loop's order. The capture module now loads soundcard first.

## Architecture

```
            VRChat
   audio out  window  OSC 9001        OSC 9000   mic in
      |         |        |              ^          ^
      v         v        v              |          |
    ears      eyes    avatar-in       body       mouth
      \         |        /              ^          ^
       \        v       /               |          |
        +--> events -->+---> brain ---> actions ---+
                             |  ^
                     memory  |  | operator panel
```

### Modules

- **`osc`:** A thin sender and listener. Buttons are always released, and axes go back to 0, including after a crash: on exit and on Ctrl+C the process sends zeros, and after a hard kill a watchdog process does.
- **`body`:**
  - Moves in steps: walk N seconds, turn N degrees (closed loop on `AngularY`, since turn speed drifts), run, jump.
  - Social moves are built from those steps: approach, face, back off, follow, wander.
  - All movement goes through one queue, so the panic stop can clear it.
- **`ears`:**
  - Capture of VRChat.exe's own audio (process loopback), voice activity detection, local speech-to-text.
  - Every line is tagged with the speaker's name when the eyes can match it to a talking nameplate.
- **`mouth`:**
  - TTS, then optional RVC voice conversion, out to the virtual cable that VRChat uses as its mic.
  - Lines are streamed in sentence chunks, so it starts talking before the whole reply is synthesized.
  - It stops when someone talks over it.
  - It holds `/input/Voice` in push-to-talk mode, so it's only unmuted while speaking.
- **`echo`:** Not needed so far. The ears capture VRChat.exe alone, and VRChat doesn't play our own mic back to us. It's only needed if the agent's voice is also played on the speakers it listens to.
- **`eyes`:**
  - Window capture through Windows Graphics Capture, which works in the background.
  - Local detection of players and nameplates, with OCR on the names.
  - VRChat's speaking indicator marks who is talking.
  - Runs a few times a second and sends no images to Claude unless the brain asks for one.
- **`avatar`:**
  - Reads `/avatar/change` and parameter echoes, and writes `Mood`, `Emote` and `Talking`.
  - Ships a prefab and an expression menu, so any avatar can take part.
- **`brain`:**
  - Wakes on events: someone spoke to it, someone new arrived, it was asked to do something, or a silence ran long.
  - Returns at most one line to say (or a chatbox line), one movement intent and one expression.
  - Keeps nothing running between events.
- **`memory`:**
  - A note per player (keyed by display name): what they talked about and anything they asked to be remembered or forgotten.
  - A personality file sets the voice and limits.
- **`panel`:**
  - A localhost page with the live transcript, the queued line, current intent, token spend, and a kill switch.
  - A global hotkey also works as a kill switch.

### Keeping it cheap

gmod-agent ran three models nonstop on screenshots, and the bill showed it. Here:

- The brain runs only on events. Idle behaviour (wander, look around, face whoever talks) is plain code.
- The default chat model is a small one (Haiku class), with an option for a bigger one.
- Vision stays local. A screenshot goes to Claude only when the brain asks "what am I looking at".
- There's an hourly token budget. The agent goes quiet and wanders when it runs out, and the panel shows the spend.

## Rules

- Use a separate VRChat account. Its name and status say it's an AI.
- Read VRChat's Terms of Service and Community Guidelines on bots and automation before going public with it. The OSC docs don't cover this.
- Keep transcripts only, never raw audio. Delete them after 7 days by default.
- Saying "leave me alone", "stop following me" or "forget me" works, and the memory note for that person is deleted.
- Don't follow someone who walks away. Leave a group that has gone quiet.
- Put a content filter on what it says. Its personality file has hard limits.

## Reuse from gmod-agent

gmod-agent is GPL-3.0 and was built by this project's author and 360900. vrchat-agent copies code from it, so it's **GPL-3.0 too**.

Copied and adapted (2026-11-29):

- model downloads, the Silero + Parakeet transcriber and the Pocket TTS / Kokoro voices (`speech.py`), without the Garry's Mod vocabulary
- `textfold.py` as is
- cable discovery and blocking playback (`mouth.py`, from `audio_win.py`)

Not copied:

- The whole-speaker loopback and echo canceller. The ears capture VRChat.exe alone instead, so there's no echo to cancel.
- RVC voice conversion, which can come later.

Models already downloaded by gmod-agent (`%LOCALAPPDATA%\gmod-agent\models`) are used in place.

## Build order

Each step works on its own before the next starts.

1. **M0 Body (no AI, no tokens):**
   - Write the OSC sender and listener and a CLI to walk, turn, jump, run and post to the chatbox.
   - Measure turn speed and the chatbox rate limit.
   - Answer the focus question.
2. **M1 Voice loop:**
   - Ears, mouth and echo, plus a fixed reply ("I heard you say ...") to prove the loop end to end. Built; see M1 findings. The in-game conversation is still to test.
   - Then connect the brain, on events only.
3. **M2 Eyes:**
   - Detect players and read nameplates, find who's talking, turn to face them, walk up.
4. **M3 Avatar:**
   - Build the parameter set and prefab; have expressions follow what's being said.
5. **M4 Memory and personality:**
   - Per-player notes and the personality file, with "forget me" working.
6. **M5 Panel and budget:**
   - The local page, the kill switch and the token budget. The page and kill switch are built; the budget comes with the brain.

## Open questions

- Why does turn speed change between runs (frame rate?), and does walk speed change with it? Closed loop works around it either way.
- Does `/input/LookVertical` tilt the camera on desktop?
- Are `VelocityX/Z` real metres per second? Turning was checked by eye; walking hasn't been.
- Does the check-first mute press work for an account in Toggle Mic mode?
- Which local detector is good enough for VRChat's mixed avatar styles?
- How should a voice be matched to a nameplate when several people are talking?
- Does the voice loop hold up with real people talking: how fast are replies, and does barge-in fire too easily on noise?
- Does Ctrl+Alt+End fire with VRChat focused (a real key press, not a test message)?
