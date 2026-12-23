import { useEffect, useRef } from "react";
import { createFluidRenderer } from "./renderer";

interface FluidBackdropProps {
  enabled: boolean;
}

/**
 * Ambient passive Navier-Stokes fluid canvas rendered behind frosted
 * liquid-glass panes in Normal mode. Automatically silent if WebGPU is absent.
 */
export function FluidBackdrop({ enabled }: FluidBackdropProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    if (!enabled) return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const renderer = createFluidRenderer(canvas);
    void renderer.ready;
    return () => renderer.dispose();
  }, [enabled]);

  if (!enabled) return null;

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      className="ambient-gpu-canvas fluid-backdrop-canvas"
    />
  );
}
