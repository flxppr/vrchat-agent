"""Local speech models through sherpa-onnx: transcription and text to speech.

Adapted from gmod-agent's speech.py (GPL-3.0, github.com/360900/gmod-agent),
without its game vocabulary. Models download once into
%LOCALAPPDATA%\\vrchat-agent\\models; copies gmod-agent already downloaded
are used in place, so nothing is fetched twice.
"""

from __future__ import annotations

import hashlib
import logging
import os
import queue
import re
import shutil
import tarfile
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np

from .body import data_dir
from .textfold import fold

log = logging.getLogger(__name__)

BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
# Pocket TTS english_2026-10 (Kyutai; weights CC-BY-4.0, credit "Pocket TTS by Kyutai") as an
# int8 export for sherpa-onnx, pinned to one revision and checked against its SHA-256.
POCKET_URL = ("https://huggingface.co/Duf-1/pocket-tts-sherpa-onnx/resolve/"
              "d92afeb9a95280981a81ab4af17f5fd665312419/pocket-english-int8.tar.bz2")
# Voices Pocket TTS speaks in: CC0 recordings from Kyutai's tts-voices repository.
_TTS_VOICES = "https://huggingface.co/kyutai/tts-voices/resolve/323332d33f997de8394f24a193e1a76df720e01a/"
POCKET_VOICES = {   # lowercase name -> (display name, file in tts-voices, sha256)
    "mrhat": ("MrHat", "voice-donations/MrHat_enhanced.wav",
              "4e9ae0d0c761e5e840d7d2eb6bc130967de89ffe3cd5911402fefdd5b32d4e02"),
    "greggy": ("Greggy", "voice-donations/Greggy_enhanced.wav",
               "c9904c47a2755bf052219882e2c2c592b500a16678c3d3d4783711cbbd8d115a"),
    "stone": ("STONE", "voice-donations/STONE_enhanced.wav",
              "f602e360c74da80df23071d53c0b7c21e3303f47e05196b6e91afa990de23781"),
    "developer-1": ("developer-1", "unmute-prod-website/developer-1.mp3",
                    "5144954e57db23d4ab3d695c0660cbc4f6012fcae434a4de6be51cdc677dc1be"),
}
DEFAULT_VOICE = "pocket"               # Pocket TTS speaking as MrHat
FALLBACK_VOICE = "kokoro:am_michael"   # when Pocket can't be downloaded or loaded

# name -> (URL, or a path under BASE; local file or folder; SHA-256 of the download or None)
MODELS = {
    "vad": ("asr-models/silero_vad.onnx", "silero_vad.onnx", None),
    "asr": ("asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2",
            "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8", None),
    "kokoro": ("tts-models/kokoro-multi-lang-v1_0.tar.bz2", "kokoro-multi-lang-v1_0", None),
    "pocket": (POCKET_URL, "pocket-tts-english-2026-10-int8",
               "ed60aa4f7ad21c4dd460c5324ba0ee8e2bb3a5dc4acb0dfeb04504c526fabb45"),
    **{f"pocket-voice-{key}": (_TTS_VOICES + file, f"pocket-voices/{name}.wav", sha)
       for key, (name, file, sha) in POCKET_VOICES.items()},
}


def models_dir() -> Path:
    path = data_dir() / "models"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _shared_dirs() -> list[Path]:
    """Other places a model may already be (gmod-agent's download folder)."""
    base = os.environ.get("LOCALAPPDATA")
    return [Path(base) / "gmod-agent" / "models"] if base else []


def ensure(name: str) -> Path:
    """Download and unpack a model if missing (once: later starts work offline); return its
    path. Downloads with a known SHA-256 are checked before anything is unpacked."""
    url_path, local, sha256 = MODELS[name]
    root = models_dir()
    target = root / local
    if target.exists():
        return target
    for other in _shared_dirs():
        if (other / local).exists():
            return other / local
    url = url_path if "://" in url_path else BASE + url_path
    archive = url_path.endswith(".tar.bz2")
    tmp = root / (Path(url_path).name + ".part")
    log.info("Downloading %s ...", url)
    digest = hashlib.sha256()
    try:
        with urllib.request.urlopen(url, timeout=60) as resp, open(tmp, "wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            last = 0.0
            while chunk := resp.read(1 << 20):
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if total and time.monotonic() - last > 2:
                    last = time.monotonic()
                    log.info("  %s: %d%%", local, done * 100 // total)
        if sha256 and digest.hexdigest() != sha256:
            raise RuntimeError(f"{url} has SHA-256 {digest.hexdigest()}, expected {sha256}: not using it")
        target.parent.mkdir(parents=True, exist_ok=True)
        if archive:
            # unpack next to the target, then move it in place: an interrupted unpack never
            # looks like a finished model
            unpack = root / (local + ".unpack")
            shutil.rmtree(unpack, ignore_errors=True)
            with tarfile.open(tmp) as tar:
                tar.extractall(unpack, filter="data")
            inner = [p for p in unpack.iterdir()]
            (inner[0] if len(inner) == 1 and inner[0].is_dir() else unpack).rename(target)
            shutil.rmtree(unpack, ignore_errors=True)
        else:
            tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)
    if not target.exists():
        raise RuntimeError(f"{url} did not contain {local}")
    return target


# speech to text ------------------------------------------------------------------------

class Transcriber:
    """Silero VAD finds utterances; Parakeet transcribes each one (~0.3 s after it ends).

    Feed it 16 kHz mono float32. `on_text(text, seconds)` runs on its own thread.
    `active` is true while someone is talking (for barge-in)."""

    def __init__(self, on_text, threads: int = 4):
        import sherpa_onnx as so

        vc = so.VadModelConfig()
        vc.silero_vad.model = str(ensure("vad"))
        vc.silero_vad.min_silence_duration = 0.3
        vc.silero_vad.min_speech_duration = 0.25
        vc.silero_vad.threshold = 0.5
        vc.sample_rate = 16000
        self.vad = so.VoiceActivityDetector(vc, buffer_size_in_seconds=30)
        d = ensure("asr")
        self.asr = so.OfflineRecognizer.from_transducer(
            encoder=str(d / "encoder.int8.onnx"), decoder=str(d / "decoder.int8.onnx"),
            joiner=str(d / "joiner.int8.onnx"), tokens=str(d / "tokens.txt"),
            model_type="nemo_transducer", num_threads=threads)
        self.on_text = on_text
        self.q: queue.Queue = queue.Queue(maxsize=500)
        self.buf = np.zeros(0, np.float32)
        self.active = False
        self.last_active = 0.0   # when someone was last talking
        threading.Thread(target=self._loop, daemon=True, name="asr").start()

    def feed(self, samples: np.ndarray) -> None:
        try:
            self.q.put_nowait(samples)
        except queue.Full:
            pass

    def transcribe(self, wave16k: np.ndarray) -> str:
        """One clip, no VAD (for tests)."""
        s = self.asr.create_stream()
        s.accept_waveform(16000, np.asarray(wave16k, np.float32))
        self.asr.decode_stream(s)
        return s.result.text.strip()

    def _loop(self) -> None:
        while True:
            self.buf = np.concatenate([self.buf, self.q.get()])
            while len(self.buf) >= 512:
                self.vad.accept_waveform(self.buf[:512])
                self.buf = self.buf[512:]
            self.active = self.vad.is_speech_detected()
            if self.active:
                self.last_active = time.monotonic()
            while not self.vad.empty():
                seg = np.array(self.vad.front.samples, np.float32)
                self.vad.pop()
                try:
                    text = self.transcribe(seg)
                except Exception:
                    log.exception("transcription failed")
                    continue
                if len(re.sub(r"\W", "", text)) >= 2:
                    self.on_text(text, len(seg) / 16000)


# text to speech ------------------------------------------------------------------------
_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen " \
        "sixteen seventeen eighteen nineteen".split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def number_words(n: int) -> str:
    if n < 0:
        return "minus " + number_words(-n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else " " + _ONES[n % 10])
    if n < 1000:
        return _ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " " + number_words(n % 100))
    for size, word in ((10**9, "billion"), (10**6, "million"), (1000, "thousand")):
        if n >= size:
            rest = n % size
            return number_words(n // size) + " " + word + ("" if rest == 0 else " " + number_words(rest))
    return str(n)


_ORDINAL = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth",
            "nine": "ninth", "twelve": "twelfth"}


def ordinal_words(n: int) -> str:
    """21 -> "twenty first"."""
    *head, last = number_words(n).split()
    last = _ORDINAL.get(last) or (last[:-1] + "ieth" if last.endswith("y") else last + "th")
    return " ".join([*head, last])


# chat shorthand people type or say in VRChat, spoken in full
SOCIAL_WORDS = {
    "vrc": "V R C", "vr": "V R", "afk": "A F K", "gg": "G G", "lol": "L O L", "pls": "please",
    "ty": "thank you", "np": "no problem", "idk": "I don't know", "btw": "by the way",
    "brb": "be right back", "omg": "oh my god", "ai": "A I", "npc": "N P C",
}


def pocket_reference(voice: str = "") -> Path:
    """The recording Pocket TTS speaks in: a donated voice by name (MrHat when empty), or a WAV file."""
    key = (voice or "mrhat").lower()
    if key in POCKET_VOICES:
        return ensure(f"pocket-voice-{key}")
    path = Path(voice).expanduser()
    if not path.is_file():
        raise ValueError(f"unknown Pocket TTS voice {voice!r}: use one of "
                         + ", ".join(v[0] for v in POCKET_VOICES.values()) + ", or the path of a WAV file")
    return path


class Voice:
    """Text to speech through sherpa-onnx: Pocket TTS (Kyutai, the default and most natural:
    it speaks in the voice of a short recording) or Kokoro.

    `spec` is "pocket" (MrHat), "pocket:<name>" (MrHat, Greggy, STONE or developer-1),
    "pocket:<wav file>" or "kokoro:<voice>" (e.g. kokoro:am_michael). Kokoro drops words
    missing from its dictionary, so those are spelled out."""

    def __init__(self, spec: str | None = None, speed: float = 1.1, threads: int = 4):
        import sherpa_onnx as so

        self.so = so
        self.speed = speed
        self.spec = spec or DEFAULT_VOICE
        engine, _, voice = self.spec.partition(":")
        self.engine = engine
        self.reference = None
        self.words: set[str] = set()
        if engine == "pocket":
            ref = pocket_reference(voice)   # an unknown voice fails before the big download
            d = ensure("pocket")
            decoder = d / "decoder.int8.onnx" if (d / "decoder.int8.onnx").exists() else d / "decoder.onnx"
            model = so.OfflineTtsModelConfig(
                pocket=so.OfflineTtsPocketModelConfig(
                    lm_flow=str(d / "lm_flow.int8.onnx"), lm_main=str(d / "lm_main.int8.onnx"),
                    encoder=str(d / "encoder.onnx"), decoder=str(decoder),
                    text_conditioner=str(d / "text_conditioner.onnx"), vocab_json=str(d / "vocab.json"),
                    token_scores_json=str(d / "token_scores.json")),
                num_threads=threads, provider="cpu")
            # at the model's 24 kHz, so sherpa-onnx doesn't resample for every line
            self.reference = _resample(*_read_wav(ref), 24000)
            self.sid = 0
        elif engine == "kokoro":
            d = ensure("kokoro")
            names = self._kokoro_speakers(d / "model.onnx")
            voice = voice or "am_michael"
            if voice not in names:
                raise ValueError(f"unknown Kokoro voice {voice!r}; English voices: "
                                 + ", ".join(n for n in names if n[0] in "ab"))
            self.sid = names.index(voice)
            lexicon = d / "lexicon-us-en.txt"
            model = so.OfflineTtsModelConfig(
                kokoro=so.OfflineTtsKokoroModelConfig(
                    model=str(d / "model.onnx"), voices=str(d / "voices.bin"), tokens=str(d / "tokens.txt"),
                    lexicon=str(lexicon), lang="en-us"),
                num_threads=threads, provider="cpu")
            with open(lexicon, encoding="utf-8", errors="replace") as f:
                self.words = {line.split(maxsplit=1)[0].lower() for line in f if line.strip()}
        else:
            raise ValueError(f"unknown voice {self.spec!r}: use pocket, pocket:<name or wav> "
                             "or kokoro:<voice>")
        self.tts = so.OfflineTts(so.OfflineTtsConfig(model=model, max_num_sentences=1))

    @staticmethod
    def _kokoro_speakers(model_path: Path) -> list[str]:
        """Speaker names in ID order, from the model's metadata."""
        import onnx

        m = onnx.load(str(model_path), load_external_data=False)
        meta = {p.key: p.value for p in m.metadata_props}
        pairs = [p.split("->") for p in meta.get("id2speaker", "").split(",") if "->" in p]
        return [name for _, name in sorted(pairs, key=lambda kv: int(kv[0]))]

    def normalize(self, text: str) -> str:
        """The line as the engine should get it: numbers in words, accents and typographic
        quotes folded to ASCII, chat shorthand in full, and (Kokoro) unknown words spelled."""
        text = fold(text)
        text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
        text = re.sub(r"(\d)\.(\d)", r"\1 point \2", text)
        text = re.sub(r"(\d)\s*%", r"\1 percent", text).replace("%", " percent ").replace("&", " and ")
        text = re.sub(r"\b(\d+)(st|nd|rd|th)\b", lambda m: ordinal_words(int(m[1])), text, flags=re.I)
        text = re.sub(r"([a-z])([A-Z]{2,})", r"\1 \2", text)      # VRChat: "VR Chat"
        pocket = self.engine == "pocket"
        out = []
        for tok in re.findall(r"'?[A-Za-z]+(?:'[A-Za-z]+)*'?|\d+|[.,!?;:]", text):
            bare = tok.strip("'")
            low = bare.lower()
            if tok.isdigit():
                out.append(number_words(int(tok)))
            elif not bare[:1].isalnum():
                out.append(tok)
            elif low in SOCIAL_WORDS:
                out.append(SOCIAL_WORDS[low])
            elif pocket or tok.lower() in self.words or low in self.words:
                out.append(bare if pocket else tok)
            else:
                out.append(" ".join(c for c in bare.upper() if c.isalpha()))
        text = re.sub(r"\s+([.,!?;:])", r"\1", " ".join(out)).strip(" ,;:")
        if pocket and re.search(r"[A-Za-z0-9]", text):
            # as Pocket TTS's own front end does: a capital first letter and a final stop
            text = text[0].upper() + text[1:]
            if text[-1] not in ".!?":
                text += "."
        return text

    def synth(self, text: str) -> tuple[np.ndarray, int]:
        """Samples (float32 mono) and their rate; no samples (rate 0) when nothing in the
        line can be spoken (only emoji, say)."""
        line = self.normalize(text)
        if not re.search(r"[A-Za-z0-9]", line):
            return np.zeros(0, np.float32), 0
        g = self.so.GenerationConfig()
        g.sid = self.sid
        g.speed = self.speed
        if self.reference is not None:
            g.reference_audio, g.reference_sample_rate = self.reference
        if self.engine == "pocket":
            g.extra = {"temperature": "0.3"}   # upstream's default for this model
        a = self.tts.generate(line, g)
        return np.asarray(a.samples, np.float32), a.sample_rate


def _read_wav(path: Path) -> tuple[np.ndarray, int]:
    """A PCM WAV file (8, 16, 24 or 32 bit) as float32 mono samples and their rate."""
    import wave

    try:
        with wave.open(str(path)) as w:
            width, channels, rate = w.getsampwidth(), w.getnchannels(), w.getframerate()
            raw = w.readframes(w.getnframes())
    except (wave.Error, EOFError) as exc:
        raise ValueError(f"{path}: not a PCM WAV file ({exc})") from None
    if width == 1:
        x = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128) / 128
    elif width == 2:
        x = np.frombuffer(raw, "<i2").astype(np.float32) / 32768
    elif width == 3:
        b = np.frombuffer(raw[: len(raw) // 3 * 3], np.uint8).reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        x = (np.where(v >= 1 << 23, v - (1 << 24), v)).astype(np.float32) / (1 << 23)
    elif width == 4:
        x = np.frombuffer(raw, "<i4").astype(np.float32) / 2 ** 31
    else:
        raise ValueError(f"{path}: {width * 8}-bit samples are not supported")
    if channels > 1:
        x = x[: len(x) // channels * channels].reshape(-1, channels).mean(1)
    return x, rate


def _resample(x: np.ndarray, rate: int, to: int) -> tuple[np.ndarray, int]:
    """Band-limited resampling of a short clip through the FFT."""
    if rate == to or len(x) == 0:
        return x, rate
    n = int(round(len(x) * to / rate))
    spec = np.fft.rfft(x)
    keep = min(len(spec), n // 2 + 1)
    y = np.fft.irfft(spec[:keep], n) * (n / len(x))
    return y.astype(np.float32), to


def load_voice(spec: str | None = None) -> tuple[Voice, str]:
    """The voice for `spec`, warmed up. A Pocket TTS voice that can't be downloaded or loaded
    falls back to Kokoro am_michael. Returns (voice, a warning when it fell back, else "")."""
    spec = spec or DEFAULT_VOICE
    try:
        voice = Voice(spec)
        voice.synth("Ready.")   # warm up (the first run takes most of a second)
        return voice, ""
    except Exception as exc:
        if not spec.startswith("pocket"):
            raise
        log.warning("Pocket TTS voice %s unavailable (%s); speaking with %s instead", spec, exc, FALLBACK_VOICE)
        voice = Voice(FALLBACK_VOICE)
        voice.synth("Ready.")
        return voice, f"Voice {spec} unavailable ({exc}); speaking with {FALLBACK_VOICE} instead"
