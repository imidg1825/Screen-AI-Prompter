"""Real WASAPI Loopback checks against the default Windows playback device."""

from __future__ import annotations

import sys
import threading
import time
import unittest
import wave
from pathlib import Path

import numpy as np

APP_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = APP_DIR.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from wasapi_loopback import CAPTURE_METHOD, WasapiLoopback

WAV_PATH = PROJECT_ROOT / "experiments" / "e2e-audio-gigachat" / "audio" / "q1-regular.wav"


def _play_wav(path: Path) -> None:
    import winsound

    winsound.PlaySound(str(path), winsound.SND_FILENAME)


def _wav_duration_s(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / float(handle.getframerate())


class WasapiLoopbackTests(unittest.TestCase):
    def test_capture_method_is_wasapi_loopback(self) -> None:
        self.assertEqual(CAPTURE_METHOD, "wasapi-loopback")

    def test_loopback_hears_audio_played_on_default_output(self) -> None:
        self.assertTrue(WAV_PATH.is_file(), "synthetic wav is missing")
        capture = WasapiLoopback()
        chunks: list[np.ndarray] = []

        def collect() -> None:
            deadline = time.perf_counter() + _wav_duration_s(WAV_PATH) + 1.2
            while time.perf_counter() < deadline:
                block = capture.read(timeout_s=0.2)
                if block is not None and block.size:
                    chunks.append(block)

        capture.start()
        try:
            worker = threading.Thread(target=collect, daemon=True)
            worker.start()
            time.sleep(0.15)
            player = threading.Thread(target=_play_wav, args=(WAV_PATH,), daemon=True)
            player.start()
            player.join(timeout=_wav_duration_s(WAV_PATH) + 2.0)
            worker.join(timeout=3.0)
        finally:
            capture.stop()

        self.assertTrue(chunks, "WASAPI Loopback returned no samples")
        samples = np.concatenate(chunks)
        rms = float(np.sqrt(np.mean(np.square(samples.astype(np.float64)))))
        peak = float(np.max(np.abs(samples)))
        self.assertGreater(peak, 0.02, f"loopback peak too low: {peak}")
        self.assertGreater(rms, 0.002, f"loopback rms too low: {rms}")

    def test_stop_ends_loopback_capture(self) -> None:
        capture = WasapiLoopback()
        capture.start()
        self.assertTrue(capture.is_capturing())
        capture.stop()
        self.assertFalse(capture.is_capturing())
        leftover = capture.read(timeout_s=0.3)
        self.assertTrue(leftover is None or leftover.size == 0)


if __name__ == "__main__":
    unittest.main()
