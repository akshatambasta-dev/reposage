import { useEffect, useRef, type RefObject } from "react";
import { cancelFrame, frame as motionFrame, frameData } from "motion";
import { clock, frame, init, surface, type Gpu, type Surface } from "vgpu";

import { clamp, createDynamics, type CardSample } from "./liquid-dynamics";
import { createPipeline, DEFAULT_LOOK } from "./liquid-pipeline";

interface LiquidGlassCanvasProps {
  containerRef: RefObject<HTMLElement | null>;
  dimWhenPanelOpen?: boolean;
}

/**
 * Faithful WebGPU refractive liquid-glass backdrop adapted from `liquid-layout.zip`.
 * Measures every mounted `[data-liquid-card]` element inside `containerRef` on
 * Motion's `postRender` frameloop and toggles `.has-liquid-gpu` on `containerRef`
 * so DOM cards drop their opaque CSS fills and become authentically transparent
 * over the WebGPU drafting grid & refracting smoked glass.
 */
export function LiquidGlassCanvas({
  containerRef,
  dimWhenPanelOpen = true,
}: LiquidGlassCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    let disposed = false;
    let gpu: Gpu | undefined;
    let canvasSurface: Surface | undefined;
    let stopLoop: (() => void) | undefined;

    const canvas = canvasRef.current;
    const container = containerRef.current;
    if (!canvas || !container) return;

    const reducedMotion =
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    const initGlass = async () => {
      if (typeof navigator === "undefined" || !("gpu" in navigator) || !navigator.gpu) {
        return;
      }
      const nextGpu = await init();
      if (disposed) {
        nextGpu.dispose();
        return;
      }
      gpu = nextGpu;
      canvasSurface = surface(gpu, canvas, { dpr: [1, 2] });
      const pipe = createPipeline(gpu, canvasSurface.size, canvasSurface.dpr, {
        ...DEFAULT_LOOK,
        refraction: 10,
        dispersion: 0.025,
        lens: 20,
        bloom: 0.07,
        exposure: 1.06,
      });
      await pipe.prewarm(canvasSurface);
      if (disposed) return;

      // Enable true transparent DOM cards only once WebGPU glass is compiled & live
      container.classList.add("has-liquid-gpu");

      const dynamics = createDynamics({
        smoothness: 0.72,
        reducedMotion,
      });
      const time = clock(gpu);
      let pointerX = container.clientWidth * 0.28;
      let pointerY = container.clientHeight * 0.2;
      let hoveredEl: Element | null = null;
      let dimCurrent = 0;

      const onPointerMove = (e: PointerEvent) => {
        const rect = container.getBoundingClientRect();
        pointerX = e.clientX - rect.left;
        pointerY = e.clientY - rect.top;
        hoveredEl = (e.target as Element | null)?.closest("[data-liquid-card]") ?? null;
      };
      window.addEventListener("pointermove", onPointerMove, { passive: true });

      const unsubResize = canvasSurface.onResize((ev) => {
        pipe.resize([ev.width, ev.height], ev.dpr);
      });

      let lastTime = time.time;
      const tick = () => {
        if (disposed || !gpu || !canvasSurface) return;
        const origin = container.getBoundingClientRect();
        const cardEls = container.querySelectorAll<HTMLElement>("[data-liquid-card]");
        const samples: CardSample[] = [];
        let hasPanel = false;

        cardEls.forEach((el, idx) => {
          const rect = el.getBoundingClientRect();
          if (rect.width < 8 || rect.height < 8) return;
          const layer = el.dataset.liquidLayer === "panel" ? "panel" : "grid";
          if (layer === "panel") hasPanel = true;
          samples.push({
            id: el.dataset.liquidCard || `card-${idx}`,
            layer,
            cx: rect.left - origin.left + rect.width / 2,
            cy: rect.top - origin.top + rect.height / 2,
            hw: rect.width / 2,
            hh: rect.height / 2,
            rotation: 0,
            offsetX: 0,
            offsetY: 0,
            scale: 1,
            hue: idx % 2 === 0 ? 0.18 : 0.78,
            present: true,
            hovered: hoveredEl === el,
            lifted: layer === "panel",
          });
        });

        const dt = clamp(frameData.delta > 0 ? frameData.delta / 1000 : time.time - lastTime, 0.001, 0.05);
        lastTime = time.time;
        const targetDim = dimWhenPanelOpen && hasPanel ? 0.3 : 0;
        dimCurrent += (targetDim - dimCurrent) * (1 - Math.exp(-8 * dt));

        // Keep glass lenses 1:1 locked to DOM bounds on every frame (zero lag behind drawer/scroll)
        const liquid = dynamics.update(
          samples,
          dt,
          [
            Math.max(1, container.clientWidth),
            Math.max(1, container.clientHeight),
          ],
          true,
        );
        pipe.update({
          liquid,
          light: [pointerX, pointerY, 380],
          dim: dimCurrent,
        });
        const targetSurface = canvasSurface;
        frame(gpu, (currentFrame) => {
          pipe.encode(currentFrame, targetSurface);
        });
      };

      motionFrame.postRender(tick, true);
      stopLoop = () => {
        cancelFrame(tick);
        unsubResize();
        window.removeEventListener("pointermove", onPointerMove);
      };
    };

    void initGlass().catch((err: unknown) => {
      console.warn("[RepoSage liquid-glass] Init skipped/failed:", err);
    });

    return () => {
      disposed = true;
      container.classList.remove("has-liquid-gpu");
      stopLoop?.();
      try {
        gpu?.dispose();
      } catch {
        // ignore
      }
    };
  }, [containerRef, dimWhenPanelOpen]);

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      className="ambient-gpu-canvas liquid-glass-canvas"
    />
  );
}
