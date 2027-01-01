"""Fragment assembler tests. Synthetic PCM only, no disk audio."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from fragment import FragmentAssembler


def tone(samples: int, value: float = 0.2) -> np.ndarray:
    return np.full(samples, value, dtype=np.float32)


def silence(samples: int) -> np.ndarray:
    return np.zeros(samples, dtype=np.float32)


class FragmentAssemblerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.asm = FragmentAssembler(
            sample_rate=1000,
            speech_rms=0.01,
            silence_close_s=1.2,
            preroll_s=0.2,
            min_speech_s=0.15,
        )

    def test_silence_only_emits_nothing(self) -> None:
        fragments = []
        for _ in range(20):
            fragments.extend(self.asm.push(silence(100), now=0.0))
        fragments.extend(self.asm.flush_if_silent(now=3.0))
        self.assertEqual(fragments, [])

    def test_idle_without_packets_closes_once_from_real_last_speech(self):
        self.asm.push(tone(400), now=10)
        self.asm.push(silence(300), now=10.3)
        self.assertEqual(self.asm.flush_if_silent(11.19), [])
        fragment, = self.asm.flush_if_silent(11.25)
        self.assertEqual(fragment.speech_ended_at, 10)
        self.assertEqual(self.asm.flush_if_silent(99), [])

    def test_short_noise_then_no_packets(self):
        self.asm.push(tone(50), now=10)
        self.assertEqual(self.asm.flush_if_silent(12), [])
        self.asm.push(tone(110), now=13)
        self.assertEqual(self.asm.push(silence(1300), now=14.3), [])

    def test_short_pause_keeps_one_long_question_fragment(self) -> None:
        now = 0.0
        self.asm.push(tone(400), now=now)
        now += 0.4
        self.asm.push(silence(500), now=now)
        now += 0.5
        self.asm.push(tone(400), now=now)
        now += 0.4
        closed = self.asm.push(silence(1300), now=now + 1.3)
        self.assertEqual(len(closed), 1)
        fragment = closed[0]
        self.assertGreater(fragment.duration_s, 1.2)
        self.assertTrue(fragment.had_speech)

    def test_completed_speech_is_emitted_once_after_silence(self) -> None:
        self.asm.push(tone(500), now=0.0)
        first = self.asm.push(silence(1300), now=1.8)
        second = self.asm.push(silence(500), now=2.3)
        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])

    def test_trailing_silence_is_not_required_for_next_question(self) -> None:
        self.asm.push(tone(400), now=0.0)
        first = self.asm.push(silence(1300), now=1.7)
        self.asm.push(tone(400), now=2.0)
        second = self.asm.push(silence(1300), now=3.7)
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)
        self.assertNotEqual(first[0].fragment_id, second[0].fragment_id)


if __name__ == "__main__":
    unittest.main()
