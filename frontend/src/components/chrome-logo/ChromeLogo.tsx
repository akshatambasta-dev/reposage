import { useEffect, useId, useRef, useState } from "react";
import { createRenderer } from "./renderer";

interface ChromeLogoProps {
  size?: number;
  className?: string;
  onRevealComplete?: () => void;
  replayKey?: number;
}

/**
 * Renders the RepoSage liquid-chrome 3D web emblem using the WebGPU raymarched
 * shader pipeline, with a seamless animated metallic SVG fallback when WebGPU
 * is unavailable or disabled.
 */
export function ChromeLogo({
  size = 240,
  className = "",
  onRevealComplete,
  replayKey = 0,
}: ChromeLogoProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [fallbackMode, setFallbackMode] = useState(false);
  const [webglActive, setWebglActive] = useState(false);
  const gradId = useId().replace(/:/g, "");

  useEffect(() => {
    let active = true;
    setFallbackMode(false);
    setWebglActive(false);
    const canvas = canvasRef.current;
    const container = containerRef.current;
    if (!canvas || !container) return;

    const renderer = createRenderer({
      canvas,
      container,
      onRevealComplete,
    });

    renderer.ready
      .then(() => {
        if (!active) return;
        setWebglActive(true);
        setFallbackMode(false);
      })
      .catch(() => {
        if (!active) return;
        setFallbackMode(true);
        setWebglActive(false);
      });

    return () => {
      active = false;
      renderer.dispose();
    };
  }, [onRevealComplete, replayKey]);

  // Ensure reveal callback still fires cleanly in SVG fallback mode
  useEffect(() => {
    if (!fallbackMode || !onRevealComplete) return;
    const reduced =
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const timer = window.setTimeout(onRevealComplete, reduced ? 200 : 1200);
    return () => window.clearTimeout(timer);
  }, [fallbackMode, onRevealComplete, replayKey]);

  return (
    <div
      ref={containerRef}
      className={`chrome-logo-stage ${className}`}
      style={{ width: size, height: size }}
    >
      {!fallbackMode && (
        <canvas
          ref={canvasRef}
          aria-label="RepoSage liquid-chrome 3D web emblem"
          className={`chrome-logo-canvas ${webglActive ? "is-ready" : ""}`}
        />
      )}

      {(fallbackMode || !webglActive) && (
        <svg
          className={`chrome-logo-fallback ${fallbackMode ? "is-active" : "is-priming"}`}
          viewBox="0 0 240 240"
          fill="none"
          role="img"
          aria-label="RepoSage liquid-chrome web emblem"
        >
          <defs>
            <linearGradient
              id={`chrome-metal-${gradId}`}
              x1="15%"
              y1="5%"
              x2="88%"
              y2="95%"
            >
              <stop offset="0%" stopColor="#f8fbff" />
              <stop offset="24%" stopColor="#8ca0b8" />
              <stop offset="48%" stopColor="#edf5ff" />
              <stop offset="70%" stopColor="#465568" />
              <stop offset="100%" stopColor="#c8dcf0" />
            </linearGradient>
            <linearGradient
              id={`chrome-rim-${gradId}`}
              x1="0%"
              y1="0%"
              x2="100%"
              y2="100%"
            >
              <stop offset="0%" stopColor="#7dd3fc" stopOpacity="0.95" />
              <stop offset="50%" stopColor="#e6edf5" stopOpacity="0.9" />
              <stop offset="100%" stopColor="#34d399" stopOpacity="0.7" />
            </linearGradient>
            <radialGradient id={`chrome-core-${gradId}`} cx="40%" cy="32%" r="65%">
              <stop offset="0%" stopColor="#ffffff" />
              <stop offset="42%" stopColor="#a9bed6" />
              <stop offset="100%" stopColor="#263140" />
            </radialGradient>
          </defs>

          {/* Outer silk web polygon */}
          <polygon
            points="120,28 200,74 200,166 120,212 40,166 40,74"
            stroke={`url(#chrome-rim-${gradId})`}
            strokeWidth="2.4"
            strokeLinejoin="round"
            opacity="0.72"
            className="chrome-svg-orbit"
          />

          {/* Six radial liquid filaments */}
          {[0, 60, 120, 180, 240, 300].map((deg) => {
            const rad = ((deg - 90) * Math.PI) / 180;
            const x2 = 120 + Math.cos(rad) * 92;
            const y2 = 120 + Math.sin(rad) * 92;
            return (
              <line
                key={deg}
                x1="120"
                y1="120"
                x2={x2}
                y2={y2}
                stroke={`url(#chrome-metal-${gradId})`}
                strokeWidth="7.5"
                strokeLinecap="round"
              />
            );
          })}

          {/* Inner sculpted hexagonal ring */}
          <polygon
            points="120,64 168.5,92 168.5,148 120,176 71.5,148 71.5,92"
            fill="rgba(12, 16, 23, 0.9)"
            stroke={`url(#chrome-metal-${gradId})`}
            strokeWidth="12"
            strokeLinejoin="round"
          />

          {/* Inner diamond core */}
          <polygon
            points="120,91 149,120 120,149 91,120"
            fill={`url(#chrome-core-${gradId})`}
            stroke="#f0f7ff"
            strokeWidth="1.5"
          />

          {/* Outer orbital liquid chrome nodes */}
          {[0, 60, 120, 180, 240, 300].map((deg) => {
            const rad = ((deg - 90) * Math.PI) / 180;
            const cx = 120 + Math.cos(rad) * 92;
            const cy = 120 + Math.sin(rad) * 92;
            return (
              <circle
                key={deg}
                cx={cx}
                cy={cy}
                r="13.5"
                fill={`url(#chrome-core-${gradId})`}
                stroke={`url(#chrome-rim-${gradId})`}
                strokeWidth="1.6"
              />
            );
          })}
        </svg>
      )}
    </div>
  );
}
