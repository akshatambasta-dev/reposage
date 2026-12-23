export interface StirInput {
  active: boolean;
  from: [number, number];
  to: [number, number];
  velocity: [number, number];
  consumeStep(): void;
  dispose(): void;
}

/**
 * Passive window pointer stir listener so the ambient fluid canvas behind
 * Normal mode reacts smoothly to cursor movement without blocking UI clicks.
 */
export function installStirInput(canvas: HTMLCanvasElement): StirInput {
  let active = false;
  let from: [number, number] = [0.5, 0.5];
  let to: [number, number] = [0.5, 0.5];
  let velocity: [number, number] = [0, 0];
  let lastTime = 0;
  let decay = 0;
  let hasPoint = false;

  const point = (event: PointerEvent): [number, number] => {
    const r = canvas.getBoundingClientRect();
    return [
      Math.max(0, Math.min(1, (event.clientX - r.left) / Math.max(1, r.width))),
      Math.max(0, Math.min(1, 1 - (event.clientY - r.top) / Math.max(1, r.height))),
    ];
  };

  const move = (event: PointerEvent) => {
    if (event.pointerType === "touch") return;
    const next = point(event);
    if (!hasPoint) {
      from = next;
      to = next;
      lastTime = event.timeStamp;
      hasPoint = true;
      return;
    }
    const dt = Math.max(8, Math.min(64, event.timeStamp - lastTime)) / 1000;
    const dx = next[0] - to[0];
    const dy = next[1] - to[1];
    if (Math.hypot(dx, dy) < 0.002) return;
    from = to;
    to = next;
    velocity = [
      Math.max(-2.2, Math.min(2.2, (dx / dt) * 0.42)),
      Math.max(-2.2, Math.min(2.2, (dy / dt) * 0.42)),
    ];
    lastTime = event.timeStamp;
    active = true;
    decay = 3;
  };

  const leave = () => {
    hasPoint = false;
    decay = 0;
    active = false;
  };

  window.addEventListener("pointermove", move, { passive: true });
  window.addEventListener("pointerleave", leave, { passive: true });

  return {
    get active() {
      return active && decay > 0;
    },
    get from() {
      return from;
    },
    get to() {
      return to;
    },
    get velocity() {
      return velocity;
    },
    consumeStep() {
      if (decay > 0) {
        decay--;
        velocity = [velocity[0] * 0.65, velocity[1] * 0.65];
        if (decay === 0) active = false;
      }
    },
    dispose() {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerleave", leave);
    },
  };
}
