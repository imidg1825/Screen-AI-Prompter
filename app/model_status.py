"""In-memory provider snapshots. No credentials, prompts or raw errors."""
import threading
import time
from typing import NamedTuple

UNKNOWN = "неизвестно"
FREE_NEURONS = 10000


class BalanceLookup(NamedTuple):
    tokens: int | None
    reason: str = ""
    http_status: int | None = None
    usages: tuple = ()


def stamp():
    return time.strftime("%H:%M:%S")


def count(value):
    return value if type(value) is int and value >= 0 else None


def package_tokens(payload, model):
    items = payload.get("balance")
    if not isinstance(items, list):
        return None
    wanted = model.casefold()
    aliases = {wanted}
    if wanted == "gigachat-3-ultra":
        aliases.add("gigachat-ultra")
    exact = [count(item.get("value")) for item in items if isinstance(item, dict)
             and str(item.get("usage")).casefold() == wanted]
    if len(exact) == 1:
        return exact[0]
    if exact:
        return None
    matched = [count(item.get("value")) for item in items if isinstance(item, dict)
               and str(item.get("usage")).casefold() in aliases]
    return matched[0] if len(matched) == 1 else None


def quota(headers, unit):
    left = count(headers.get("remaining_" + unit))
    limit = count(headers.get("limit_" + unit))
    if left is None:
        return UNKNOWN, False
    return (str(left) if limit is None else f"{left}/{limit}",
            left == 0 or bool(limit and left * 10 <= limit))


class ModelStatus:
    def __init__(self, primary, backup):
        self.lock = threading.Lock()
        self.primary, self.backup = primary, backup
        self.balance = None
        self.balance_reason = "остаток ещё не получен"
        self.checking = False
        self.dirty = False
        self.next_check = 0
        self.balance_time = self.chat_time = self.audio_time = "—"
        self.chat = {}
        self.audio = {}
        self.cloudflare = {}
        self.reset()

    def reset(self):
        with self.lock:
            self.ticket = None
            self.active = "Активная модель · нет"
            self.tokens = [0, 0]
            self.incomplete = [False, False]

    def refresh(self, fetch):
        with self.lock:
            if self.checking:
                return None
            self.checking = True
            self.dirty = False
            self.next_check = time.monotonic() + 60

        def worker():
            try:
                result = fetch()
                if isinstance(result, BalanceLookup):
                    value = count(result.tokens)
                    reason = "" if value is not None else (result.reason or "баланс недоступен")
                else:
                    value = count(result)
                    reason = "" if value is not None else "баланс недоступен"
            except Exception:
                value, reason = None, "сеть недоступна"
            with self.lock:
                self.balance = value
                self.balance_reason = reason
                self.balance_time = stamp()
                self.checking = False

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        return thread

    def refresh_if_due(self, fetch):
        with self.lock:
            due = self.dirty and not self.ticket and time.monotonic() >= self.next_check
        if due:
            self.refresh(fetch)

    def whisper(self, limits):
        with self.lock:
            self.audio = dict(limits)
            self.audio_time = stamp()

    def set_cloudflare(self, snapshot):
        with self.lock:
            self.cloudflare = dict(snapshot)

    def begin(self):
        with self.lock:
            self.ticket = object()
            self.reason = ""
            self.active = "Запрос · " + self.primary
            return self.ticket

    def switch(self, ticket, reason):
        with self.lock:
            if self.ticket is ticket:
                self.reason = " · резерв из-за " + reason
                self.active = "Запрос · " + self.backup + self.reason

    def finish(self, ticket, result, ultra, groq):
        with self.lock:
            if self.ticket is not ticket:
                return
            self.ticket = None
            self.dirty |= bool(ultra.calls)
            for i, provider in enumerate((ultra, groq.inner)):
                if not (groq.calls if i else ultra.calls):
                    continue
                total = count((provider.usage or {}).get("total_tokens"))
                if total is None:
                    self.incomplete[i] = True
                else:
                    self.tokens[i] += total
            if groq.calls:
                self.chat = dict(groq.inner.rate_limits)
                self.chat_time = groq.inner.headers_time or stamp()
            used = result.get("used")
            if used:
                model = ultra.response_model if used == "ultra" else groq.response_model
                requested = self.primary if used == "ultra" else self.backup
                self.active = "Последний ответ · " + (model or "запрошена " + requested)
            else:
                self.active = "Нет ответа" if result else "Запрос отменён"
            self.active += self.reason

    def _usage(self, index):
        value = self.tokens[index]
        if self.incomplete[index]:
            return f"≥{value}" if value else UNKNOWN
        return str(value)

    def rows(self):
        with self.lock:
            if self.balance is None:
                balance = self.balance_reason or "баланс недоступен"
            else:
                balance = f"{self.balance} ток."
            when = "проверка…" if self.checking else self.balance_time
            requests, low = quota(self.chat, "requests_per_day")
            tokens, fast = quota(self.chat, "tokens_per_minute")
            audio, few = quota(self.audio, "requests_per_day")
            return [
                (self.active, False),
                (f"Основная · {self.primary} · {balance} · сеанс {self._usage(0)} ток. · {when}",
                 self.balance is not None and self.balance <= 1000),
                (f"Резерв Groq · {self.backup} · {requests} зап./сут · {tokens} ток./мин"
                 f" · сеанс {self._usage(1)} ток. · {self.chat_time}", low or fast),
                (f"Groq Whisper · {audio} зап./сут · остаток аудио (с) {UNKNOWN} · {self.audio_time}", few),
                (self._cloudflare_row(), bool(self.cloudflare.get("low"))),
            ]

    def _cloudflare_row(self):
        ready = self.cloudflare.get("ready") or "WAV 5/5, живая цепочка нет"
        left = self.cloudflare.get("neurons_left")
        if left is None:
            limit = "Neurons неизвестно"
        else:
            limit = f"{int(left)}/{FREE_NEURONS} Neurons"
        return f"Резерв Cloudflare Whisper · {ready} · {limit}"
