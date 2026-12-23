/// <reference types="vite/client" />

declare module "*.wgsl?raw" {
  const content: string;
  export default content;
}

declare module "*.wgsl" {
  import type { ShaderSource } from "vgpu";
  const shader: ShaderSource;
  export default shader;
}
