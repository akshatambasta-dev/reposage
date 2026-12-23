import type {
  ChatRequest,
  ChatResponse,
  EvalRunRequest,
  EvalRunResult,
  FileContentOut,
  HealthOut,
  IndexRequest,
  IndexStatusOut,
  RepoGraphOut,
  RepoStructureOut,
  RepositoryCreate,
  RepositoryOut,
  SnapshotOut,
  TraceStep,
} from "../types/api";

const API_ORIGIN =
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(
    /\/+$/,
    "",
  ) ?? "";
const API_BASE = `${API_ORIGIN}/api`;

const SESSION_ID_STORAGE_KEY = "reposage_session_id";
const GEMINI_KEY_STORAGE_KEY = "reposage_gemini_api_key";
const GITHUB_TOKEN_STORAGE_KEY = "reposage_github_token";
const KEY_PERSIST_STORAGE_KEY = "reposage_persist_keys";
const SESSION_ID_PATTERN = /^[A-Za-z0-9_-]{24}$/;
const SESSION_ID_ALPHABET =
  "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-";

function safeGetFrom(storage: Storage | undefined, key: string): string {
  try {
    return storage?.getItem(key) ?? "";
  } catch {
    return "";
  }
}

function safeSetIn(storage: Storage | undefined, key: string, value: string): void {
  try {
    if (!storage) return;
    if (value) {
      storage.setItem(key, value);
    } else {
      storage.removeItem(key);
    }
  } catch {
    // Ignore storage quota or privacy-mode errors.
  }
}

function safeGetStorage(key: string): string {
  return safeGetFrom(window.localStorage, key);
}

function safeSetStorage(key: string, value: string): void {
  safeSetIn(window.localStorage, key, value);
}

function safeGetSecret(key: string): string {
  return (
    safeGetFrom(window.sessionStorage, key) ||
    safeGetFrom(window.localStorage, key)
  ).trim();
}

function safeSetSecret(key: string, value: string, persist: boolean): void {
  const clean = value.trim();
  if (!clean) {
    safeSetIn(window.sessionStorage, key, "");
    safeSetIn(window.localStorage, key, "");
    return;
  }
  if (persist) {
    safeSetIn(window.localStorage, key, clean);
    safeSetIn(window.sessionStorage, key, "");
  } else {
    safeSetIn(window.sessionStorage, key, clean);
    safeSetIn(window.localStorage, key, "");
  }
}

function generateSessionId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    const compact = crypto.randomUUID().replace(/-/g, "").slice(0, 24);
    if (SESSION_ID_PATTERN.test(compact)) return compact;
  }
  const bytes = new Uint8Array(24);
  if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
    crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i += 1) {
      bytes[i] = Math.floor(Math.random() * 256);
    }
  }
  let out = "";
  for (let i = 0; i < bytes.length; i += 1) {
    out += SESSION_ID_ALPHABET[bytes[i] % SESSION_ID_ALPHABET.length];
  }
  return out;
}

export function getSessionId(): string {
  const existing = safeGetStorage(SESSION_ID_STORAGE_KEY);
  if (SESSION_ID_PATTERN.test(existing)) return existing;
  const created = generateSessionId();
  safeSetStorage(SESSION_ID_STORAGE_KEY, created);
  return created;
}

export function isKeyPersistenceEnabled(): boolean {
  if (safeGetStorage(KEY_PERSIST_STORAGE_KEY) === "1") return true;
  return Boolean(
    safeGetFrom(window.localStorage, GEMINI_KEY_STORAGE_KEY) ||
      safeGetFrom(window.localStorage, GITHUB_TOKEN_STORAGE_KEY),
  );
}

export function setKeyPersistenceEnabled(persist: boolean): void {
  safeSetStorage(KEY_PERSIST_STORAGE_KEY, persist ? "1" : "");
}

export function getStoredGeminiKey(): string {
  return safeGetSecret(GEMINI_KEY_STORAGE_KEY);
}

export function setStoredGeminiKey(key: string, persist = false): void {
  safeSetSecret(GEMINI_KEY_STORAGE_KEY, key, persist);
}

export function getStoredGitHubToken(): string {
  return safeGetSecret(GITHUB_TOKEN_STORAGE_KEY);
}

export function setStoredGitHubToken(token: string, persist = false): void {
  safeSetSecret(GITHUB_TOKEN_STORAGE_KEY, token, persist);
}

export function buildAuthHeaders(): Record<string, string> {
  const headers: Record<string, string> = {
    "X-RepoSage-Session": getSessionId(),
  };
  const geminiKey = getStoredGeminiKey();
  if (geminiKey) {
    headers["X-Gemini-API-Key"] = geminiKey;
  }
  const githubToken = getStoredGitHubToken();
  if (githubToken) {
    headers["X-GitHub-Token"] = githubToken;
  }
  return headers;
}

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function parseErrorDetail(response: Response): Promise<string> {
  const fallback = `Request failed (${response.status} ${response.statusText})`;
  try {
    const text = await response.text();
    if (!text) return fallback;
    try {
      const json = JSON.parse(text) as { detail?: unknown; message?: unknown };
      if (typeof json.detail === "string") return json.detail;
      if (Array.isArray(json.detail)) {
        return json.detail
          .map((item) =>
            typeof item === "object" && item !== null && "msg" in item
              ? String((item as { msg: unknown }).msg)
              : String(item),
          )
          .join("; ");
      }
      if (typeof json.message === "string") return json.message;
      return text;
    } catch {
      return text.slice(0, 300);
    }
  } catch {
    return fallback;
  }
}

async function requestJson<T>(
  path: string,
  init?: RequestInit,
): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...buildAuthHeaders(),
      ...(init?.headers ?? {}),
    },
  });

  if (!response.ok) {
    const detail = await parseErrorDetail(response);
    throw new ApiError(detail, response.status);
  }

  return (await response.json()) as T;
}

export const api = {
  getHealth(): Promise<HealthOut> {
    return requestJson<HealthOut>("/health");
  },

  listRepositories(): Promise<RepositoryOut[]> {
    return requestJson<RepositoryOut[]>("/repositories");
  },

  createRepository(body: RepositoryCreate): Promise<RepositoryOut> {
    return requestJson<RepositoryOut>("/repositories", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  indexRepository(
    repositoryId: string,
    body: IndexRequest = {},
  ): Promise<SnapshotOut> {
    return requestJson<SnapshotOut>(
      `/repositories/${encodeURIComponent(repositoryId)}/index`,
      {
        method: "POST",
        body: JSON.stringify(body),
      },
    );
  },

  getRepositoryStatus(repositoryId: string): Promise<IndexStatusOut> {
    return requestJson<IndexStatusOut>(
      `/repositories/${encodeURIComponent(repositoryId)}/status`,
    );
  },

  getRepositoryStructure(repositoryId: string): Promise<RepoStructureOut> {
    return requestJson<RepoStructureOut>(
      `/repositories/${encodeURIComponent(repositoryId)}/structure`,
    );
  },

  getRepositoryGraph(
    repositoryId: string,
    commitSha?: string,
  ): Promise<RepoGraphOut> {
    const query = commitSha ? `?commit_sha=${encodeURIComponent(commitSha)}` : "";
    return requestJson<RepoGraphOut>(
      `/repositories/${encodeURIComponent(repositoryId)}/graph${query}`,
    );
  },

  getFileById(fileId: string): Promise<FileContentOut> {
    return requestJson<FileContentOut>(
      `/files/${encodeURIComponent(fileId)}`,
    );
  },

  getFileByPath(
    repositoryId: string,
    path: string,
  ): Promise<FileContentOut> {
    const encodedPath = encodeURIComponent(path);
    return requestJson<FileContentOut>(
      `/repositories/${encodeURIComponent(repositoryId)}/file?path=${encodedPath}`,
    );
  },

  chat(body: ChatRequest): Promise<ChatResponse> {
    return requestJson<ChatResponse>("/chat", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  listEvaluationDatasets(): Promise<string[]> {
    return requestJson<string[]>("/evaluations/datasets");
  },

  runEvaluation(body: EvalRunRequest): Promise<EvalRunResult> {
    return requestJson<EvalRunResult>("/evaluations/run", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },
};

export interface StreamChatHandlers {
  onStep: (step: TraceStep) => void;
  onResult: (result: ChatResponse) => void;
  onError: (message: string) => void;
}

/**
 * Consume the backend SSE stream (`POST /api/chat/stream`) using fetch + ReadableStream.
 * Supports multi-line payloads, arbitrary chunk boundaries, and AbortSignal cancellation.
 */
export async function streamChat(
  request: ChatRequest,
  handlers: StreamChatHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch(`${API_BASE}/chat/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      ...buildAuthHeaders(),
    },
    body: JSON.stringify(request),
    signal,
  });

  if (!response.ok) {
    const detail = await parseErrorDetail(response);
    handlers.onError(detail);
    return;
  }

  if (!response.body) {
    handlers.onError("Streaming response body was empty.");
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let receivedTerminalEvent = false;

  const dispatchBlock = (rawBlock: string) => {
    const lines = rawBlock.split(/\r?\n/);
    let eventName = "message";
    const dataLines: string[] = [];

    for (const line of lines) {
      if (!line || line.startsWith(":")) continue;
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }

    if (dataLines.length === 0) return;
    const rawData = dataLines.join("\n");

    let parsed: unknown;
    try {
      parsed = JSON.parse(rawData);
    } catch {
      if (eventName === "error") {
        receivedTerminalEvent = true;
        handlers.onError(rawData);
      }
      return;
    }

    if (eventName === "step") {
      handlers.onStep(parsed as TraceStep);
    } else if (eventName === "result") {
      receivedTerminalEvent = true;
      handlers.onResult(parsed as ChatResponse);
    } else if (eventName === "error") {
      receivedTerminalEvent = true;
      const detail =
        typeof parsed === "object" && parsed !== null && "detail" in parsed
          ? String((parsed as { detail: unknown }).detail)
          : "Stream returned an error.";
      handlers.onError(detail);
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() ?? "";

      for (const block of blocks) {
        if (block.trim()) {
          dispatchBlock(block);
        }
      }
    }

    // Flush any remaining decoder bytes and trailing event frame
    buffer += decoder.decode();
    if (buffer.trim()) {
      dispatchBlock(buffer);
    }

    if (!receivedTerminalEvent && !signal?.aborted) {
      handlers.onError("Investigation stream closed before returning a final result.");
    }
  } catch (error) {
    if (signal?.aborted) return;
    const message =
      error instanceof Error ? error.message : "Failed while reading event stream.";
    handlers.onError(message);
  } finally {
    reader.releaseLock();
  }
}
