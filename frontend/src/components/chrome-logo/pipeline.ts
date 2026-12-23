import type { Effect, Frame, Gpu, Target } from "vgpu";
import { effect, sampler, target } from "vgpu";
import { prepareShader } from "@vgpu/wgsl/prepare";

import blurWgslRaw from "./blur.wgsl?raw";
import decodeRgbeWgslRaw from "./decode-rgbe.wgsl?raw";
import downsampleWgslRaw from "./downsample.wgsl?raw";
import fieldWgslRaw from "./field.wgsl?raw";
import jumpFloodWgslRaw from "./jump-flood.wgsl?raw";
import marchWgslRaw from "./march.wgsl?raw";
import maskWgslRaw from "./mask.wgsl?raw";
import rimWgslRaw from "./rim.wgsl?raw";
import seedWgslRaw from "./seed.wgsl?raw";

const blurWgsl = prepareShader(blurWgslRaw, "blur.wgsl");
const decodeRgbeWgsl = prepareShader(decodeRgbeWgslRaw, "decode-rgbe.wgsl");
const downsampleWgsl = prepareShader(downsampleWgslRaw, "downsample.wgsl");
const fieldWgsl = prepareShader(fieldWgslRaw, "field.wgsl");
const jumpFloodWgsl = prepareShader(jumpFloodWgslRaw, "jump-flood.wgsl");
const marchWgsl = prepareShader(marchWgslRaw, "march.wgsl");
const maskWgsl = prepareShader(maskWgslRaw, "mask.wgsl");
const rimWgsl = prepareShader(rimWgslRaw, "rim.wgsl");
const seedWgsl = prepareShader(seedWgslRaw, "seed.wgsl");

const FIELD_SIZE = 1024;
const ENV_SIZE: readonly [number, number] = [512, 256];
const ENV_LEVELS = 7;

/** Liquid mercury reveal duration after mount. */
export const REVEAL_SECONDS = 1.35;
const TILT_EASE = 4;
const TILT_LEAN = 0.72;
const TILT_SWAY = 0.18;
const FRAME = 1.55;

const LOOK = {
  depth: 0.095,
  thickness: 0.044,
  bevel: 0.42,
  envTilt: -0.2,
  blur: { fine: 4, body: 16 },
} as const;

/** RepoSage tuned obsidian backdrop (#090b0f in normalized linear-ish RGB). */
const OBSIDIAN_BACKDROP: readonly [number, number, number] = [0.035, 0.043, 0.059];

export interface ChromeControls {
  tilt: number;
  exposure: number;
  contrast: number;
  blur: number;
  dispersion: number;
  dark: boolean;
}

export const DEFAULT_CONTROLS: ChromeControls = {
  tilt: 0.14,
  exposure: 1.24,
  contrast: 1.06,
  blur: 0.28,
  dispersion: 0.048,
  dark: true,
};

export interface Motion {
  yaw: number;
  lean: number;
  pointerX: number;
  pointerY: number;
}

export function createMotion(): Motion {
  return { yaw: 0, lean: 0, pointerX: 0, pointerY: 0 };
}

export function stepMotion(
  motion: Motion,
  targetPose: readonly [number, number],
  controls: ChromeControls,
  dt: number,
  time: number,
  sway: boolean,
): void {
  const ease = 1 - Math.exp(-(TILT_EASE + 2) * dt);
  const swayX = sway ? Math.sin(time * 0.42) * TILT_SWAY : 0;
  const swayY = sway ? Math.sin(time * 0.31 + 1.2) * TILT_SWAY : 0;
  motion.yaw += ((targetPose[0] + swayX) * controls.tilt * 0.65 - motion.yaw) * ease;
  motion.lean += ((targetPose[1] + swayY) * controls.tilt * TILT_LEAN - motion.lean) * ease;
  const reflectionTravel = 0.32;
  motion.pointerX += (targetPose[0] * reflectionTravel - motion.pointerX) * ease;
  motion.pointerY += (targetPose[1] * reflectionTravel - motion.pointerY) * ease;
}

export function revealProgress(elapsed: number): number {
  const t = Math.min(1, Math.max(0, elapsed / REVEAL_SECONDS));
  return t * t * (3 - 2 * t);
}

export interface HdriPixels {
  readonly width: number;
  readonly height: number;
  readonly data: Uint8Array;
}

function encodeRgbe(r: number, g: number, b: number, out: Uint8Array, offset: number): void {
  const maxVal = Math.max(r, g, b);
  if (maxVal < 1e-32) {
    out[offset] = 0;
    out[offset + 1] = 0;
    out[offset + 2] = 0;
    out[offset + 3] = 0;
    return;
  }
  const exp = Math.floor(Math.log2(maxVal)) + 1;
  const scale = (256.0 * Math.pow(2, -exp)) / maxVal * maxVal;
  // Exact frexp-equivalent: mantissa = maxVal * 2^(-exp) in [0.5, 1.0)
  const v = Math.pow(2, -exp) * 255.9999;
  out[offset] = Math.min(255, Math.max(0, Math.floor(r * v)));
  out[offset + 1] = Math.min(255, Math.max(0, Math.floor(g * v)));
  out[offset + 2] = Math.min(255, Math.max(0, Math.floor(b * v)));
  out[offset + 3] = Math.min(255, Math.max(0, exp + 128));
  void scale;
}

/**
 * Generates a high-contrast studio reflection HDRI packed as Radiance RGBE
 * bytes entirely in memory (zero external fetches or CORS risk).
 * Combines cool overhead softboxes, twin ice-cyan rim strips, and deep
 * obsidian bounce bands for crisp liquid-chrome highlights.
 */
export function createProceduralStudioHdri(
  width = ENV_SIZE[0],
  height = ENV_SIZE[1],
): HdriPixels {
  const data = new Uint8Array(width * height * 4);
  for (let y = 0; y < height; y++) {
    const v = (y + 0.5) / height; // 0 = zenith, 1 = nadir
    const theta = v * Math.PI;
    const sinT = Math.sin(theta);
    const cosT = Math.cos(theta);

    for (let x = 0; x < width; x++) {
      const u = (x + 0.5) / width;
      const phi = u * Math.PI * 2;
      const dx = sinT * Math.cos(phi);
      const dy = cosT;
      const dz = sinT * Math.sin(phi);

      // Base studio obsidian gradient
      let r = 0.045 + 0.09 * Math.max(0, dy);
      let g = 0.058 + 0.11 * Math.max(0, dy);
      let b = 0.082 + 0.14 * Math.max(0, dy);

      // Subtle cool horizon band
      const horizon = Math.exp(-Math.pow((dy - 0.04) / 0.11, 2));
      r += horizon * 0.72;
      g += horizon * 0.84;
      b += horizon * 0.98;

      // Primary overhead key softbox
      const keyDot = Math.max(0, dx * 0.18 + dy * 0.86 + dz * 0.46);
      const keyBox = Math.pow(keyDot, 16) * 5.8 + Math.pow(keyDot, 4) * 0.65;
      r += keyBox * 0.98;
      g += keyBox * 1.0;
      b += keyBox * 1.04;

      // Crisp left silver-cyan strip light
      const leftStrip =
        Math.exp(-Math.pow((dx + 0.82) / 0.14, 2)) *
        Math.exp(-Math.pow((dy - 0.15) / 0.52, 2)) *
        4.6;
      r += leftStrip * 0.62;
      g += leftStrip * 0.88;
      b += leftStrip * 1.12;

      // Crisp right warm-silver rim strip
      const rightStrip =
        Math.exp(-Math.pow((dx - 0.78) / 0.12, 2)) *
        Math.exp(-Math.pow((dy - 0.08) / 0.48, 2)) *
        3.9;
      r += rightStrip * 1.06;
      g += rightStrip * 1.02;
      b += rightStrip * 0.96;

      // Sharp rear zenith accent bar for metallic edge snap
      const backBar =
        Math.exp(-Math.pow((dz + 0.74) / 0.1, 2)) *
        Math.exp(-Math.pow((dy - 0.44) / 0.22, 2)) *
        3.4;
      r += backBar * 0.76;
      g += backBar * 0.96;
      b += backBar * 1.1;

      // Low ground emerald-slate reflection hint
      const lowHint = Math.exp(-Math.pow((dy + 0.52) / 0.22, 2)) * 0.34;
      r += lowHint * 0.32;
      g += lowHint * 0.82;
      b += lowHint * 0.68;

      encodeRgbe(r, g, b, data, (y * width + x) * 4);
    }
  }
  return { width, height, data };
}

const UPLOAD_USAGE = 0x02 | 0x04 | 0x10;

export function createHdriTexture(gpu: Gpu, width: number, height: number): GPUTexture {
  return gpu.gpu.createTexture({
    label: "reposage-chrome-hdri",
    size: [width, height],
    format: "rgba8unorm",
    usage: UPLOAD_USAGE,
  });
}

export function uploadHdriPixels(gpu: Gpu, pixels: HdriPixels): GPUTexture {
  const texture = createHdriTexture(gpu, pixels.width, pixels.height);
  gpu.gpu.queue.writeTexture(
    { texture },
    new Uint8Array(pixels.data),
    { bytesPerRow: pixels.width * 4, rowsPerImage: pixels.height },
    [pixels.width, pixels.height],
  );
  return texture;
}

export interface ChromeLogoPipeline {
  readonly march: Effect;
}

export function createChromeLogo(gpu: Gpu, hdri: GPUTexture): ChromeLogoPipeline {
  const linear = sampler(gpu, {
    minFilter: "linear",
    magFilter: "linear",
    addressModeU: "clamp-to-edge",
    addressModeV: "clamp-to-edge",
  });
  const wrap = sampler(gpu, {
    minFilter: "linear",
    magFilter: "linear",
    addressModeU: "repeat",
    addressModeV: "clamp-to-edge",
  });

  const field = buildField(gpu);
  const environment = buildEnvironment(gpu, wrap, hdri);
  const envBindings: Record<string, Target> = {};
  environment.forEach((level, i) => {
    envBindings[`env${i}`] = level;
  });

  const march = effect(gpu, marchWgsl, { label: "reposage-chrome-march" });
  march.set({
    field: field.field,
    rimDir: field.rimDir,
    samp: linear,
    envSamp: wrap,
    ...envBindings,
  });
  return { march };
}

export interface ChromeFrame {
  readonly controls: ChromeControls;
  readonly motion: Motion;
  readonly time: number;
  readonly reveal: number;
}

export function renderChromeLogo(
  currentFrame: Frame,
  logo: ChromeLogoPipeline,
  output: Target,
  { controls, motion, time, reveal }: ChromeFrame,
): void {
  const [width, height] = output.size;
  logo.march.set({
    params: {
      liquid: 1,
      time,
      reveal,
      flatInk: controls.dark ? 0.92 : 0.08,
      frame: FRAME,
      aspect: width / Math.max(1, height),
      pixel: FRAME / Math.max(1, Math.min(width, height)),
      scale: 1,
      yaw: motion.yaw,
      lean: motion.lean,
      depth: 0.005 + LOOK.depth * reveal,
      thickness: 0.002 + LOOK.thickness * reveal,
      envAngle: Math.sin(time * 0.22) * 0.22,
      envTilt: LOOK.envTilt,
      pointer: [motion.pointerX * 0.92, motion.pointerY * 0.65],
      exposure: controls.exposure,
      dispersion: controls.dispersion,
      blur: controls.blur,
      contrast: controls.contrast,
      backdrop: controls.dark ? OBSIDIAN_BACKDROP : [0.95, 0.96, 0.98],
    },
  });
  currentFrame.pass(output, (pass) => pass.draw(logo.march));
}

function buildField(gpu: Gpu) {
  const make = (format: GPUTextureFormat) =>
    target(gpu, { size: [FIELD_SIZE, FIELD_SIZE], format });

  const mask = make("rgba8unorm");
  effect(gpu, maskWgsl).draw(mask);

  const blur = (src: Target, sigma: number) => {
    const horizontal = make("r32float");
    const vertical = make("r32float");
    effect(gpu, blurWgsl, { set: { params: { dir: [1, 0], sigma }, src } }).draw(horizontal);
    effect(gpu, blurWgsl, { set: { params: { dir: [0, 1], sigma }, src: horizontal } }).draw(vertical);
    return vertical;
  };

  const edge = blur(mask, 1.8);
  const fine = blur(edge, LOOK.blur.fine);
  const body = blur(edge, LOOK.blur.body);

  const seeds = [make("rg32float"), make("rg32float")];
  effect(gpu, seedWgsl, { set: { edge } }).draw(seeds[0]);
  const steps: number[] = [];
  for (let step = FIELD_SIZE / 2; step >= 1; step /= 2) steps.push(step);
  steps.push(1);
  steps.forEach((step, i) => {
    effect(gpu, jumpFloodWgsl, {
      set: { params: { step }, src: seeds[i % 2] },
    }).draw(seeds[(i + 1) % 2]);
  });

  const field = target(gpu, {
    size: [FIELD_SIZE, FIELD_SIZE],
    format: "rgba16float",
    label: "reposage-chrome-field",
  });
  effect(gpu, fieldWgsl, {
    set: {
      params: { bevel: LOOK.bevel },
      seeds: seeds[steps.length % 2],
      edge,
      fine,
      body,
      soft: blur(mask, 3.5),
    },
  }).draw(field);

  const rimDir = target(gpu, {
    size: [FIELD_SIZE, FIELD_SIZE],
    format: "rg16float",
    label: "reposage-chrome-rim",
  });
  effect(gpu, rimWgsl, { set: { src: fine } }).draw(rimDir);
  return { field, rimDir };
}

function buildEnvironment(gpu: Gpu, wrap: GPUSampler, hdri: GPUTexture): Target[] {
  const chain: Target[] = [];
  for (let i = 0; i < ENV_LEVELS; i++) {
    const level = target(gpu, {
      size: [ENV_SIZE[0] >> i, ENV_SIZE[1] >> i],
      format: "rgba16float",
      label: `reposage-chrome-env-${i}`,
    });
    if (i === 0) {
      effect(gpu, decodeRgbeWgsl, { set: { src: hdri } }).draw(level);
    } else {
      effect(gpu, downsampleWgsl, { set: { src: chain[i - 1], samp: wrap } }).draw(level);
    }
    chain.push(level);
  }
  return chain;
}
