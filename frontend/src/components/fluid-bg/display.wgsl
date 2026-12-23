import { index_of } from "./fluid-common.wgsl";

struct DisplayConfig {
  output_size: vec2f,
}
const DYE_SIZE = vec2u(512, 288);
@group(0) @binding(0) var<uniform> config: DisplayConfig;
@group(0) @binding(1) var<storage, read> dye: array<vec4f>;

fn sample_dye(p: vec2f) -> vec3f {
  let grid = clamp(p * vec2f(DYE_SIZE) - 0.5, vec2f(0), vec2f(DYE_SIZE) - 1.0);
  let cell = vec2i(floor(grid));
  let f = fract(grid);
  let bottom = mix(dye[index_of(cell, DYE_SIZE)].rgb, dye[index_of(cell + vec2i(1, 0), DYE_SIZE)].rgb, f.x);
  let top = mix(dye[index_of(cell + vec2i(0, 1), DYE_SIZE)].rgb, dye[index_of(cell + vec2i(1, 1), DYE_SIZE)].rgb, f.x);
  return mix(bottom, top, f.y);
}

@fragment
fn fragment_main(@builtin(position) position: vec4f) -> @location(0) vec4f {
  var uv = position.xy / config.output_size;
  uv.y = 1.0 - uv.y; // WebGPU fragment coordinates start at the top; the solver's +Y points up.
  let density = sample_dye(uv);
  // Subtle obsidian-cyan silk tint so frosted UI panes above retain crisp >=4.5:1 contrast.
  let raw = 1.0 - exp(-density * 0.85);
  let lum = dot(raw, vec3f(0.2126, 0.7152, 0.0722));
  let silk = mix(vec3f(lum * 0.45, lum * 0.72, lum * 0.92), raw * vec3f(0.32, 0.68, 0.84), 0.45);
  let vignette = 0.72 + 0.28 * pow(max(0.0, 1.0 - dot(uv - 0.5, uv - 0.5) * 1.65), 1.5);
  let base = vec3f(0.035, 0.043, 0.059);
  return vec4f((base + silk * 0.36) * vignette, 1.0);
}
