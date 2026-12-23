import { clock, frameLoop, init, surface, type Gpu } from "vgpu";

import {
  DEFAULT_CONTROLS,
  createChromeLogo,
  createMotion,
  createProceduralStudioHdri,
  renderChromeLogo,
  revealProgress,
  stepMotion,
  uploadHdriPixels,
  type ChromeControls,
} from "./pipeline";

export interface RendererOptions {
  readonly canvas: HTMLCanvasElement;
  readonly container?: HTMLElement;
  readonly controls?: Partial<ChromeControls>;
  readonly onRevealComplete?: () => void;
}

const LOGO_SPAN = 1 / 1.55;

export function createRenderer({
  canvas,
  container = canvas.parentElement ?? undefined,
  controls: controlOverrides,
  onRevealComplete,
}: RendererOptions) {
  let disposed = false;
  let failed = false;
  let gpu: Gpu | undefined;
  let loop: { stop(): void } | undefined;
  const cleanups: (() => void)[] = [];

  const controls: ChromeControls = { ...DEFAULT_CONTROLS, ...(controlOverrides ?? {}) };
  const motion = createMotion();
  const pointer: [number, number] = [0, 0];
  let elapsed = 0;
  let revealFired = false;

  const dispose = () => {
    if (disposed) return;
    disposed = true;
    for (const cleanup of [...cleanups, () => loop?.stop(), () => gpu?.dispose()]) {
      try {
        cleanup();
      } catch {
        // Ignore teardown noise on unmount
      }
    }
  };

  const fail = (error: unknown): never => {
    failed = true;
    dispose();
    throw error;
  };

  const listen = <K extends keyof HTMLElementEventMap>(
    element: HTMLElement,
    type: K,
    listener: (event: HTMLElementEventMap[K]) => void,
  ) => {
    element.addEventListener(type, listener);
    cleanups.push(() => element.removeEventListener(type, listener));
  };

  const initialize = async () => {
    if (disposed) return;
    if (typeof navigator === "undefined" || !("gpu" in navigator) || !navigator.gpu) {
      throw new Error("WebGPU is unavailable in this browser.");
    }

    const nextGpu = await init();
    gpu = nextGpu;
    if (disposed) {
      nextGpu.dispose();
      return;
    }

    const hdriPixels = createProceduralStudioHdri();
    const hdri = uploadHdriPixels(nextGpu, hdriPixels);
    const output = surface(nextGpu, canvas, {
      dpr: [1, 2],
      alphaMode: "premultiplied",
      clearColor: [0, 0, 0, 0],
    });
    const logo = createChromeLogo(nextGpu, hdri);
    await logo.march.compile({ colors: [output.format] });
    await nextGpu.settled();
    if (disposed) {
      hdri.destroy();
      return;
    }
    hdri.destroy();

    const host = container ?? canvas;
    listen(host, "pointermove", (event) => {
      if (event.pointerType === "touch") return;
      const rect = host.getBoundingClientRect();
      const span = Math.max(1, Math.min(rect.width, rect.height) * LOGO_SPAN * 0.85);
      pointer[0] = Math.tanh((event.clientX - rect.left - rect.width / 2) / span);
      pointer[1] = Math.tanh((event.clientY - rect.top - rect.height / 2) / span);
    });
    listen(host, "pointerleave", () => {
      pointer[0] = 0;
      pointer[1] = 0;
    });

    const query =
      typeof window.matchMedia === "function"
        ? window.matchMedia("(prefers-reduced-motion: reduce)")
        : undefined;
    let reducedMotion = query?.matches ?? false;
    if (query) {
      const onChange = (event: MediaQueryListEvent) => {
        reducedMotion = event.matches;
      };
      query.addEventListener("change", onChange);
      cleanups.push(() => query.removeEventListener("change", onChange));
    }

    const time = clock(nextGpu);
    let previous = time.time;
    loop = frameLoop(nextGpu, (currentFrame) => {
      if (disposed) return;
      try {
        const dt = Math.min(Math.max(time.time - previous, 0), 0.05);
        previous = time.time;
        if (!reducedMotion) elapsed += dt;
        const progress = reducedMotion ? 1 : revealProgress(elapsed);
        if (!revealFired && progress >= 1) {
          revealFired = true;
          onRevealComplete?.();
        }
        stepMotion(motion, pointer, controls, dt, elapsed, !reducedMotion);
        renderChromeLogo(currentFrame, logo, output, {
          controls,
          motion,
          time: elapsed,
          reveal: progress,
        });
      } catch (error) {
        fail(error);
      }
    });
  };

  const ready = initialize().catch((error: unknown) => {
    if (disposed && !failed) return;
    fail(error);
  });

  const replay = () => {
    elapsed = 0;
    revealFired = false;
  };

  return { ready, dispose, replay };
}
