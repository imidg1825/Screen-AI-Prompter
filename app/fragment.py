"""In-memory speech fragment assembly. Does not write audio to disk."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

SPEECH_RMS = 0.01
SILENCE_CLOSE_S = 1.2
PREROLL_S = 0.3
MIN_SPEECH_S = 0.2


@dataclass
class AudioFragment:
    fragment_id: str
    pcm: np.ndarray
    sample_rate: int
    duration_s: float
    had_speech: bool
    speech_ended_at: float


class FragmentAssembler:
    def __init__(
        self,
        sample_rate: int,
        speech_rms: float = SPEECH_RMS,
        silence_close_s: float = SILENCE_CLOSE_S,
        preroll_s: float = PREROLL_S,
        min_speech_s: float = MIN_SPEECH_S,
    ) -> None:
        self.sample_rate = max(int(sample_rate), 1)
        self.speech_rms = float(speech_rms)
        self.silence_close_samples = int(self.sample_rate * float(silence_close_s))
        self.preroll_samples = int(self.sample_rate * float(preroll_s))
        self.min_speech_samples = int(self.sample_rate * float(min_speech_s))
        self._preroll: deque[np.ndarray] = deque()
        self._preroll_count = 0
        self._chunks: list[np.ndarray] = []
        self._in_utterance = False
        self._speech_samples = 0
        self._silence_samples = 0
        self._seq = 0
        self.last_voice_at: float | None = None
        self.silence_close_s = float(silence_close_s)

    def push(self, block: np.ndarray, now: float) -> list[AudioFragment]:
        samples = np.asarray(block, dtype=np.float32).reshape(-1)
        if samples.size == 0:
            return []
        speaking = self._rms(samples) >= self.speech_rms
        if speaking:
            self.last_voice_at = now
        if not self._in_utterance:
            self._remember_preroll(samples)
            if speaking:
                self._in_utterance = True
                self._chunks = list(self._preroll)
                self._speech_samples = int(samples.size)
                self._silence_samples = 0
            return []
        self._chunks.append(samples)
        if speaking:
            self._speech_samples += int(samples.size)
            self._silence_samples = 0
            return []
        self._silence_samples += int(samples.size)
        if self._silence_samples >= self.silence_close_samples:
            fragment = self._close()
            return [fragment] if fragment is not None else []
        return []

    def flush_if_silent(self, now: float) -> list[AudioFragment]:
        # Idle WASAPI output can stop delivering packets entirely.
        if self.last_voice_at is not None and now >= self.last_voice_at + self.silence_close_s:
            fragment = self._close()
            return [fragment] if fragment is not None else []
        return []

    def reset(self) -> None:
        self.last_voice_at = None
        self._preroll.clear()
        self._preroll_count = 0
        self._chunks = []
        self._in_utterance = False
        self._speech_samples = 0
        self._silence_samples = 0

    def _close(self) -> AudioFragment | None:
        ended = self.last_voice_at
        pcm = np.concatenate(self._chunks) if self._chunks else np.zeros(0, dtype=np.float32)
        had_speech = self._speech_samples >= self.min_speech_samples
        self.reset()
        if not had_speech or pcm.size == 0:
            return None
        self._seq += 1
        return AudioFragment(
            fragment_id=f"q{self._seq}",
            pcm=pcm,
            sample_rate=self.sample_rate,
            duration_s=pcm.size / float(self.sample_rate),
            had_speech=True,
            speech_ended_at=ended,
        )

    def _remember_preroll(self, samples: np.ndarray) -> None:
        self._preroll.append(samples)
        self._preroll_count += int(samples.size)
        while self._preroll and self._preroll_count - int(self._preroll[0].size) >= self.preroll_samples:
            dropped = self._preroll.popleft()
            self._preroll_count -= int(dropped.size)

    @staticmethod
    def _rms(samples: np.ndarray) -> float:
        if samples.size == 0:
            return 0.0
        return float(np.sqrt(np.mean(np.square(samples.astype(np.float64)))))
