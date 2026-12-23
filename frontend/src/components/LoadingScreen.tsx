import { useCallback, useEffect, useState } from "react";
import { motion } from "motion/react";
import { ChromeLogo } from "./chrome-logo/ChromeLogo";

interface LoadingScreenProps {
  ready: boolean;
  onDismiss: () => void;
  replayKey?: number;
}

/**
 * Minimal full-viewport boot splash: ONLY the large raymarched 3D liquid-chrome
 * RepoSage emblem and the RepoSage wordmark. Click anywhere to enter immediately.
 */
export function LoadingScreen({
  ready,
  onDismiss,
  replayKey = 0,
}: LoadingScreenProps) {
  const [revealDone, setRevealDone] = useState(false);

  const handleRevealComplete = useCallback(() => {
    setRevealDone(true);
  }, []);

  useEffect(() => {
    setRevealDone(false);
    const cap = window.setTimeout(() => {
      setRevealDone(true);
    }, 2300);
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
      aria-label="RepoSage loading"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0, scale: 1.03 }}
      transition={{ duration: 0.45, ease: [0.16, 1, 0.3, 1] }}
      onClick={onDismiss}
    >
      <div className="loading-orbit-ring" aria-hidden="true" />
      <motion.div
        className="loading-content-minimal"
        initial={{ opacity: 0, scale: 0.94 }}
        animate={{ opacity: 1, scale: 1 }}
        transition={{ duration: 0.65, ease: [0.16, 1, 0.3, 1] }}
      >
        <ChromeLogo
          size={340}
          onRevealComplete={handleRevealComplete}
          replayKey={replayKey}
        />
        <h1 className="loading-wordmark-hero">RepoSage</h1>
      </motion.div>
    </motion.div>
  );
}
