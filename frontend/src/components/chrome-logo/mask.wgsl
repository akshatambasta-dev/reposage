// RepoSage 3D Liquid-Web Emblem mask, rasterized once into the 1024x1024 mask.
// Draws a sculptural hexagonal chrome web: outer hexagonal ring, inner faceted
// diamond core, and 6 smooth-min blended radial filaments ending in orbital nodes.
// Coverage is written into the red channel for the jump-flood & raymarch passes.

const MASK_SIZE = 1024.0;
const TAU = 6.28318530718;

fn smin(a: f32, b: f32, k: f32) -> f32 {
  let h = max(k - abs(a - b), 0.0) / k;
  return min(a, b) - h * h * k * 0.25;
}

fn sdSegment(p: vec2f, a: vec2f, b: vec2f) -> f32 {
  let pa = p - a;
  let ba = b - a;
  let h = clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0);
  return length(pa - ba * h);
}

fn sdHexagon(pIn: vec2f, r: f32) -> f32 {
  let k = vec3f(-0.866025404, 0.5, 0.577350269);
  var p = abs(pIn);
  p -= 2.0 * min(dot(k.xy, p), 0.0) * k.xy;
  p -= vec2f(clamp(p.x, -k.z * r, k.z * r), r);
  return length(p) * sign(p.y);
}

fn sdDiamond(pIn: vec2f, b: vec2f) -> f32 {
  let q = abs(pIn);
  let h = clamp((-2.0 * dot(q, b) + dot(b, vec2f(b.x, -b.y))) / dot(b, b), -1.0, 1.0);
  let d = length(q - 0.5 * b * vec2f(1.0 - h, 1.0 + h));
  return d * sign(q.x * b.y + q.y * b.x - b.x * b.y);
}

fn sdWebEmblem(p: vec2f) -> f32 {
  // Rotate hexagon 90deg so points sit vertically for architectural symmetry
  let pr = vec2f(p.y, p.x);

  // Outer faceted hexagonal ring
  let outerRing = abs(sdHexagon(pr, 0.235)) - 0.029;

  // Inner suspended diamond/node core
  let core = sdDiamond(p, vec2f(0.115, 0.115)) - 0.012;

  // Six radial liquid filaments + outer orbital nodes + inner web cross-chords
  var d = smin(outerRing, core, 0.036);

  var prevOuter = vec2f(0.0);
  for (var i = 0; i < 6; i++) {
    let angle = f32(i) * (TAU / 6.0) - TAU * 0.25;
    let dir = vec2f(cos(angle), sin(angle));
    let innerPt = dir * 0.085;
    let midPt = dir * 0.235;
    let outerPt = dir * 0.382;

    let spoke = sdSegment(p, innerPt, outerPt) - 0.019;
    let orb = length(p - outerPt) - 0.056;
    let vertexNode = length(p - midPt) - 0.034;

    d = smin(d, spoke, 0.034);
    d = smin(d, orb, 0.044);
    d = smin(d, vertexNode, 0.026);

    if (i > 0) {
      let chord = sdSegment(p, prevOuter, outerPt) - 0.010;
      d = smin(d, chord, 0.022);
    }
    prevOuter = outerPt;
  }

  // Close last outer web strand
  let firstPt = vec2f(cos(-TAU * 0.25), sin(-TAU * 0.25)) * 0.382;
  let lastPt = vec2f(cos(5.0 * (TAU / 6.0) - TAU * 0.25), sin(5.0 * (TAU / 6.0) - TAU * 0.25)) * 0.382;
  d = smin(d, sdSegment(p, lastPt, firstPt) - 0.010, 0.022);

  return d;
}

@fragment fn fs_main(@location(0) uv: vec2f) -> @location(0) vec4f {
  let p = uv - 0.5;
  let dPx = sdWebEmblem(p) * MASK_SIZE;
  let coverage = clamp(0.5 - dPx, 0.0, 1.0);
  return vec4f(coverage, coverage, coverage, 1.0);
}
