"""Ultra primary with Groq fallback. One whole answer, no mixed texts."""

from __future__ import annotations

from dataclasses import dataclass, field

FIRST_TEXT_TIMEOUT_S = 5.0
NORMAL_FULL_BUDGET_S = 5.0
FALLBACK_FULL_BUDGET_S = 7.0
RECOGNITION_DELAY_S = 1.4
TICK_S = 0.01


class VirtualClock:
    def __init__(self, start: float = 0.0) -> None:
        self._now = start

    def now(self) -> float:
        return self._now

    def sleep_until(self, target: float) -> None:
        if target > self._now:
            self._now = target


class ScriptedProvider:
    def __init__(self, name: str, script: list[dict]) -> None:
        self.name = name
        self.script = list(script)
        self.calls = 0
        self.cancelled = False
        self._started_at: float | None = None
        self._index = 0

    def start(self, now: float, prompt: str) -> None:
        del prompt
        self.calls += 1
        self._started_at = now
        self._index = 0
        self.cancelled = False

    def poll(self, now: float) -> list[dict]:
        if self._started_at is None:
            return []
        elapsed = now - self._started_at
        events: list[dict] = []
        while self._index < len(self.script) and self.script[self._index]["at"] <= elapsed:
            events.append(self.script[self._index])
            self._index += 1
        return events

    def next_event_at(self) -> float | None:
        if self._started_at is None or self._index >= len(self.script):
            return None
        return self._started_at + float(self.script[self._index]["at"])

    def cancel(self) -> None:
        self.cancelled = True


@dataclass
class FallbackResult:
    answer: str = ""
    used: str | None = None
    switched: bool = False
    switch_s: float | None = None
    first_text_s: float | None = None
    full_s: float | None = None
    full_from_question_end_s: float | None = None
    budget_s: float = NORMAL_FULL_BUDGET_S
    budget_exceeded: bool = False
    ultra_calls: int = 0
    groq_calls: int = 0
    error: str | None = None
    ignored_late_ultra: bool = False
    extra: dict = field(default_factory=dict)


def _meaningful(text: str) -> bool:
    return bool((text or "").strip())


def _advance(clock: VirtualClock, provider, deadline: float | None) -> None:
    candidates = [clock.now() + TICK_S]
    nxt = provider.next_event_at()
    if nxt is not None:
        candidates.append(nxt)
    if deadline is not None:
        candidates.append(deadline)
    target = min(item for item in candidates if item >= clock.now())
    if target == clock.now():
        target = clock.now() + TICK_S
    clock.sleep_until(target)


def _collect_until_done(
    provider,
    clock: VirtualClock,
    *,
    origin: float,
    timeout_s: float | None,
    allow_timeout_before_text: bool,
) -> tuple[str, str | None, float | None, bool]:
    parts: list[str] = []
    first_text_s: float | None = None
    started = clock.now()
    while True:
        events = provider.poll(clock.now())
        for event in events:
            kind = event.get("type")
            if provider.cancelled:
                continue
            if kind == "fragment":
                text = event.get("text") or ""
                if _meaningful(text) and first_text_s is None:
                    first_text_s = clock.now() - origin
                if text:
                    parts.append(text)
            elif kind in {"error", "quota"}:
                if first_text_s is None:
                    return "", event.get("text") or kind, first_text_s, False
                return "".join(parts), event.get("text") or kind, first_text_s, True
            elif kind == "done":
                answer = "".join(parts)
                if not _meaningful(answer):
                    return "", "empty answer", first_text_s, False
                return answer, None, first_text_s, True
        if (
            allow_timeout_before_text
            and first_text_s is None
            and timeout_s is not None
            and (clock.now() - started) >= timeout_s
        ):
            return "", "timeout", None, False
        deadline = None
        if allow_timeout_before_text and first_text_s is None and timeout_s is not None:
            deadline = started + timeout_s
        _advance(clock, provider, deadline)


def answer_with_fallback(primary, fallback, prompt: str, *, clock: VirtualClock | None = None) -> FallbackResult:
    clock = clock or VirtualClock()
    origin = clock.now()
    result = FallbackResult()
    primary.start(clock.now(), prompt)
    result.ultra_calls = primary.calls
    answer, error, first_text_s, displayed = _collect_until_done(
        primary,
        clock,
        origin=origin,
        timeout_s=FIRST_TEXT_TIMEOUT_S,
        allow_timeout_before_text=True,
    )
    if error is None and displayed:
        result.answer = answer
        result.used = primary.name
        result.first_text_s = first_text_s
        result.full_s = clock.now() - origin
        result.budget_s = NORMAL_FULL_BUDGET_S
    elif displayed:
        result.answer = answer
        result.used = primary.name
        result.first_text_s = first_text_s
        result.full_s = clock.now() - origin
        result.error = error
        result.budget_s = NORMAL_FULL_BUDGET_S
    else:
        primary.cancel()
        result.switched = True
        result.switch_s = clock.now() - origin
        fallback.start(clock.now(), prompt)
        result.groq_calls = fallback.calls
        fb_answer, fb_error, fb_first, fb_displayed = _collect_until_done(
            fallback,
            clock,
            origin=origin,
            timeout_s=None,
            allow_timeout_before_text=False,
        )
        late = primary.poll(clock.now())
        if late or primary.cancelled:
            result.ignored_late_ultra = True
        if fb_error is None and fb_displayed:
            result.answer = fb_answer
            result.used = fallback.name
            result.first_text_s = fb_first
            result.full_s = clock.now() - origin
        else:
            result.answer = ""
            result.used = None
            result.error = fb_error or error or "both models failed"
            result.full_s = clock.now() - origin
        result.budget_s = FALLBACK_FULL_BUDGET_S
    result.ultra_calls = primary.calls
    result.groq_calls = fallback.calls
    if result.full_s is not None:
        result.full_from_question_end_s = RECOGNITION_DELAY_S + result.full_s
        result.budget_exceeded = result.full_from_question_end_s > result.budget_s
    return result
