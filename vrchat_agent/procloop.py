"""Capture one program's audio on Windows (WASAPI process loopback).

Loopback of the speakers hears everything: YouTube, Discord, other games.
Windows 10 2004+ can instead capture a single process tree, here VRChat.exe,
through ActivateAudioInterfaceAsync on the virtual device
"VAD\\Process_Loopback". Only the Windows API is used, through comtypes.

    with ProcessCapture(pid) as cap:
        block = cap.read()   # float32 frames x channels, may be empty

Process loopback ignores the requested buffer length and gives a 10 ms
buffer, so a reader thread waits on WASAPI's event and drains each packet
into a queue at once; polling from Python loses audio.
"""

from __future__ import annotations

import ctypes
import queue
import subprocess
import sys
import threading
import time
from ctypes import POINTER, byref, c_uint32, c_uint64, c_ulong, c_ushort, c_void_p, wintypes

import numpy as np

try:
    # soundcard sets up COM when imported and raises if this thread already has it
    # (it only forgives a different mode), so it has to come before comtypes does
    import soundcard  # noqa: F401
except Exception:  # no audio stack: the mouth reports it when it starts
    pass
if "comtypes" not in sys.modules:  # the completion callback needs a free-threaded apartment
    sys.coinit_flags = 0  # COINIT_MULTITHREADED
import comtypes  # noqa: E402
from comtypes import COMMETHOD, GUID, HRESULT, IUnknown  # noqa: E402

RATE = 48000
CHANNELS = 2

VAD_PROCESS_LOOPBACK = "VAD\\Process_Loopback"
VT_BLOB = 65
AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK = 1
PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE = 0
AUDCLNT_SHAREMODE_SHARED = 0
AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
AUDCLNT_STREAMFLAGS_EVENTCALLBACK = 0x00040000
AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM = 0x80000000
AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY = 0x08000000
AUDCLNT_BUFFERFLAGS_SILENT = 0x2
WAVE_FORMAT_IEEE_FLOAT = 3


class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [("wFormatTag", wintypes.WORD), ("nChannels", wintypes.WORD),
                ("nSamplesPerSec", wintypes.DWORD), ("nAvgBytesPerSec", wintypes.DWORD),
                ("nBlockAlign", wintypes.WORD), ("wBitsPerSample", wintypes.WORD),
                ("cbSize", wintypes.WORD)]


class PROCESS_LOOPBACK_PARAMS(ctypes.Structure):
    _fields_ = [("TargetProcessId", wintypes.DWORD), ("ProcessLoopbackMode", ctypes.c_int)]


class ACTIVATION_PARAMS(ctypes.Structure):
    _fields_ = [("ActivationType", ctypes.c_int), ("ProcessLoopbackParams", PROCESS_LOOPBACK_PARAMS)]


class PROPVARIANT_BLOB(ctypes.Structure):
    _fields_ = [("vt", c_ushort), ("r1", c_ushort), ("r2", c_ushort), ("r3", c_ushort),
                ("cbSize", c_ulong), ("pBlobData", c_void_p)]


class IAudioCaptureClient(IUnknown):
    _iid_ = GUID("{C8ADBD64-E71E-48a0-A4DE-185C395CD317}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetBuffer",
                  (["out"], POINTER(c_void_p), "ppData"),
                  (["out"], POINTER(c_uint32), "pNumFramesToRead"),
                  (["out"], POINTER(wintypes.DWORD), "pdwFlags"),
                  (["out"], POINTER(c_uint64), "pu64DevicePosition"),
                  (["out"], POINTER(c_uint64), "pu64QPCPosition")),
        COMMETHOD([], HRESULT, "ReleaseBuffer", (["in"], c_uint32, "NumFramesRead")),
        COMMETHOD([], HRESULT, "GetNextPacketSize", (["out"], POINTER(c_uint32), "pNumFramesInNextPacket")),
    ]


class IAudioClient(IUnknown):
    _iid_ = GUID("{1CB9AD4C-DBFA-4c32-B178-C2F568A703B2}")
    _methods_ = [
        COMMETHOD([], HRESULT, "Initialize",
                  (["in"], ctypes.c_int, "ShareMode"), (["in"], wintypes.DWORD, "StreamFlags"),
                  (["in"], ctypes.c_longlong, "hnsBufferDuration"),
                  (["in"], ctypes.c_longlong, "hnsPeriodicity"),
                  (["in"], POINTER(WAVEFORMATEX), "pFormat"),
                  (["in"], POINTER(GUID), "AudioSessionGuid")),
        COMMETHOD([], HRESULT, "GetBufferSize", (["out"], POINTER(c_uint32), "pNumBufferFrames")),
        COMMETHOD([], HRESULT, "GetStreamLatency", (["out"], POINTER(ctypes.c_longlong), "phnsLatency")),
        COMMETHOD([], HRESULT, "GetCurrentPadding", (["out"], POINTER(c_uint32), "pNumPaddingFrames")),
        COMMETHOD([], HRESULT, "IsFormatSupported", (["in"], ctypes.c_int, "ShareMode"),
                  (["in"], POINTER(WAVEFORMATEX), "pFormat"), (["out"], POINTER(c_void_p), "ppClosestMatch")),
        COMMETHOD([], HRESULT, "GetMixFormat", (["out"], POINTER(c_void_p), "ppDeviceFormat")),
        COMMETHOD([], HRESULT, "GetDevicePeriod", (["out"], POINTER(ctypes.c_longlong), "phnsDefault"),
                  (["out"], POINTER(ctypes.c_longlong), "phnsMinimum")),
        COMMETHOD([], HRESULT, "Start"),
        COMMETHOD([], HRESULT, "Stop"),
        COMMETHOD([], HRESULT, "Reset"),
        COMMETHOD([], HRESULT, "SetEventHandle", (["in"], wintypes.HANDLE, "eventHandle")),
        COMMETHOD([], HRESULT, "GetService", (["in"], POINTER(GUID), "riid"),
                  (["out"], POINTER(c_void_p), "ppv")),
    ]


class IActivateAudioInterfaceAsyncOperation(IUnknown):
    _iid_ = GUID("{72A22D78-CDE4-431D-B8CC-843A71199B6D}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetActivateResult",
                  (["out"], POINTER(HRESULT), "activateResult"),
                  (["out"], POINTER(POINTER(IUnknown)), "activatedInterface")),
    ]


class IActivateAudioInterfaceCompletionHandler(IUnknown):
    _iid_ = GUID("{41D949AB-9862-444A-80F6-C261334DA5EB}")
    _methods_ = [
        COMMETHOD([], HRESULT, "ActivateCompleted",
                  (["in"], POINTER(IActivateAudioInterfaceAsyncOperation), "activateOperation")),
    ]


class IAgileObject(IUnknown):
    _iid_ = GUID("{94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90}")
    _methods_ = []


class _Completion(comtypes.COMObject):
    _com_interfaces_ = [IActivateAudioInterfaceCompletionHandler, IAgileObject]

    def __init__(self):
        super().__init__()
        self.done = threading.Event()

    def ActivateCompleted(self, this, operation):  # noqa: N802 (COM name)
        self.done.set()
        return 0


def find_pid(exe: str = "VRChat.exe") -> int | None:
    """PID of a running process by executable name, or None."""
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe}", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) > 1 and parts[0].lower() == exe.lower():
            return int(parts[1])
    return None


class ProcessCapture:
    """Float32 stereo at 48 kHz from one process tree."""

    def __init__(self, pid: int, rate: int = RATE, channels: int = CHANNELS):
        self.pid, self.rate, self.channels = pid, rate, channels
        self._client = None
        self._capture = None
        self._blocks: queue.Queue = queue.Queue(maxsize=3000)  # ~30 s of 10 ms packets
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._thread: threading.Thread | None = None
        self.dropped = 0

    def start(self) -> "ProcessCapture":
        self._thread = threading.Thread(target=self._run, name="procloop", daemon=True)
        self._thread.start()
        if not self._ready.wait(10):
            raise TimeoutError("process loopback didn't start")
        if self._error is not None:
            raise self._error
        return self

    def _run(self) -> None:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateEventW.restype = wintypes.HANDLE
        event = kernel32.CreateEventW(None, False, False, None)
        try:
            self._open(event)
        except BaseException as e:  # report to start()
            self._error = e
            self._ready.set()
            kernel32.CloseHandle(event)
            return
        self._ready.set()
        try:
            while not self._stop.is_set():
                kernel32.WaitForSingleObject(event, 100)
                self._drain()
        finally:
            try:
                self._client.Stop()
            except OSError:
                pass
            self._capture = self._client = None
            kernel32.CloseHandle(event)

    def _open(self, event) -> None:
        params = ACTIVATION_PARAMS(AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK,
                                   PROCESS_LOOPBACK_PARAMS(self.pid,
                                                           PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE))
        prop = PROPVARIANT_BLOB(vt=VT_BLOB, cbSize=ctypes.sizeof(params),
                                pBlobData=ctypes.cast(byref(params), c_void_p))
        handler = _Completion()
        op = POINTER(IActivateAudioInterfaceAsyncOperation)()
        activate = ctypes.WinDLL("Mmdevapi").ActivateAudioInterfaceAsync
        activate.restype = HRESULT
        activate.argtypes = [wintypes.LPCWSTR, POINTER(GUID), POINTER(PROPVARIANT_BLOB),
                             POINTER(IActivateAudioInterfaceCompletionHandler),
                             POINTER(POINTER(IActivateAudioInterfaceAsyncOperation))]
        iid = IAudioClient._iid_
        activate(VAD_PROCESS_LOOPBACK, byref(iid), byref(prop),
                 handler.QueryInterface(IActivateAudioInterfaceCompletionHandler), byref(op))
        if not handler.done.wait(5):
            raise TimeoutError("process loopback activation didn't complete")
        hr, unk = op.GetActivateResult()
        if hr != 0:
            raise OSError(f"process loopback activation failed: HRESULT {hr & 0xFFFFFFFF:#010x}")
        self._client = unk.QueryInterface(IAudioClient)

        fmt = WAVEFORMATEX(WAVE_FORMAT_IEEE_FLOAT, self.channels, self.rate,
                           self.rate * self.channels * 4, self.channels * 4, 32, 0)
        flags = (AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_EVENTCALLBACK
                 | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY)
        self._client.Initialize(AUDCLNT_SHAREMODE_SHARED, flags, 2_000_000, 0, byref(fmt), None)
        self._client.SetEventHandle(event)
        ptr = self._client.GetService(byref(IAudioCaptureClient._iid_))
        self._capture = ctypes.cast(ptr, POINTER(IAudioCaptureClient))
        self._client.Start()

    def read(self) -> np.ndarray:
        """Everything captured since the last read (frames x channels)."""
        chunks = []
        while True:
            try:
                chunks.append(self._blocks.get_nowait())
            except queue.Empty:
                break
        if not chunks:
            return np.zeros((0, self.channels), np.float32)
        return np.concatenate(chunks)

    def _drain(self) -> None:
        while True:
            n = self._capture.GetNextPacketSize()
            if not n:
                break
            data, frames, flags, _, _ = self._capture.GetBuffer()
            if frames:
                if flags & AUDCLNT_BUFFERFLAGS_SILENT or not data:
                    block = np.zeros((frames, self.channels), np.float32)
                else:
                    buf = (ctypes.c_float * (frames * self.channels)).from_address(data)
                    block = np.frombuffer(buf, np.float32).reshape(frames, self.channels).copy()
                try:
                    self._blocks.put_nowait(block)
                except queue.Full:  # nobody is reading: keep the newest audio
                    self.dropped += 1
                    try:
                        self._blocks.get_nowait()
                    except queue.Empty:
                        pass
                    self._blocks.put_nowait(block)
            self._capture.ReleaseBuffer(frames)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(2)

    def __enter__(self) -> "ProcessCapture":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()


def main() -> None:
    """Print VRChat's audio level for a few seconds (a quick check)."""
    pid = find_pid()
    if pid is None:
        print("VRChat.exe isn't running")
        return
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 5.0
    with ProcessCapture(pid) as cap:
        total = 0
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            time.sleep(0.5)
            block = cap.read()
            total += len(block)
            rms = float(np.sqrt(np.mean(block ** 2))) if len(block) else 0.0
            print(f"{len(block):6d} frames  rms {rms:.5f}  peak {float(np.abs(block).max()) if len(block) else 0:.4f}",
                  flush=True)
        print(f"captured {total / RATE:.2f} s of audio in {seconds} s")


if __name__ == "__main__":
    main()
