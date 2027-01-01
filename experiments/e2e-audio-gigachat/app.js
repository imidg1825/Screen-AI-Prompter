(function () {
  const CLIPS = [
    { id: "q1-regular", file: "audio/q1-regular.wav", title: "Обычный технический вопрос" },
    { id: "q2-long-pause", file: "audio/q2-long-pause.wav", title: "Длинный вопрос с паузой" },
    { id: "q3-choice", file: "audio/q3-choice.wav", title: "Вопрос с вариантами А–Г" },
    { id: "q4-statement", file: "audio/q4-statement.wav", title: "Реплика без вопроса" }
  ];
  const END_PAUSE_MS = 800;
  const STT_TIMEOUT_MS = 1200;
  const SpeechRecognitionCtor = window.SpeechRecognition || window.webkitSpeechRecognition;
  const player = document.getElementById("player");
  const startBtn = document.getElementById("startBtn");
  const statusEl = document.getElementById("status");
  const rowsEl = document.getElementById("rows");
  const logEl = document.getElementById("log");

  function now() { return Date.now(); }
  function log(line) { logEl.textContent += line + "\n"; }
  function setStatus(text) { statusEl.textContent = text; }
  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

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
    (results || []).forEach(function (item, index) {
      const clip = CLIPS[index] || { title: item.clip_id };
      const tr = document.createElement("tr");
      const recognized = (item.recognized_parts || []).join(" ");
      const marks = item.marks || {};
      tr.innerHTML = "<td>" + clip.title + "</td><td>" + (recognized || "—") +
        "</td><td>" + (item.extracted_question || "—") +
        "</td><td>" + (item.answer || "—") +
        "</td><td>" + fmt(item.recognition_ms) +
        "</td><td>" + fmt(item.extraction_ms) +
        "</td><td>" + fmt(item.model_first_fragment_ms) +
        "</td><td>" + fmt(item.full_ms) +
        "</td><td>" + String(item.model_requests || 0) +
        "</td><td>" + timeline(marks) + "</td>";
      rowsEl.appendChild(tr);
    });
  }

  function fmt(value) {
    return value === null || value === undefined ? "—" : Math.round(value) + " мс";
  }

  function rel(marks, key) {
    if (!marks || marks[key] == null || marks.audio_ended_at_ms == null) return "—";
    return Math.round(marks[key] - marks.audio_ended_at_ms) + " мс";
  }

  function timeline(marks) {
    return "конец WAV 0; interim " + rel(marks, "last_interim_at_ms") +
      "; final " + rel(marks, "last_final_at_ms") +
      "; закрытие STT " + rel(marks, "recognition_closed_at_ms") +
      "; вопрос " + rel(marks, "question_ready_at_ms") +
      "; HTTP " + rel(marks, "http_sent_at_ms") +
      "; первый текст " + rel(marks, "first_text_at_ms");
  }

  async function playClip(clip) {
    setStatus("Звучит: " + clip.title);
    await api("/api/clip-start", { clip_id: clip.id });
    player.src = clip.file;
    player.load();

    const pending = [];
    let lastInterim = "";
    let lastFinalAt = null;
    let recognition = null;
    let endedWait = null;
    let audioEndedAt = null;

    function startRecognition(track) {
      recognition = new SpeechRecognitionCtor();
      recognition.lang = "ru-RU";
      recognition.interimResults = true;
      recognition.continuous = true;
      recognition.onresult = function (event) {
        let interim = "";
        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          const text = event.results[i][0].transcript;
          if (event.results[i].isFinal) {
            lastInterim = "";
            lastFinalAt = now();
            pending.push(api("/api/final", { text: text, at_ms: lastFinalAt }));
            log("final: " + text);
          } else {
            interim += text;
          }
        }
        if (interim) {
          lastInterim = interim;
          pending.push(api("/api/interim", { text: interim, at_ms: now() }));
          log("interim: " + interim);
        }
      };
      recognition.onerror = function (event) {
        log("STT error: " + event.error);
      };
      recognition.onend = function () {
        if (endedWait) endedWait();
      };
      recognition.start(track);
    }

    await player.play();
    const stream = player.captureStream ? player.captureStream() : player.mozCaptureStream();
    const track = stream.getAudioTracks()[0];
    if (!track) throw new Error("Нет аудиодорожки тестового WAV");
    startRecognition(track);
    await new Promise(function (resolve) { player.onended = resolve; });
    audioEndedAt = now();
    await api("/api/audio-ended", { at_ms: audioEndedAt });
    log("audio-ended: " + clip.id);

    while (now() - audioEndedAt < STT_TIMEOUT_MS) {
      if (lastFinalAt !== null && lastFinalAt >= audioEndedAt) break;
      await sleep(50);
    }
    if (recognition) {
      const stopped = new Promise(function (resolve) { endedWait = resolve; setTimeout(resolve, 1500); });
      try { recognition.stop(); } catch (e) {}
      await stopped;
    }
    if (lastInterim) {
      lastFinalAt = now();
      pending.push(api("/api/final", { text: lastInterim, at_ms: lastFinalAt }));
      log("final-from-interim: " + lastInterim);
      lastInterim = "";
    }
    await Promise.all(pending);
    const closedAt = now();
    await api("/api/recognition-closed", { at_ms: closedAt });
    log("recognition-closed: " + Math.round(closedAt - audioEndedAt) + " мс после WAV");

    const pauseLeft = END_PAUSE_MS - (now() - audioEndedAt);
    if (pauseLeft > 0) await sleep(pauseLeft);
    await api("/api/tick", { at_ms: now() });
    const report = await fetch("/api/report").then(function (r) { return r.json(); });
    render(report.results);
  }

  startBtn.addEventListener("click", async function () {
    startBtn.disabled = true;
    logEl.textContent = "";
    try {
      if (!SpeechRecognitionCtor) throw new Error("Web Speech API недоступен");
      setStatus("Получение токена…");
      const started = await api("/api/run-start", {});
      if (started.error) throw new Error(started.error);
      for (const clip of CLIPS) {
        await playClip(clip);
        await sleep(500);
      }
      const report = await fetch("/api/report").then(function (r) { return r.json(); });
      render(report.results);
      setStatus("Прогон завершён. Проверено только тестовое аудио в браузере.");
      window.__E2E_REPORT__ = report;
    } catch (err) {
      setStatus("Ошибка: " + (err && err.message ? err.message : String(err)));
    } finally {
      await api("/api/run-stop", {});
      startBtn.disabled = false;
    }
  });
})();
