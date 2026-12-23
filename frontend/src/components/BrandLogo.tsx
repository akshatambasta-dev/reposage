import { useId } from "react";

interface BrandLogoProps {
  onClick?: () => void;
  compact?: boolean;
}

/**
 * Compact metallic-chrome hexagonal web sigil for the top bar.
 * Clicking replays the full 3D liquid-chrome intro screen.
 */
export function BrandLogo({ onClick, compact = false }: BrandLogoProps) {
  const id = useId().replace(/:/g, "");
  return (
    <button
      type="button"
      className="brand-button"
      onClick={onClick}
      title="Replay RepoSage 3D emblem intro"
    >
      <span className="brand-sigil-wrap" aria-hidden="true">
        <svg viewBox="0 0 40 40" width="26" height="26" fill="none">
          <defs>
            <linearGradient id={`sigil-${id}`} x1="10%" y1="0%" x2="90%" y2="100%">
              <stop offset="0%" stopColor="#f5f9ff" />
              <stop offset="32%" stopColor="#8fa4bd" />
              <stop offset="65%" stopColor="#e5f1fc" />
              <stop offset="100%" stopColor="#52657c" />
            </linearGradient>
            <linearGradient id={`sigil-rim-${id}`} x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stopColor="#7dd3fc" />
              <stop offset="100%" stopColor="#34d399" />
            </linearGradient>
          </defs>
          <polygon
            points="20,4 34,12 34,28 20,36 6,28 6,12"
            stroke={`url(#sigil-rim-${id})`}
            strokeWidth="1.2"
            opacity="0.72"
          />
          {[0, 60, 120, 180, 240, 300].map((deg) => {
            const rad = ((deg - 90) * Math.PI) / 180;
            return (
              <line
                key={deg}
                x1="20"
                y1="20"
                x2={20 + Math.cos(rad) * 16}
                y2={20 + Math.sin(rad) * 16}
                stroke={`url(#sigil-${id})`}
                strokeWidth="1.8"
                strokeLinecap="round"
              />
            );
          })}
          <polygon
            points="20,10 28.5,15 28.5,25 20,30 11.5,25 11.5,15"
            fill="#0d1118"
            stroke={`url(#sigil-${id})`}
            strokeWidth="2.4"
          />
          <polygon points="20,15 25,20 20,25 15,20" fill={`url(#sigil-${id})`} />
        </svg>
      </span>
      <span className="brand-wordmark">RepoSage</span>
      {!compact && <span className="brand-sub">Codebase Web</span>}
    </button>
  );
}
