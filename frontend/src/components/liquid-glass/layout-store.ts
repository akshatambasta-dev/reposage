// Lightweight local types replacing the standalone demo's layout-store module.
export type Layer = "grid" | "panel";

export function cornerRadius(width: number, height: number): number {
  const minDim = Math.min(width, height);
  // Pill radius for compact HUD bars; crisp 14px card radius for drawers/panels
  if (minDim <= 54) return minDim / 2;
  return 14;
}
