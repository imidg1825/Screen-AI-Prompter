const sessionStatus = document.getElementById("sessionStatus");
const sharingStatus = document.getElementById("sharingStatus");
const signInBtn = document.getElementById("signInBtn");
const disconnectBtn = document.getElementById("disconnectBtn");
const modelsBtn = document.getElementById("modelsBtn");
const modelSelect = document.getElementById("modelSelect");
const plusConfirm = document.getElementById("plusConfirm");
const confirmBtn = document.getElementById("confirmBtn");
const questionInput = document.getElementById("questionInput");
const askBtn = document.getElementById("askBtn");
const answerBox = document.getElementById("answerBox");
const latencyBox = document.getElementById("latencyBox");
const errorBox = document.getElementById("errorBox");

let sharing = false;
let plusConfirmed = false;
let selectedModel = "";

function showError(error) {
  if (!error) {
    errorBox.textContent = "—";
    return;
  }
  const code = error.code ? `${error.code}: ` : "";
  errorBox.textContent = `${code}${error.message || "Ошибка стенда."}`;
}

function setBusy(busy) {
  signInBtn.disabled = busy;
  disconnectBtn.disabled = busy;
  modelsBtn.disabled = busy || !sharing;
  modelSelect.disabled = busy || modelSelect.options.length === 0;
  plusConfirm.disabled = busy || !selectedModel;
  confirmBtn.disabled = busy || !selectedModel || !plusConfirm.checked;
  questionInput.disabled = busy || !plusConfirmed;
  askBtn.disabled = busy || !plusConfirmed;
}

async function refreshSession() {
  const response = await fetch("/api/session");
  const data = await response.json();
  sharing = Boolean(data.sharing);
  plusConfirmed = Boolean(data.plusConfirmed);
  selectedModel = data.selectedModel || selectedModel;
  sessionStatus.textContent = `Состояние: ${data.status}${data.account ? `, ${data.account}` : ""}`;
  sharingStatus.textContent = data.sharing
    ? "Plan usage: разрешение выдано"
    : "Plan usage: разрешение не выдано";
  if (data.error) showError(data.error);
  setBusy(false);
}

async function postJson(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw data;
  return data;
}

signInBtn.addEventListener("click", async () => {
  showError(null);
  setBusy(true);
  sessionStatus.textContent = "Состояние: открываю системный браузер для входа…";
  try {
    await postJson("/api/signin");
    modelSelect.innerHTML = "";
    plusConfirm.checked = false;
    answerBox.textContent = "—";
    latencyBox.textContent = "Задержка до первого фрагмента: —; до завершения: —";
    await refreshSession();
  } catch (error) {
    showError(error);
    setBusy(false);
  }
});

disconnectBtn.addEventListener("click", async () => {
  showError(null);
  setBusy(true);
  try {
    await postJson("/api/disconnect");
    modelSelect.innerHTML = "";
    plusConfirm.checked = false;
    selectedModel = "";
    await refreshSession();
  } catch (error) {
    showError(error);
    setBusy(false);
  }
});

modelsBtn.addEventListener("click", async () => {
  showError(null);
  setBusy(true);
  try {
    const data = await postJson("/api/models");
    modelSelect.innerHTML = "";
    for (const model of data.models || []) {
      const option = document.createElement("option");
      option.value = model.slug;
      option.textContent = `${model.displayName} (${model.slug})`;
      modelSelect.appendChild(option);
    }
    if (modelSelect.options.length) {
      selectedModel = modelSelect.value;
      await postJson("/api/select-model", { slug: selectedModel });
    }
    plusConfirm.checked = false;
    plusConfirmed = false;
    await refreshSession();
  } catch (error) {
    showError(error);
    setBusy(false);
  }
});

modelSelect.addEventListener("change", async () => {
  showError(null);
  selectedModel = modelSelect.value;
  plusConfirm.checked = false;
  plusConfirmed = false;
  try {
    await postJson("/api/select-model", { slug: selectedModel });
    await refreshSession();
  } catch (error) {
    showError(error);
  }
});

plusConfirm.addEventListener("change", () => setBusy(false));

confirmBtn.addEventListener("click", async () => {
  showError(null);
  setBusy(true);
  try {
    await postJson("/api/confirm-plus", { confirmed: plusConfirm.checked });
    await refreshSession();
  } catch (error) {
    showError(error);
    setBusy(false);
  }
});

askBtn.addEventListener("click", async () => {
  showError(null);
  answerBox.textContent = "";
  latencyBox.textContent = "Задержка до первого фрагмента: измеряется…";
  setBusy(true);
  try {
    const response = await fetch("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        model: selectedModel,
        question: questionInput.value,
      }),
    });
    if (!response.ok || !response.body) {
      const data = await response.json().catch(() => ({ message: "Запрос не выполнен." }));
      throw data;
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop() || "";
      for (const part of parts) {
        const eventLine = part.split("\n").find((line) => line.startsWith("event: "));
        const dataLine = part.split("\n").find((line) => line.startsWith("data: "));
        if (!eventLine || !dataLine) continue;
        const event = eventLine.slice(7);
        const data = JSON.parse(dataLine.slice(6));
        if (event === "delta") answerBox.textContent += data.text || "";
        if (event === "done") {
          if (!answerBox.textContent) answerBox.textContent = data.text || "—";
          latencyBox.textContent = `Задержка до первого фрагмента: ${data.firstDeltaMs ?? "нет"} мс; до завершения: ${data.completedMs} мс; модель: ${data.model}`;
        }
        if (event === "error") {
          showError(data);
          latencyBox.textContent = "Задержка не зафиксирована: запрос остановлен из-за ошибки или лимита.";
        }
      }
    }
  } catch (error) {
    showError(error);
  } finally {
    setBusy(false);
  }
});

refreshSession().catch((error) => showError({ message: error.message }));
