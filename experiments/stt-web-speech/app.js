(function () {
  const CHANNEL = "stt-web-speech-spike";
  const AUDIO_PRESENT_PEAK = 0.02;
  const SpeechRecognitionCtor = window.SpeechRecognition || window.webkitSpeechRecognition;
  const channel = new BroadcastChannel(CHANNEL);

  const apiStatus = document.getElementById("apiStatus");
  const sourceIndicator = document.getElementById("sourceIndicator");
  const phraseReady = document.getElementById("phraseReady");
  const startBtn = document.getElementById("startBtn");
  const stopBtn = document.getElementById("stopBtn");
  const probeBtn = document.getElementById("probeBtn");
  const interimText = document.getElementById("interimText");
  const finalText = document.getElementById("finalText");
  const errorBox = document.getElementById("errorBox");
  const outcomeBox = document.getElementById("outcomeBox");
  const eventLog = document.getElementById("eventLog");
  const rmsValue = document.getElementById("rmsValue");
  const peakValue = document.getElementById("peakValue");
  const maxRmsValue = document.getElementById("maxRmsValue");
  const maxPeakValue = document.getElementById("maxPeakValue");
  const rmsBar = document.getElementById("rmsBar");
  const phraseTableBody = document.querySelector("#phraseTable tbody");

  const defaultQuestions = [
    { id: 1, expected: "Какая столица Франции?" },
    { id: 2, expected: "Как в питоне открыть текстовый файл?" },
    { id: 3, expected: "Сколько будет семнадцать плюс двадцать пять?" },
    { id: 4, expected: "Что такое список в питоне? И чем он отличается от кортежа?" },
    { id: 5, expected: "Зачем нужен цикл фор в питоне?" }
  ];

  let recognition = null;
  let captureStream = null;
  let activeTrack = null;
  let running = false;
  let userStopped = false;
  let selectedSource = "system";
  let phrasePageReady = false;
  let playRequested = false;
  let trackObtained = false;
  let meterCtx = null;
  let meterTimer = null;
  let meterAnalyser = null;
  let meterBuffer = null;
  let maxRms = 0;
  let maxPeak = 0;
  let lastSttError = null;
  let spontaneousStops = 0;
  let resumeAttempts = 0;
  let resumeFailures = 0;
  let currentPhraseId = null;
  let phrases = [];

  function nowLabel() {
    const d = new Date();
    return d.toLocaleTimeString("ru-RU", { hour12: false }) + "." + String(d.getMilliseconds()).padStart(3, "0");
  }

  function logEvent(message) {
    const item = document.createElement("li");
    item.textContent = nowLabel() + " — " + message;
    eventLog.prepend(item);
  }

  function setError(message) {
    errorBox.textContent = message || "нет";
    if (message) {
      logEvent("ошибка: " + message);
    }
  }

  function selectedSourceValue() {
    const checked = document.querySelector('input[name="source"]:checked');
    return checked ? checked.value : null;
  }

  function updateSourceIndicator() {
    selectedSource = selectedSourceValue();
    sourceIndicator.textContent = selectedSource === "microphone"
      ? "Выбран источник: микрофон"
      : selectedSource === "system"
        ? "Выбран источник: системный звук через getDisplayMedia"
        : "Источник не выбран";
  }

  function resetPhraseRows(questions) {
    phrases = questions.map(function (item) {
      return {
        id: item.id,
        expected: item.expected,
        recognized: "",
        endedAt: null,
        delayMs: null,
        status: "ожидание"
      };
    });
    renderPhraseTable();
  }

  function renderPhraseTable() {
    phraseTableBody.innerHTML = "";
    phrases.forEach(function (phrase) {
      const row = document.createElement("tr");
      row.innerHTML = "<td>" + phrase.id + "</td><td>" + phrase.expected + "</td><td>" +
        (phrase.recognized || "—") + "</td><td>" +
        (phrase.delayMs === null ? "—" : phrase.delayMs + " мс") + "</td><td>" +
        phrase.status + "</td>";
      phraseTableBody.appendChild(row);
    });
  }

  function phraseById(id) {
    return phrases.filter(function (item) { return item.id === id; })[0];
  }

  function stopMeter() {
    if (meterTimer) {
      clearInterval(meterTimer);
      meterTimer = null;
    }
    meterAnalyser = null;
    meterBuffer = null;
    if (meterCtx) {
      meterCtx.close().catch(function () {});
      meterCtx = null;
    }
    rmsValue.textContent = "—";
    peakValue.textContent = "—";
    rmsBar.style.width = "0";
  }

  function stopTracks() {
    stopMeter();
    if (!captureStream) {
      activeTrack = null;
      return;
    }
    captureStream.getTracks().forEach(function (track) {
      track.stop();
    });
    captureStream = null;
    activeTrack = null;
    logEvent("захват дорожек остановлен");
  }

  function resetButtons(isRunning) {
    running = isRunning;
    startBtn.disabled = isRunning;
    stopBtn.disabled = !isRunning;
    document.querySelectorAll('input[name="source"]').forEach(function (input) {
      input.disabled = isRunning;
    });
  }

  function startMeter(track) {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    meterCtx = new AudioCtx();
    const source = meterCtx.createMediaStreamSource(new MediaStream([track]));
    meterAnalyser = meterCtx.createAnalyser();
    meterAnalyser.fftSize = 2048;
    source.connect(meterAnalyser);
    meterBuffer = new Float32Array(meterAnalyser.fftSize);
    maxRms = 0;
    maxPeak = 0;
    meterTimer = setInterval(updateMeter, 200);
    if (meterCtx.state === "suspended") {
      meterCtx.resume().catch(function () {});
    }
    logEvent("измеритель уровня запущен без воспроизведения и без записи");
  }

  function updateMeter() {
    if (!meterAnalyser || !meterBuffer) {
      return;
    }
    meterAnalyser.getFloatTimeDomainData(meterBuffer);
    let sumSq = 0;
    let peak = 0;
    for (let i = 0; i < meterBuffer.length; i += 1) {
      const sample = meterBuffer[i];
      const abs = Math.abs(sample);
      if (abs > peak) peak = abs;
      sumSq += sample * sample;
    }
    const rms = Math.sqrt(sumSq / meterBuffer.length);
    if (rms > maxRms) maxRms = rms;
    if (peak > maxPeak) maxPeak = peak;
    rmsValue.textContent = rms.toFixed(4);
    peakValue.textContent = peak.toFixed(4);
    maxRmsValue.textContent = maxRms.toFixed(4);
    maxPeakValue.textContent = maxPeak.toFixed(4);
    rmsBar.style.width = Math.min(100, Math.round(rms * 400)) + "%";
  }

  function audioWasPresent() {
    return maxPeak >= AUDIO_PRESENT_PEAK;
  }

  function markMissingPhrases() {
    phrases.forEach(function (phrase) {
      if (!phrase.recognized) {
        phrase.status = phrase.endedAt ? "пропуск" : phrase.status === "ожидание" ? "не прозвучал или пропуск" : phrase.status;
      }
    });
    renderPhraseTable();
  }

  function writeOutcome() {
    markMissingPhrases();
    const misses = phrases.filter(function (item) { return !item.recognized; }).length;
    const lines = [
      "дорожка получена: " + (trackObtained ? "да, это ещё не распознавание" : "нет"),
      "макс. peak: " + maxPeak.toFixed(4) + ", макс. RMS: " + maxRms.toFixed(4),
      "уровень звука выше порога " + AUDIO_PRESENT_PEAK + ": " + (audioWasPresent() ? "да" : "нет"),
      "пропуски фраз: " + misses + " из " + phrases.length,
      "самопроизвольные остановки STT: " + spontaneousStops,
      "попытки возобновления на той же дорожке: " + resumeAttempts,
      "неудачные возобновления: " + resumeFailures,
      "последняя ошибка STT: " + (lastSttError || "нет")
    ];
    let verdict;
    if (misses === 0 && phrases.length) {
      verdict = "исход: по всем фразам получен текст. Это проверка стенда, не точность продукта и не полная задержка ответа.";
    } else if (audioWasPresent()) {
      verdict = "исход: уровень звука есть, но часть фраз без текста или были остановки. Наличие дорожки не считается успешным распознаванием.";
    } else {
      verdict = "исход: полезный уровень звука не зафиксирован либо прогон неполный.";
    }
    lines.push(verdict);
    outcomeBox.textContent = lines.join("\n");
    logEvent(verdict);
  }

  async function probeTrackStartSupport() {
    if (!SpeechRecognitionCtor) {
      return { detail: "SpeechRecognition отсутствует" };
    }
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const dest = ctx.createMediaStreamDestination();
    const track = dest.stream.getAudioTracks()[0];
    track.stop();
    const probe = new SpeechRecognitionCtor();
    probe.lang = "ru-RU";
    const result = await new Promise(function (resolve) {
      let settled = false;
      const finish = function (value) {
        if (!settled) {
          settled = true;
          resolve(value);
        }
      };
      probe.onstart = function () {
        try { probe.abort(); } catch (e) {}
        finish({ detail: "start(track) не отверг остановленную дорожку. Приём аудиотрека не доказан." });
      };
      probe.onerror = function (event) {
        finish({ detail: "start(track) отверг неживую дорожку ошибкой " + event.error + ". Это не доказательство системного звука." });
      };
      try {
        probe.start(track);
      } catch (err) {
        finish({ detail: "start(track) выбросил " + err.name + " на остановленной дорожке. Это не доказательство системного звука." });
      }
      setTimeout(function () {
        try { probe.abort(); } catch (e) {}
        finish({ detail: "проверка start(track) не дала ясного отказа." });
      }, 1500);
    });
    try { await ctx.close(); } catch (e) {}
    return result;
  }

  function describeApi(trackProbe) {
    apiStatus.textContent = [
      "SpeechRecognition: " + (window.SpeechRecognition ? "есть" : "нет"),
      "webkitSpeechRecognition: " + (window.webkitSpeechRecognition ? "есть" : "нет"),
      "getDisplayMedia: " + (navigator.mediaDevices && navigator.mediaDevices.getDisplayMedia ? "есть" : "нет"),
      "BroadcastChannel: " + (window.BroadcastChannel ? "есть" : "нет"),
      "Проверка start(track): " + (trackProbe ? trackProbe.detail : "ещё не выполнена")
    ].join("\n");
  }

  async function acquireSystemTrack() {
    captureStream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true });
    const audioTracks = captureStream.getAudioTracks();
    captureStream.getVideoTracks().forEach(function (track) { track.stop(); });
    if (!audioTracks.length) {
      stopTracks();
      throw new Error("Захват не вернул аудиодорожку. Микрофон не подставлялся.");
    }
    const track = audioTracks[0];
    if (track.readyState !== "live") {
      stopTracks();
      throw new Error("Аудиодорожка системного звука неактивна. Микрофон не подставлялся.");
    }
    logEvent("получена дорожка системного звука: " + (track.label || "без имени"));
    return track;
  }

  async function acquireMicrophoneTrack() {
    captureStream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
    const track = captureStream.getAudioTracks()[0];
    if (!track) throw new Error("Микрофон не отдал аудиодорожку.");
    logEvent("получена дорожка микрофона: " + (track.label || "без имени"));
    return track;
  }

  function requestSuitePlayback() {
    if (selectedSource !== "system" || playRequested) return;
    playRequested = true;
    if (!phrasePageReady) {
      setError("Страница вопросов не подготовлена.");
      return;
    }
    channel.postMessage({ type: "play-phrase" });
    logEvent("стенд отправил сигнал запуска набора вопросов");
  }

  function bindRecognition(track, isResume) {
    recognition = new SpeechRecognitionCtor();
    recognition.lang = "ru-RU";
    recognition.interimResults = true;
    recognition.continuous = true;
    if ("processLocally" in recognition) {
      recognition.processLocally = false;
    }

    recognition.onstart = function () {
      logEvent(isResume ? "recognition resume start" : "recognition start");
      if (!isResume) requestSuitePlayback();
    };
    recognition.onaudiostart = function () { logEvent("audio start"); };
    recognition.onspeechstart = function () { logEvent("speech start"); };
    recognition.onspeechend = function () { logEvent("speech end"); };
    recognition.onresult = function (event) {
      let interim = "";
      let finalChunk = "";
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const transcript = event.results[i][0].transcript;
        if (event.results[i].isFinal) finalChunk += transcript;
        else interim += transcript;
      }
      if (interim) {
        interimText.textContent = interim;
        logEvent("промежуточный текст: " + interim);
      }
      if (finalChunk) {
        finalText.textContent = ((finalText.textContent === "—" ? "" : finalText.textContent + " ") + finalChunk).trim();
        interimText.textContent = "—";
        logEvent("финальный текст: " + finalChunk);
        const phrase = currentPhraseId ? phraseById(currentPhraseId) : null;
        if (phrase) {
          phrase.recognized = (phrase.recognized ? phrase.recognized + " " : "") + finalChunk.trim();
          phrase.status = "текст получен";
          if (phrase.endedAt !== null && phrase.delayMs === null) {
            phrase.delayMs = Date.now() - phrase.endedAt;
            logEvent("вопрос " + phrase.id + ": задержка " + phrase.delayMs + " мс");
          }
          renderPhraseTable();
        }
      }
    };
    recognition.onerror = function (event) {
      lastSttError = event.error + (event.message ? " — " + event.message : "");
      if (event.error === "no-speech") {
        logEvent("no-speech: сеанс не останавливаем, ждём ту же дорожку до кнопки Стоп");
        errorBox.textContent = "no-speech: будет попытка возобновления на той же дорожке";
        return;
      }
      setError("Распознавание: " + lastSttError);
    };
    recognition.onend = function () {
      logEvent("recognition end");
      if (!running || userStopped) {
        return;
      }
      spontaneousStops += 1;
      logEvent("самопроизвольная остановка STT №" + spontaneousStops);
      resumeSameTrack();
    };

    try {
      recognition.start(track);
      logEvent((isResume ? "повторно " : "") + "вызван recognition.start(track)");
    } catch (err) {
      if (selectedSource === "microphone" && !isResume) {
        recognition.start();
        logEvent("контрольный микрофон: recognition.start() без дорожки");
        return;
      }
      throw new Error("Браузер не принял аудиотрек: " + err.name + ". Микрофон вместо системного звука не запускался.");
    }
  }

  function resumeSameTrack() {
    if (!running || userStopped) return;
    if (!activeTrack || activeTrack.readyState !== "live") {
      resumeFailures += 1;
      setError("Возобновление невозможно: исходная дорожка недоступна. Микрофон не включался.");
      return;
    }
    if (selectedSource !== "system") {
      resumeFailures += 1;
      setError("Возобновление этого прогона разрешено только на системной дорожке.");
      return;
    }
    resumeAttempts += 1;
    setTimeout(function () {
      if (!running || userStopped) return;
      try {
        bindRecognition(activeTrack, true);
        logEvent("распознавание возобновлено на той же дорожке, микрофон не использовался");
      } catch (err) {
        resumeFailures += 1;
        setError("Не удалось возобновить распознавание на той же дорожке: " + err.message);
      }
    }, 300);
  }

  async function startSession() {
    setError("");
    updateSourceIndicator();
    if (selectedSource === "system" && !phrasePageReady) {
      setError("Сначала откройте вкладку с вопросами и нажмите «Подготовить воспроизведение».");
      return;
    }
    if (!SpeechRecognitionCtor) {
      setError("SpeechRecognition и webkitSpeechRecognition недоступны.");
      return;
    }

    userStopped = false;
    interimText.textContent = "—";
    finalText.textContent = "—";
    outcomeBox.textContent = "прогон идёт";
    lastSttError = null;
    playRequested = false;
    trackObtained = false;
    spontaneousStops = 0;
    resumeAttempts = 0;
    resumeFailures = 0;
    currentPhraseId = null;
    resetPhraseRows(defaultQuestions);

    try {
      activeTrack = selectedSource === "microphone" ? await acquireMicrophoneTrack() : await acquireSystemTrack();
      trackObtained = true;
      startMeter(activeTrack);
      bindRecognition(activeTrack, false);
      resetButtons(true);
      logEvent("сеанс запущен, источник: " + selectedSource);
    } catch (err) {
      stopTracks();
      resetButtons(false);
      setError(err && err.message ? err.message : String(err));
    }
  }

  function stopSession() {
    userStopped = true;
    channel.postMessage({ type: "stop-playback" });
    if (recognition) {
      try { recognition.onend = null; recognition.stop(); } catch (e) {}
      try { recognition.abort(); } catch (e) {}
      recognition = null;
    }
    writeOutcome();
    stopTracks();
    resetButtons(false);
    logEvent("сеанс остановлен вручную");
  }

  channel.onmessage = function (event) {
    const data = event.data || {};
    if (data.type === "ready") {
      phrasePageReady = true;
      phraseReady.textContent = "Страница вопросов подготовлена";
      if (data.questions) resetPhraseRows(data.questions);
      logEvent("страница вопросов готова");
    } else if (data.type === "phrase-started") {
      currentPhraseId = data.index;
      const phrase = phraseById(data.index);
      if (phrase) {
        phrase.status = "звучит";
        renderPhraseTable();
      }
      logEvent("начался вопрос " + data.index + ": " + data.expected);
    } else if (data.type === "phrase-ended") {
      const phrase = phraseById(data.index);
      if (phrase) {
        phrase.endedAt = data.at || Date.now();
        if (!phrase.recognized) phrase.status = "ждём текст";
        renderPhraseTable();
      }
      logEvent("закончился вопрос " + data.index);
    } else if (data.type === "silence-started") {
      logEvent("тишина " + data.durationMs + " мс перед вопросом " + data.beforeIndex);
    } else if (data.type === "suite-ended") {
      logEvent("набор вопросов закончен");
      writeOutcome();
    } else if (data.type === "playback-blocked") {
      setError("Автозапуск недоступен (" + data.reason + "). На вкладке вопросов нажмите «Воспроизвести набор вопросов».");
    } else if (data.type === "playback-error") {
      setError(data.message || "Ошибка тестового WAV");
    }
  };

  document.querySelectorAll('input[name="source"]').forEach(function (input) {
    input.addEventListener("change", updateSourceIndicator);
  });
  startBtn.addEventListener("click", startSession);
  stopBtn.addEventListener("click", stopSession);
  probeBtn.addEventListener("click", function () {
    probeTrackStartSupport().then(function (probe) {
      describeApi(probe);
      logEvent(probe.detail);
    });
  });

  describeApi(null);
  updateSourceIndicator();
  resetPhraseRows(defaultQuestions);
  channel.postMessage({ type: "hello" });
  logEvent("стенд загружен");
})();
