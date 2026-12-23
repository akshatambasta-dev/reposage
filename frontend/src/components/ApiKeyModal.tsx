import { useEffect, useState, type FormEvent } from "react";
import { motion } from "motion/react";
import { Eye, EyeOff, KeyRound, Trash2, X } from "lucide-react";
import {
  getStoredGeminiKey,
  getStoredGitHubToken,
  setStoredGeminiKey,
  setStoredGitHubToken,
} from "../services/api";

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
    setStoredGeminiKey(cleanGemini);
    setStoredGitHubToken(cleanGithub);
    setGeminiKey(cleanGemini);
    setGithubToken(cleanGithub);
    onKeysChanged(Boolean(cleanGemini));
    setSavedNotice("Keys saved in this browser.");
  };

  const handleClear = () => {
    setStoredGeminiKey("");
    setStoredGitHubToken("");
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
                Stored only in this browser and sent per request via header — never saved to the server database.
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

            <p className="key-hint" style={{ margin: 0 }}>
              Need a Gemini key? Create one in{" "}
              <a
                className="key-link"
                href="https://aistudio.google.com/apikey"
                target="_blank"
                rel="noreferrer"
              >
                Google AI Studio
              </a>
              .
            </p>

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
