import { useCallback, useEffect, useState } from "react";
import { motion, useReducedMotion } from "motion/react";
import { ChromeLogo } from "./chrome-logo/ChromeLogo";

interface LoadingScreenProps {
  ready: boolean;
  onDismiss: () => void;
  replayKey?: number;
}

const DEFAULT_LOGO_SIZE = 480;
const EASE_OUT_EXPO = [0.16, 1, 0.3, 1] as const;

function getResponsiveLogoSize(): number {
  if (typeof window === "undefined") return DEFAULT_LOGO_SIZE;
  return Math.round(
    Math.max(
      360,
      Math.min(540, Math.min(window.innerWidth, window.innerHeight) * 0.6),
    ),
  );
}

/**
 * Minimal full-viewport boot splash: ONLY the large raymarched 3D liquid-chrome
 * RepoSage emblem with ambient choreographed framing. Click anywhere to enter immediately.
 */
export function LoadingScreen({
  ready,
  onDismiss,
  replayKey = 0,
}: LoadingScreenProps) {
  const prefersReducedMotion = useReducedMotion();
  const [revealDone, setRevealDone] = useState(false);
  const [logoSize, setLogoSize] = useState<number>(getResponsiveLogoSize);

  const handleRevealComplete = useCallback(() => {
    setRevealDone(true);
  }, []);

  useEffect(() => {
    const handleResize = () => {
      setLogoSize(getResponsiveLogoSize());
    };
    window.addEventListener("resize", handleResize);
    return () => window.removeEventListener("resize", handleResize);
  }, []);

  useEffect(() => {
    setRevealDone(false);
    const cap = window.setTimeout(() => {
      setRevealDone(true);
    }, 2400);
    return () => window.clearTimeout(cap);
  }, [replayKey]);

  useEffect(() => {
    if (ready && revealDone) {
      const dwell = window.setTimeout(onDismiss, 550);
      return () => window.clearTimeout(dwell);
    }
  }, [ready, revealDone, onDismiss]);

  return (
    <motion.div
      className="loading-screen loading-screen-minimal"
      role="status"
      aria-label="Loading RepoSage"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0, transition: { duration: 0.45, ease: EASE_OUT_EXPO } }}
      transition={{ duration: 0.45, ease: EASE_OUT_EXPO }}
      onClick={onDismiss}
    >
      {/* Ambient breathing radial aura */}
      <motion.div
        key={`aura-${replayKey}`}
        className="loading-logo-aura"
        aria-hidden="true"
        initial={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, scale: 0.82 }}
        animate={
          prefersReducedMotion
            ? { opacity: 0.65 }
            : { opacity: [0.35, 0.85, 0.45], scale: [0.92, 1.08, 0.96] }
        }
        exit={{ opacity: 0, scale: 1.15, transition: { duration: 0.4, ease: EASE_OUT_EXPO } }}
        transition={
          prefersReducedMotion
            ? { duration: 0.35 }
            : {
                duration: 3.4,
                repeat: Infinity,
                repeatType: "mirror",
                ease: "easeInOut",
              }
        }
      />

      {/* Dual counter-rotating hairline rings */}
      <motion.div
        key={`ring-outer-${replayKey}`}
        className="loading-orbit-ring"
        aria-hidden="true"
        initial={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, scale: 0.78, rotate: 0 }}
        animate={
          prefersReducedMotion
            ? { opacity: 1 }
            : { opacity: 1, scale: 1, rotate: 360 }
        }
        exit={
          prefersReducedMotion
            ? { opacity: 0, transition: { duration: 0.3 } }
            : { opacity: 0, scale: 1.1, transition: { duration: 0.42, ease: EASE_OUT_EXPO } }
        }
        transition={
          prefersReducedMotion
            ? { duration: 0.4 }
            : {
                opacity: { duration: 0.9, ease: EASE_OUT_EXPO },
                scale: { duration: 0.9, ease: EASE_OUT_EXPO },
                rotate: { duration: 28, repeat: Infinity, ease: "linear" },
              }
        }
      />
      <motion.div
        key={`ring-inner-${replayKey}`}
        className="loading-orbit-ring-inner"
        aria-hidden="true"
        initial={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, scale: 0.78, rotate: 0 }}
        animate={
          prefersReducedMotion
            ? { opacity: 1 }
            : { opacity: 1, scale: 1, rotate: -360 }
        }
        exit={
          prefersReducedMotion
            ? { opacity: 0, transition: { duration: 0.3 } }
            : { opacity: 0, scale: 1.06, transition: { duration: 0.42, ease: EASE_OUT_EXPO } }
        }
        transition={
          prefersReducedMotion
            ? { duration: 0.4 }
            : {
                opacity: { duration: 0.9, delay: 0.06, ease: EASE_OUT_EXPO },
                scale: { duration: 0.9, delay: 0.06, ease: EASE_OUT_EXPO },
                rotate: { duration: 20, repeat: Infinity, ease: "linear" },
              }
        }
      />

      {/* Logo emblem wrapper (no visible text) */}
      <motion.div
        key={`logo-${replayKey}`}
        className="loading-content-minimal"
        initial={
          prefersReducedMotion
            ? { opacity: 0 }
            : { opacity: 0, scale: 0.84, filter: "blur(12px)" }
        }
        animate={
          prefersReducedMotion
            ? { opacity: 1 }
            : revealDone
              ? { opacity: 1, scale: [1, 1.02, 1], filter: "blur(0px)" }
              : { opacity: 1, scale: 1, filter: "blur(0px)" }
        }
        exit={
          prefersReducedMotion
            ? { opacity: 0, transition: { duration: 0.3 } }
            : {
                opacity: 0,
                scale: 1.07,
                filter: "blur(8px)",
                transition: { duration: 0.45, ease: EASE_OUT_EXPO },
              }
        }
        transition={
          prefersReducedMotion
            ? { duration: 0.35 }
            : revealDone
              ? {
                  scale: { duration: 2.8, repeat: Infinity, ease: "easeInOut" },
                  opacity: { duration: 0.25 },
                  filter: { duration: 0.25 },
                }
              : { duration: 0.85, ease: EASE_OUT_EXPO }
        }
      >
        <ChromeLogo
          size={logoSize}
          onRevealComplete={handleRevealComplete}
          replayKey={replayKey}
        />
      </motion.div>
    </motion.div>
  );
}
