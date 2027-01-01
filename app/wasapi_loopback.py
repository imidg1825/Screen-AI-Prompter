"""WASAPI Loopback capture of the default Windows playback device."""

from __future__ import annotations

import ctypes
import queue
import threading
import time
from ctypes import POINTER, byref, c_void_p
from ctypes.wintypes import DWORD, WORD

import numpy as np

CAPTURE_METHOD = "wasapi-loopback"

ole32 = ctypes.OleDLL("ole32")
ole32.CoInitializeEx.argtypes = [c_void_p, DWORD]
ole32.CoInitializeEx.restype = ctypes.HRESULT
ole32.CoUninitialize.argtypes = []
ole32.CoUninitialize.restype = None
ole32.CoCreateInstance.argtypes = [
    c_void_p,
    c_void_p,
    DWORD,
    c_void_p,
    POINTER(c_void_p),
]
ole32.CoCreateInstance.restype = ctypes.HRESULT
ole32.CoTaskMemFree.argtypes = [c_void_p]
ole32.CoTaskMemFree.restype = None

CLSCTX_ALL = 23
COINIT_MULTITHREADED = 0x0
eRender = 0
eConsole = 0
AUDCLNT_SHAREMODE_SHARED = 0
AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
AUDCLNT_BUFFERFLAGS_SILENT = 0x2
WAVE_FORMAT_PCM = 1
WAVE_FORMAT_IEEE_FLOAT = 3
WAVE_FORMAT_EXTENSIBLE = 0xFFFE
REFTIMES_PER_SEC = 10_000_000


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    def __init__(self, value: str) -> None:
        super().__init__()
        ole32.CLSIDFromString.argtypes = [ctypes.c_wchar_p, POINTER(GUID)]
        ole32.CLSIDFromString.restype = ctypes.HRESULT
        hr = ole32.CLSIDFromString(value, byref(self))
        if hr != 0:
            raise OSError(f"invalid GUID {value}")


class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", WORD),
        ("nChannels", WORD),
        ("nSamplesPerSec", DWORD),
        ("nAvgBytesPerSec", DWORD),
        ("nBlockAlign", WORD),
        ("wBitsPerSample", WORD),
        ("cbSize", WORD),
    ]


def _vtbl(obj: c_void_p):
    return ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents


def _method(obj: c_void_p, index: int, restype, *argtypes):
    proto = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
    return proto(_vtbl(obj)[index])


def _check(hr: int, action: str) -> None:
    if hr < 0:
        raise OSError(f"{action} failed: HRESULT 0x{hr & 0xFFFFFFFF:08X}")


def _release(obj: c_void_p | None) -> None:
    if obj:
        _method(obj, 2, ctypes.c_ulong)(obj)


class WasapiLoopback:
    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._queue = queue.Queue()
        self.packet_at = None
        self._capturing = False
        self._error: str | None = None
        self.sample_rate = 48000
        self.channels = 2

    def start(self) -> None:
        if self._capturing:
            return
        if self._thread and self._thread.is_alive():
            raise OSError("Previous capture still stopping")
        self._drain()
        self._stop.clear()
        self._error = None
        ready = threading.Event()
        self._thread = threading.Thread(
            target=self._run, args=(ready,), daemon=True, name="wasapi-loopback"
        )
        self._thread.start()
        if not ready.wait(timeout=5.0):
            self.stop()
            raise OSError("WASAPI Loopback did not start")
        if self._error:
            message = self._error
            self.stop()
            raise OSError(message)
        self._capturing = True

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)
        if not thread or not thread.is_alive():
            self._thread = None
        self._capturing = False
        self._drain()

    def is_capturing(self) -> bool:
        return self._capturing and not self._stop.is_set() and not self._error

    def read(self, timeout_s: float = 0.2) -> np.ndarray | None:
        if not self.is_capturing() and self._queue.empty():
            return None
        try:
            self.packet_at, block = self._queue.get(timeout=timeout_s)
            return block
        except queue.Empty:
            return None

    def _drain(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

    def _run(self, ready: threading.Event) -> None:
        enumerator = c_void_p()
        device = c_void_p()
        client = c_void_p()
        capture = c_void_p()
        mix = POINTER(WAVEFORMATEX)()
        initialized = False
        try:
            hr = ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
            if hr not in (0, 1):  # S_OK or S_FALSE
                _check(hr, "CoInitializeEx")
            initialized = True
            clsid = GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
            iid_enum = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
            iid_client = GUID("{1CB9AD4C-DBFA-4c32-B178-C2F568A703B2}")
            iid_capture = GUID("{C8ADBD64-E71E-48a0-A4DE-185C395CD317}")
            _check(
                ole32.CoCreateInstance(
                    byref(clsid), None, CLSCTX_ALL, byref(iid_enum), byref(enumerator)
                ),
                "MMDeviceEnumerator",
            )
            _check(
                _method(
                    enumerator,
                    4,
                    ctypes.HRESULT,
                    ctypes.c_int,
                    ctypes.c_int,
                    POINTER(c_void_p),
                )(enumerator, eRender, eConsole, byref(device)),
                "GetDefaultAudioEndpoint",
            )
            _check(
                _method(
                    device,
                    3,
                    ctypes.HRESULT,
                    POINTER(GUID),
                    DWORD,
                    c_void_p,
                    POINTER(c_void_p),
                )(device, byref(iid_client), CLSCTX_ALL, None, byref(client)),
                "Activate IAudioClient",
            )
            _check(
                _method(client, 8, ctypes.HRESULT, POINTER(POINTER(WAVEFORMATEX)))(
                    client, byref(mix)
                ),
                "GetMixFormat",
            )
            fmt = mix.contents
            self.sample_rate = int(fmt.nSamplesPerSec)
            self.channels = int(fmt.nChannels)
            _check(
                _method(
                    client,
                    3,
                    ctypes.HRESULT,
                    ctypes.c_int,
                    DWORD,
                    ctypes.c_longlong,
                    ctypes.c_longlong,
                    POINTER(WAVEFORMATEX),
                    c_void_p,
                )(
                    client,
                    AUDCLNT_SHAREMODE_SHARED,
                    AUDCLNT_STREAMFLAGS_LOOPBACK,
                    REFTIMES_PER_SEC,
                    0,
                    mix,
                    None,
                ),
                "IAudioClient.Initialize loopback",
            )
            _check(
                _method(
                    client, 14, ctypes.HRESULT, POINTER(GUID), POINTER(c_void_p)
                )(client, byref(iid_capture), byref(capture)),
                "GetService IAudioCaptureClient",
            )
            _check(_method(client, 10, ctypes.HRESULT)(client), "IAudioClient.Start")
            ready.set()
            self._capture_loop(capture, fmt)
            _method(client, 11, ctypes.HRESULT)(client)
        except Exception as exc:
            self._error = str(exc)
            ready.set()
        finally:
            if mix:
                ole32.CoTaskMemFree(mix)
            _release(capture)
            _release(client)
            _release(device)
            _release(enumerator)
            if initialized:
                ole32.CoUninitialize()

    def _capture_loop(self, capture: c_void_p, fmt: WAVEFORMATEX) -> None:
        get_next = _method(capture, 5, ctypes.HRESULT, POINTER(ctypes.c_uint32))
        get_buffer = _method(
            capture,
            3,
            ctypes.HRESULT,
            POINTER(c_void_p),
            POINTER(ctypes.c_uint32),
            POINTER(DWORD),
            POINTER(ctypes.c_uint64),
            POINTER(ctypes.c_uint64),
        )
        release_buffer = _method(capture, 4, ctypes.HRESULT, ctypes.c_uint32)
        while not self._stop.is_set():
            packet = ctypes.c_uint32(0)
            hr = get_next(capture, byref(packet))
            if hr < 0:
                raise OSError(f"GetNextPacketSize failed: 0x{hr & 0xFFFFFFFF:08X}")
            if packet.value == 0:
                time.sleep(0.01)
                continue
            data = c_void_p()
            frames = ctypes.c_uint32(0)
            flags = DWORD(0)
            hr = get_buffer(
                capture,
                byref(data),
                byref(frames),
                byref(flags),
                None,
                None,
            )
            if hr < 0:
                raise OSError(f"GetBuffer failed: 0x{hr & 0xFFFFFFFF:08X}")
            try:
                block = self._decode(data, int(frames.value), int(flags.value), fmt)
                if block.size:
                    self._queue.put((time.perf_counter(), block))
            finally:
                release_buffer(capture, frames.value)

    def _decode(
        self, data: c_void_p, frames: int, flags: int, fmt: WAVEFORMATEX
    ) -> np.ndarray:
        channels = max(int(fmt.nChannels), 1)
        if frames <= 0:
            return np.zeros(0, dtype=np.float32)
        if flags & AUDCLNT_BUFFERFLAGS_SILENT or not data:
            return np.zeros(frames, dtype=np.float32)
        bits = int(fmt.wBitsPerSample)
        tag = int(fmt.wFormatTag)
        count = frames * channels
        if tag == WAVE_FORMAT_IEEE_FLOAT or (tag == WAVE_FORMAT_EXTENSIBLE and bits == 32):
            raw = (ctypes.c_float * count).from_address(data.value)
            samples = np.frombuffer(raw, dtype=np.float32, count=count).copy()
        elif bits == 16:
            raw = (ctypes.c_int16 * count).from_address(data.value)
            samples = np.frombuffer(raw, dtype=np.int16, count=count).astype(np.float32)
            samples /= 32768.0
        elif bits == 32:
            raw = (ctypes.c_int32 * count).from_address(data.value)
            samples = np.frombuffer(raw, dtype=np.int32, count=count).astype(np.float32)
            samples /= 2147483648.0
        else:
            raise OSError(f"unsupported mix format bits={bits} tag={tag}")
        if channels > 1:
            samples = samples.reshape(frames, channels).mean(axis=1)
        return samples.astype(np.float32, copy=False)
