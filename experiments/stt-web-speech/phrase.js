(function () {
  const CHANNEL = "stt-web-speech-spike";
  const QUESTIONS = [
    { id: 1, file: "q1-general.wav", expected: "Какая столица Франции?" },
    { id: 2, file: "q2-programming.wav", expected: "Как в питоне открыть текстовый файл?" },
    { id: 3, file: "q3-number.wav", expected: "Сколько будет семнадцать плюс двадцать пять?" },
    { id: 4, file: "q4-compound.wav", expected: "Что такое список в питоне? И чем он отличается от кортежа?" },
    { id: 5, file: "q5-after-silence.wav", expected: "Зачем нужен цикл фор в питоне?", silenceBeforeMs: 10000 }
  ];
  const GAP_MS = 1800;

  const player = document.getElementById("player");
  const prepareBtn = document.getElementById("prepareBtn");
  const manualPlayBtn = document.getElementById("manualPlayBtn");
  const statusEl = document.getElementById("status");
  const channel = new BroadcastChannel(CHANNEL);

  let prepared = false;
  let playingSuite = false;
  let currentIndex = -1;
  let gapTimer = null;

  function setStatus(text) {
    statusEl.textContent = text;
  }

  function clearGap() {
    if (gapTimer) {
      clearTimeout(gapTimer);
      gapTimer = null;
    }
  }

  function loadQuestion(index) {
    currentIndex = index;
    player.src = QUESTIONS[index].file;
    player.load();
  }

  async function playCurrent(reason) {
    const question = QUESTIONS[currentIndex];
    try {
      player.currentTime = 0;
      await player.play();
      manualPlayBtn.hidden = true;
      setStatus("Звучит вопрос " + question.id + ": " + reason);
      channel.postMessage({
        type: "phrase-started",
        index: question.id,
        expected: question.expected,
        at: Date.now()
      });
    } catch (err) {
      playingSuite = false;
      manualPlayBtn.hidden = false;
      setStatus("Автозапуск недоступен. Нажмите «Воспроизвести набор вопросов».");
      channel.postMessage({ type: "playback-blocked", reason: err && err.name ? err.name : String(err) });
    }
  }

  function scheduleNext() {
    const finished = QUESTIONS[currentIndex];
    channel.postMessage({
      type: "phrase-ended",
      index: finished.id,
      expected: finished.expected,
      at: Date.now()
    });

    if (currentIndex >= QUESTIONS.length - 1) {
      playingSuite = false;
      setStatus("Набор вопросов закончен");
      channel.postMessage({ type: "suite-ended", at: Date.now() });
      return;
    }

    const next = QUESTIONS[currentIndex + 1];
    const waitMs = next.silenceBeforeMs || GAP_MS;
    if (next.silenceBeforeMs) {
      setStatus("Тишина " + (waitMs / 1000) + " с перед вопросом " + next.id);
      channel.postMessage({ type: "silence-started", beforeIndex: next.id, durationMs: waitMs, at: Date.now() });
    } else {
      setStatus("Пауза перед вопросом " + next.id);
    }

    gapTimer = setTimeout(function () {
      loadQuestion(currentIndex + 1);
      playCurrent("сигнал стенда");
    }, waitMs);
  }

  async function startSuite(reason) {
    if (playingSuite) {
      return;
    }
    playingSuite = true;
    clearGap();
    channel.postMessage({ type: "suite-started", at: Date.now(), reason: reason });
    loadQuestion(0);
    await playCurrent(reason);
  }

  prepareBtn.addEventListener("click", async function () {
    try {
      loadQuestion(0);
      player.muted = true;
      await player.play();
      player.pause();
      player.currentTime = 0;
      player.muted = false;
      prepared = true;
      prepareBtn.disabled = true;
      setStatus("Пять WAV подготовлены. Ждём сигнал стенда.");
      channel.postMessage({
        type: "ready",
        questions: QUESTIONS.map(function (item) {
          return { id: item.id, expected: item.expected };
        })
      });
    } catch (err) {
      prepared = false;
      setStatus("Не удалось подготовить WAV: " + (err && err.message ? err.message : String(err)));
    }
  });

  manualPlayBtn.addEventListener("click", function () {
    startSuite("ручная кнопка");
  });

  player.addEventListener("ended", function () {
    if (playingSuite) {
      scheduleNext();
    }
  });
  player.addEventListener("error", function () {
    playingSuite = false;
    setStatus("Ошибка загрузки WAV");
    channel.postMessage({ type: "playback-error", message: "HTMLAudioElement не смог открыть тестовый WAV" });
  });

  channel.onmessage = function (event) {
    const data = event.data || {};
    if (data.type === "hello" && prepared) {
      channel.postMessage({
        type: "ready",
        questions: QUESTIONS.map(function (item) {
          return { id: item.id, expected: item.expected };
        })
      });
      return;
    }
    if (data.type === "play-phrase") {
      if (!prepared) {
        setStatus("Сначала нажмите «Подготовить воспроизведение».");
        channel.postMessage({ type: "playback-blocked", reason: "not-prepared" });
        return;
      }
      startSuite("сигнал стенда");
    }
    if (data.type === "stop-playback") {
      playingSuite = false;
      clearGap();
      player.pause();
      setStatus("Воспроизведение остановлено стендом");
    }
  };
})();
