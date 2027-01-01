import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { dirname, extname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { mkdir } from "node:fs/promises";
import { createChatGPT, CHATGPT_USAGE_URL } from "@siwc/local";
import { createWindowsDpapiEncryption } from "./dpapi.js";

const ROOT = dirname(fileURLToPath(import.meta.url));
const PUBLIC_DIR = join(ROOT, "public");
const UI_HOST = "127.0.0.1";
const UI_PORT = 8770;
const STORAGE_DIR = join(process.env.LOCALAPPDATA || process.env.USERPROFILE || ROOT, "screen-prompter-chatgpt-sign-in-stand");
const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
};

const encryption = createWindowsDpapiEncryption();
if (!encryption.isAvailable()) {
  console.error("Стенд остановлен: DPAPI текущего пользователя недоступен.");
  process.exit(1);
}

await mkdir(STORAGE_DIR, { recursive: true });

const chatgpt = createChatGPT({
  appName: "Экранный суфлёр стенд",
  appId: "sufler-chatgpt-stand",
  redirectPort: 0,
  storageDir: STORAGE_DIR,
  sendHostId: true,
  credentialEncryption: encryption,
});

let plusConfirmed = false;
let selectedModel = "";
let requestInFlight = false;

function redact(text) {
  return String(text || "")
    .replace(/Bearer\s+[A-Za-z0-9._\-]+/gi, "[скрыто]")
    .replace(/eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}/g, "[скрыто]");
}

function publicError(error) {
  return {
    code: typeof error?.code === "string" ? error.code : "stand_error",
    message: redact(error?.message || "Ошибка стенда."),
    status: typeof error?.status === "number" ? error.status : undefined,
    requestId: typeof error?.requestId === "string" ? error.requestId : undefined,
  };
}

function sendJson(response, status, body) {
  const payload = JSON.stringify(body);
  response.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
  });
  response.end(payload);
}

async function readJson(request) {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  if (!chunks.length) return {};
  return JSON.parse(Buffer.concat(chunks).toString("utf8"));
}

async function serveStatic(request, response) {
  const url = new URL(request.url || "/", `http://${UI_HOST}:${UI_PORT}`);
  const relative = url.pathname === "/" ? "/index.html" : url.pathname;
  if (relative.includes("..")) {
    response.writeHead(400).end("Bad request");
    return;
  }
  try {
    const filePath = join(PUBLIC_DIR, relative);
    const body = await readFile(filePath);
    response.writeHead(200, {
      "Content-Type": MIME[extname(filePath)] || "application/octet-stream",
      "Cache-Control": "no-store",
    });
    response.end(body);
  } catch {
    response.writeHead(404).end("Not found");
  }
}

async function sessionPayload() {
  const session = await chatgpt.getSession();
  return {
    status: session.status,
    sharing: Boolean(session.sharing),
    account: session.identity?.email || session.profileLabel || "",
    plusConfirmed,
    selectedModel,
    usageUrl: CHATGPT_USAGE_URL,
    error: session.error ? publicError(session.error) : null,
  };
}

const server = createServer(async (request, response) => {
  const url = new URL(request.url || "/", `http://${UI_HOST}:${UI_PORT}`);

  try {
    if (request.method === "GET" && url.pathname === "/api/session") {
      sendJson(response, 200, await sessionPayload());
      return;
    }

    if (request.method === "POST" && url.pathname === "/api/signin") {
      plusConfirmed = false;
      selectedModel = "";
      const session = await chatgpt.signIn();
      sendJson(response, 200, {
        status: session.status,
        sharing: Boolean(session.sharing),
        account: session.identity?.email || session.profileLabel || "",
      });
      return;
    }

    if (request.method === "POST" && url.pathname === "/api/models") {
      const session = await chatgpt.getSession();
      if (!session.sharing) {
        sendJson(response, 409, {
          code: "sharing_not_enabled",
          message: "Разрешение plan usage не выдано. Тестовый запрос не выполняется.",
        });
        return;
      }
      const models = await chatgpt.listModels();
      sendJson(response, 200, {
        models: models.map((model) => ({ slug: model.slug, displayName: model.displayName })),
      });
      return;
    }

    if (request.method === "POST" && url.pathname === "/api/select-model") {
      const body = await readJson(request);
      const slug = typeof body.slug === "string" ? body.slug.trim() : "";
      if (!slug) {
        sendJson(response, 400, { code: "model_required", message: "Выберите модель из списка аккаунта." });
        return;
      }
      selectedModel = slug;
      plusConfirmed = false;
      sendJson(response, 200, { selectedModel });
      return;
    }

    if (request.method === "POST" && url.pathname === "/api/confirm-plus") {
      const body = await readJson(request);
      if (body.confirmed !== true) {
        plusConfirmed = false;
        sendJson(response, 400, {
          code: "plus_confirmation_required",
          message: "Подтвердите, что расходуется только лимит подписки Plus и credits отключены.",
        });
        return;
      }
      if (!selectedModel) {
        sendJson(response, 409, { code: "model_required", message: "Сначала выберите модель." });
        return;
      }
      plusConfirmed = true;
      sendJson(response, 200, { plusConfirmed: true });
      return;
    }

    if (request.method === "POST" && url.pathname === "/api/ask") {
      if (requestInFlight) {
        sendJson(response, 409, { code: "busy", message: "Дождитесь окончания текущего запроса." });
        return;
      }
      if (!plusConfirmed) {
        sendJson(response, 409, {
          code: "plus_confirmation_required",
          message: "Сначала подтвердите расход только лимита Plus.",
        });
        return;
      }
      const session = await chatgpt.getSession();
      if (!session.sharing) {
        sendJson(response, 409, {
          code: "sharing_not_enabled",
          message: "Разрешение plan usage не выдано. Тестовый запрос не выполняется.",
        });
        return;
      }
      const body = await readJson(request);
      const question = typeof body.question === "string" ? body.question.trim() : "";
      const model = typeof body.model === "string" ? body.model.trim() : selectedModel;
      if (!question || !model) {
        sendJson(response, 400, { code: "invalid_request", message: "Нужны выбранная модель и текстовый вопрос." });
        return;
      }

      requestInFlight = true;
      response.writeHead(200, {
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-store",
        Connection: "keep-alive",
      });

      const startedAt = Date.now();
      let firstDeltaAt = 0;
      const writeEvent = (event, data) => {
        response.write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
      };

      try {
        const result = await chatgpt.streamResponse({
          model,
          input: question,
          instructions: "Ответь кратко по-русски. Это проверка потоковой генерации стенда.",
          onDelta(delta) {
            if (!firstDeltaAt && String(delta).trim()) firstDeltaAt = Date.now();
            writeEvent("delta", { text: delta });
          },
        });
        const finishedAt = Date.now();
        writeEvent("done", {
          text: result.text,
          firstDeltaMs: firstDeltaAt ? firstDeltaAt - startedAt : null,
          completedMs: finishedAt - startedAt,
          model,
        });
      } catch (error) {
        writeEvent("error", publicError(error));
      } finally {
        requestInFlight = false;
        response.end();
      }
      return;
    }

    if (request.method === "POST" && url.pathname === "/api/disconnect") {
      plusConfirmed = false;
      selectedModel = "";
      await chatgpt.disconnect();
      sendJson(response, 200, await sessionPayload());
      return;
    }

    if (request.method === "GET") {
      await serveStatic(request, response);
      return;
    }

    response.writeHead(405).end("Method not allowed");
  } catch (error) {
    if (!response.headersSent) sendJson(response, 500, publicError(error));
    else response.end();
  }
});

server.listen(UI_PORT, UI_HOST, () => {
  console.log(`Стенд Sign in with ChatGPT: http://${UI_HOST}:${UI_PORT}/`);
  console.log("Пароль не запрашивается. Токены в интерфейс и журнал не выводятся.");
});
