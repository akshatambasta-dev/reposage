import { useEffect, useState, type FormEvent } from "react";
import { motion } from "motion/react";
import { ExternalLink, Eye, EyeOff, KeyRound, ShieldCheck, Trash2, X } from "lucide-react";
import {
  getStoredGeminiKey,
  getStoredGitHubToken,
  isKeyPersistenceEnabled,
  setKeyPersistenceEnabled,
  setStoredGeminiKey,
  setStoredGitHubToken,
} from "../services/api";

const REPO_BLOB_BASE =
  "https://github.com/akshatambasta-dev/reposage/blob/main";

interface ApiKeyModalProps {
  publicMode: boolean;
  serverKeyConfigured: boolean;
  onClose: () => void;
  onKeysChanged: (hasGeminiKey: boolean) => void;
}

export function ApiKeyModal({
  publicMode,
  serverKeyConfigured,
  onClose,
  onKeysChanged,
}: ApiKeyModalProps) {
  const [geminiKey, setGeminiKey] = useState(() => getStoredGeminiKey());
  const [githubToken, setGithubToken] = useState(() => getStoredGitHubToken());
  const [rememberInBrowser, setRememberInBrowser] = useState(() =>
    isKeyPersistenceEnabled(),
  );
  const [showGeminiKey, setShowGeminiKey] = useState(false);
  const [showGithubToken, setShowGithubToken] = useState(false);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [onClose]);

  const handleSave = (e: FormEvent) => {
    e.preventDefault();
    const cleanGemini = geminiKey.trim();
    const cleanGithub = githubToken.trim();
    setKeyPersistenceEnabled(rememberInBrowser);
    setStoredGeminiKey(cleanGemini, rememberInBrowser);
    setStoredGitHubToken(cleanGithub, rememberInBrowser);
    setGeminiKey(cleanGemini);
    setGithubToken(cleanGithub);
    onKeysChanged(Boolean(cleanGemini));
    setSavedNotice(
      rememberInBrowser
        ? "Saved in this browser (localStorage)."
        : "Saved for this tab only (cleared when you close the tab).",
    );
  };

  const handleClear = () => {
    setKeyPersistenceEnabled(false);
    setRememberInBrowser(false);
    setStoredGeminiKey("", false);
    setStoredGitHubToken("", false);
    setGeminiKey("");
    setGithubToken("");
    onKeysChanged(false);
    setSavedNotice("Keys cleared from this browser.");
  };

  return (
    <motion.div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="api-key-modal-title"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      transition={{ duration: 0.16 }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <motion.div
        className="modal-card"
        initial={{ opacity: 0, y: 10, scale: 0.98 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        exit={{ opacity: 0, y: 8, scale: 0.98 }}
        transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
      >
        <div className="modal-header">
          <div
            className="modal-title"
            id="api-key-modal-title"
            style={{ display: "inline-flex", alignItems: "center", gap: 8 }}
          >
            <KeyRound size={15} color="#7cc4fa" />
            <span>API keys</span>
          </div>
          <button
            type="button"
            className="btn btn-ghost btn-icon btn-sm"
            aria-label="Close modal"
            onClick={onClose}
          >
            <X size={15} />
          </button>
        </div>

        <form onSubmit={handleSave}>
          <div className="modal-body">
            <div className="key-hint">
              {publicMode
                ? "Public mode is active. "
                : "Local mode is active. "}
              {serverKeyConfigured
                ? "A server Gemini key is configured, or you can override it with your own."
                : "No server Gemini key is configured — add your own key to ask questions and use Gemini embeddings."}
            </div>

            <label className="field-label">
              <span>Gemini API key</span>
              <div className="key-input-wrap">
                <input
                  className="input mono"
                  type={showGeminiKey ? "text" : "password"}
                  value={geminiKey}
                  onChange={(e) => {
                    setGeminiKey(e.target.value);
                    setSavedNotice(null);
                  }}
                  placeholder="AIza..."
                  autoComplete="off"
                  spellCheck={false}
                  autoFocus
                />
                <button
                  type="button"
                  className="btn btn-ghost btn-icon btn-sm key-reveal-btn"
                  aria-label={showGeminiKey ? "Hide Gemini API key" : "Show Gemini API key"}
                  onClick={() => setShowGeminiKey((v) => !v)}
                >
                  {showGeminiKey ? <EyeOff size={13} /> : <Eye size={13} />}
                </button>
              </div>
              <span className="key-hint">
                Kept in this tab only by default (wiped on tab close) and sent per request via HTTPS header.
              </span>
            </label>

            <label className="field-label">
              <span>GitHub token (optional)</span>
              <div className="key-input-wrap">
                <input
                  className="input mono"
                  type={showGithubToken ? "text" : "password"}
                  value={githubToken}
                  onChange={(e) => {
                    setGithubToken(e.target.value);
                    setSavedNotice(null);
                  }}
                  placeholder="ghp_... or github_pat_..."
                  autoComplete="off"
                  spellCheck={false}
                />
                <button
                  type="button"
                  className="btn btn-ghost btn-icon btn-sm key-reveal-btn"
                  aria-label={showGithubToken ? "Hide GitHub token" : "Show GitHub token"}
                  onClick={() => setShowGithubToken((v) => !v)}
                >
                  {showGithubToken ? <EyeOff size={13} /> : <Eye size={13} />}
                </button>
              </div>
              <span className="key-hint">
                Used for private GitHub repositories or higher rate limits.
              </span>
            </label>

            <label className="key-remember-row">
              <input
                type="checkbox"
                checked={rememberInBrowser}
                onChange={(e) => {
                  setRememberInBrowser(e.target.checked);
                  setSavedNotice(null);
                }}
              />
              <span>Remember in this browser across restarts (localStorage)</span>
            </label>

            <div className="key-trust-box">
              <div className="key-trust-header">
                <ShieldCheck size={13} color="#34d399" />
                <span>How your key is handled</span>
              </div>
              <ul className="key-trust-list">
                <li>Sent only in the <code className="mono">X-Gemini-API-Key</code> HTTPS header to call Gemini, then discarded.</li>
                <li>Never saved to any database, disk, or server log — zero analytics or third-party trackers.</li>
                <li>Free-tier keys from{" "}
                  <a
                    className="key-link"
                    href="https://aistudio.google.com/apikey"
                    target="_blank"
                    rel="noreferrer"
                  >
                    Google AI Studio
                  </a>{" "}
                  work and can be revoked anytime.
                </li>
              </ul>
              <div className="key-trust-links">
                <span className="key-hint">Inspect open-source code:</span>
                <a
                  className="key-link"
                  href={`${REPO_BLOB_BASE}/backend/app/api/request_context.py`}
                  target="_blank"
                  rel="noreferrer"
                >
                  request_context.py
                  <ExternalLink size={10} />
                </a>
                <a
                  className="key-link"
                  href={`${REPO_BLOB_BASE}/backend/app/api/chat.py`}
                  target="_blank"
                  rel="noreferrer"
                >
                  chat.py
                  <ExternalLink size={10} />
                </a>
                <a
                  className="key-link"
                  href={`${REPO_BLOB_BASE}/frontend/src/services/api.ts`}
                  target="_blank"
                  rel="noreferrer"
                >
                  api.ts
                  <ExternalLink size={10} />
                </a>
              </div>
            </div>

            {savedNotice && (
              <div className="key-hint" style={{ color: "var(--accent-emerald)" }}>
                {savedNotice}
              </div>
            )}
          </div>

          <div className="modal-footer key-actions-row">
            <button
              type="button"
              className="btn btn-ghost"
              onClick={handleClear}
            >
              <Trash2 size={12} />
              Clear keys
            </button>
            <div style={{ display: "inline-flex", gap: 8 }}>
              <button type="button" className="btn" onClick={onClose}>
                Close
              </button>
              <button type="submit" className="btn btn-primary">
                Save keys
              </button>
            </div>
          </div>
        </form>
      </motion.div>
    </motion.div>
  );
}
