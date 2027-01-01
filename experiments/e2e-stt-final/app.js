(function () {
  const CLIPS = [
    { id: "q1-regular", file: "audio/q1-regular.wav", title: "Обычный вопрос" },
    { id: "q2-long-pause", file: "audio/q2-long-pause.wav", title: "Длинный вопрос с паузой" },
    { id: "q3-choice", file: "audio/q3-choice.wav", title: "Вопрос с вариантами" }
  ];
  const SILENCE_RMS = 0.015;
  const EXTRACT_PAUSE_MS = 800;
  const NATURAL_WAIT_MS = 4000;
  const SpeechRecognitionCtor = window.SpeechRecognition || window.webkitSpeechRecognition;
  const player = document.getElementById("player");
  const compareBtn = document.getElementById("compareBtn");
  const shortBtn = document.getElementById("shortBtn");
  const statusEl = document.getElementById("status");
  const rowsEl = document.getElementById("rows");
  const logEl = document.getElementById("log");

  function now() { return Date.now(); }
  function log(line) { logEl.textContent += line + "\n"; }
  function setStatus(text) { statusEl.textContent = text; }
  function sleep(ms) { return new Promise(function (resolve) { setTimeout(resolve, ms); }); }

  async function api(path, body) {
    const response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {})
    });
    return response.json();
  }

  function render(results) {
    rowsEl.innerHTML = "";
    (results || []).forEach(function (item) {
      const clip = CLIPS.filter(function (c) { return c.id === item.clip_id; })[0] || { title: item.clip_id };
      const tr = document.createElement("tr");
      tr.innerHTML = "<td>" + (item.mode || "—") + "</td><td>" + clip.title +
        "</td><td>" + (item.recognized || "—") +
        "</td><td>" + (item.extracted_question || "—") +
        "</td><td>" + (item.final_delay_ms == null ? "—" : Math.round(item.final_delay_ms) + " мс") +
        "</td><td>" + (item.native_final ? "да" : "нет") + "</td>";
      rowsEl.appendChild(tr);
    });
  }

  function startMeter(stream) {
    const ctx = new AudioContext();
    const source = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 2048;
    source.connect(analyser);
    const buffer = new Float32Array(analyser.fftSize);
    const state = { heardSpeech: false, lastLoudAt: now(), rms: 0, timer: null };
    state.timer = setInterval(function () {
      analyser.getFloatTimeDomainData(buffer);
      let sum = 0;
      for (let i = 0; i < buffer.length; i += 1) sum += buffer[i] * buffer[i];
      state.rms = Math.sqrt(sum / buffer.length);
      if (state.rms >= SILENCE_RMS) {
        state.heardSpeech = true;
        state.lastLoudAt = now();
      }
    }, 50);
    state.stop = function () {
      clearInterval(state.timer);
      ctx.close();
    };
    state.silenceMs = function () {
      return state.heardSpeech ? now() - state.lastLoudAt : 0;
    };
    return state;
  }

  async function playClip(mode, clip) {
    setStatus(mode + ": " + clip.title);
    await api("/api/clip-start", { mode: mode, clip_id: clip.id });
    player.src = clip.file;
    player.load();

    const pending = [];
    let lastInterim = "";
    let lastFinalAt = null;
    let nativeFinalAfterSilence = false;
    let recognition = null;
    let endedWait = null;
    let wavEndedAt = null;
    let meter = null;
    let track = null;
    let stopping = false;
    let recognitionActive = false;

    function startRecognition() {
      recognition = new SpeechRecognitionCtor();
      recognition.lang = "ru-RU";
      recognition.interimResults = true;
      recognition.continuous = true;
      recognitionActive = true;
      recognition.onresult = function (event) {
        let interim = "";
        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          const text = event.results[i][0].transcript;
          if (event.results[i].isFinal) {
            lastInterim = "";
            lastFinalAt = now();
            if (meter && meter.silenceMs() >= 200) nativeFinalAfterSilence = true;
            pending.push(api("/api/final", { text: text, at_ms: lastFinalAt }));
            log(mode + " final: " + text);
          } else {
            interim += text;
          }
        }
        if (interim) {
          lastInterim = interim;
          pending.push(api("/api/interim", { text: interim, at_ms: now() }));
          log(mode + " interim: " + interim);
        }
      };
      recognition.onspeechend = function () {
        api("/api/event", { type: "speechend", at_ms: now(), mode: mode, clip_id: clip.id });
        log(mode + " speechend");
      };
      recognition.onsoundend = function () {
        api("/api/event", { type: "soundend", at_ms: now(), mode: mode, clip_id: clip.id });
        log(mode + " soundend");
      };
      recognition.onerror = function (event) { log(mode + " STT error: " + event.error); };
      recognition.onend = function () {
        recognitionActive = false;
        if (endedWait) endedWait();
      };
      recognition.start(track);
    }

    async function stopRecognition() {
      if (!recognitionActive || stopping) return;
      stopping = true;
      const stopped = new Promise(function (resolve) { endedWait = resolve; setTimeout(resolve, 1500); });
      try { recognition.stop(); } catch (e) {}
      await stopped;
      stopping = false;
      recognitionActive = false;
    }

    await player.play();
    const stream = player.captureStream ? player.captureStream() : player.mozCaptureStream();
    track = stream.getAudioTracks()[0];
    if (!track) throw new Error("Нет аудиодорожки тестового WAV");
    meter = startMeter(stream);
    startRecognition();

    let playbackDone = false;
    const playback = new Promise(function (resolve) { player.onended = function () { playbackDone = true; resolve(); }; });
    while (!playbackDone) {
      if (mode === "silence-400" && meter.heardSpeech && meter.silenceMs() >= 400 && recognitionActive) {
        await stopRecognition();
        log(mode + " stop on silence during playback");
      }
      if (mode === "silence-400" && meter.rms >= SILENCE_RMS && !recognitionActive && !stopping) {
        startRecognition();
        log(mode + " restart on sound");
      }
      await sleep(50);
    }
    await playback;
    wavEndedAt = now();
    await api("/api/wav-ended", { at_ms: wavEndedAt });
    log(mode + " wav-ended measure: " + clip.id);

    if (mode === "natural") {
      const until = now() + NATURAL_WAIT_MS;
      while (now() < until) {
        if (lastFinalAt !== null && lastFinalAt >= wavEndedAt) break;
        await sleep(50);
      }
    } else if (mode === "forced-1200") {
      while (now() - wavEndedAt < 1200) {
        if (lastFinalAt !== null && lastFinalAt >= wavEndedAt) break;
        await sleep(50);
      }
      await stopRecognition();
    } else if (mode === "silence-400") {
      const until = now() + NATURAL_WAIT_MS;
      while (now() < until) {
        if (lastFinalAt !== null && lastFinalAt >= wavEndedAt) break;
        if (meter.heardSpeech && meter.silenceMs() >= 400) {
          await stopRecognition();
          break;
        }
        await sleep(50);
      }
    }

    await Promise.all(pending);
    const extractUntil = now() + 1200;
    while (now() < extractUntil) {
      const silenceMs = meter.silenceMs();
      if (silenceMs >= EXTRACT_PAUSE_MS) {
        await api("/api/silence", { silence_ms: silenceMs });
        break;
      }
      await sleep(50);
    }
    meter.stop();
    const report = await fetch("/api/report").then(function (r) { return r.json(); });
    render(report.results);
  }

  async function runModes(modes) {
    compareBtn.disabled = true;
    shortBtn.disabled = true;
    logEl.textContent = "";
    try {
      if (!SpeechRecognitionCtor) throw new Error("Web Speech API недоступен");
      await api("/api/run-start", {});
      for (const mode of modes) {
        for (const clip of CLIPS) {
          await playClip(mode, clip);
          await sleep(400);
        }
      }
      const report = await fetch("/api/report").then(function (r) { return r.json(); });
      render(report.results);
      setStatus("Прогон завершён. Проверено только тестовое аудио, без GigaChat.");
      window.__STT_FINAL_REPORT__ = report;
    } catch (err) {
      setStatus("Ошибка: " + (err && err.message ? err.message : String(err)));
    } finally {
      compareBtn.disabled = false;
      shortBtn.disabled = false;
    }
  }

  compareBtn.addEventListener("click", function () { runModes(["natural", "forced-1200"]); });
  shortBtn.addEventListener("click", function () { runModes(["silence-400"]); });
})();
