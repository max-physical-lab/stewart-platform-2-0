// Shaders of render.js: a depth-only ambient occlusion pass (half resolution)
// and the composite (depth-aware blur, occlusion, tone mapping, sRGB).
export const AO_VERT = /* glsl */`
varying vec2 vUv;
void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }`;

// Alchemy-style: samples around the pixel in view space, each counted by how far
// it rises above the surface (the normal comes from the depth's own gradient).
// radius in mm (the scene's unit). Output: 1 = open, 0 = enclosed.
export const AO_FRAG = /* glsl */`
#include <packing>
uniform sampler2D tDepth;
uniform vec2 full, tanHalf;
uniform float near, far, radius, strength;
varying vec2 vUv;
// depth is read per full-resolution pixel (texelFetch): a half-resolution pixel's
// center lies on a pixel edge of the depth map, where filtered reads flip rows
float viewZ(ivec2 p) {
  p = clamp(p, ivec2(0), ivec2(full) - 1);
  return perspectiveDepthToViewZ(texelFetch(tDepth, p, 0).x, near, far);
}
vec3 viewPos(ivec2 p, float z) { return vec3(((vec2(p) + 0.5) / full * 2.0 - 1.0) * tanHalf * -z, z); }
void main() {
  ivec2 c = ivec2(gl_FragCoord.xy) * 2;
  if (texelFetch(tDepth, min(c, ivec2(full) - 1), 0).x >= 1.0) { gl_FragColor = vec4(1.0); return; }
  float z = viewZ(c);
  vec3 P = viewPos(c, z);
  const int B = 2; // normal baseline, pixels
  ivec2 ex = ivec2(B, 0), ey = ivec2(0, B);
  // the nearer neighbour on each axis: a normal that does not bend over an edge
  float zr = viewZ(c + ex), zl = viewZ(c - ex), zu = viewZ(c + ey), zd = viewZ(c - ey);
  vec3 dx = abs(zr - z) < abs(z - zl) ? viewPos(c + ex, zr) - P : P - viewPos(c - ex, zl);
  vec3 dy = abs(zu - z) < abs(z - zd) ? viewPos(c + ey, zu) - P : P - viewPos(c - ey, zd);
  vec3 N = normalize(cross(dx, dy));
  if (dot(N, P) > 0.0) N = -N;
  // screen radius (pixels) of the world radius; a fixed pattern turned per pixel
  float rpx = clamp(radius / (-z) / tanHalf.y * 0.5 * full.y, 4.0, 0.25 * full.y);
  // 4x4 ordered rotations: the composite's 4x4 blur averages one full cycle of them
  ivec2 m = ivec2(gl_FragCoord.xy) & 3;
  const float BAYER[16] = float[16](0., 8., 2., 10., 12., 4., 14., 6., 3., 11., 1., 9., 15., 7., 13., 5.);
  float turn = (BAYER[m.y * 4 + m.x] + 0.5) / 16.0;
  float occ = 0.0;
  const int TAPS = 10;
  for (int i = 0; i < TAPS; i++) {
    float t = (float(i) + 0.5) / float(TAPS);
    float a = (t * 6.2831853 * 2.7) + turn * 6.2831853;
    ivec2 q = c + ivec2(floor(vec2(cos(a), sin(a)) * (t * t * 0.9 + 0.1) * rpx + 0.5));
    float zs = viewZ(q);
    vec3 V = viewPos(q, zs) - P;
    float len = length(V);
    float ndv = dot(N, V) / max(len, 1e-3);
    occ += max(ndv - 0.12, 0.0) * (1.0 - smoothstep(0.35 * radius, radius, len));
  }
  gl_FragColor = vec4(vec3(1.0 - clamp(strength * 2.2 * occ / float(TAPS), 0.0, 0.85)), 1.0);
}`;

// color is linear half-float from the scene target; tone mapping and the
// sRGB encode are the renderer's own chunks (same look as the direct path;
// ShaderMaterial's prefix already defines their functions).
// The occlusion also thickens the faint alpha of the ground shadow, so a
// contact darkens the floor too (premultiplied: color stays, alpha grows).
export const COMPOSITE_FRAG = /* glsl */`
#include <common>
#include <packing>
uniform sampler2D tColor, tAO, tDepth;
uniform vec2 full;
uniform float near, far, depthTol, debug;
varying vec2 vUv;
void main() {
  vec4 c = texture2D(tColor, vUv);
  float d = texelFetch(tDepth, ivec2(gl_FragCoord.xy), 0).x;
  float ao = 1.0;
  if (d < 1.0) {
    float z = perspectiveDepthToViewZ(d, near, far);
    ivec2 base = ivec2(floor(gl_FragCoord.xy * 0.5 - 0.5));
    ivec2 last = ivec2(full * 0.5) - 1;
    float sum = 0.0, wsum = 0.0;
    for (int j = -1; j <= 2; j++) for (int i = -1; i <= 2; i++) {
      ivec2 t = clamp(base + ivec2(i, j), ivec2(0), last);
      float zs = perspectiveDepthToViewZ(texelFetch(tDepth, min(t * 2, ivec2(full) - 1), 0).x, near, far); // the pixel the occlusion pass read
      float w = exp(-abs(zs - z) / depthTol) + 1e-4;
      sum += w * texelFetch(tAO, t, 0).r;
      wsum += w;
    }
    ao = sum / wsum;
  }
  if (debug > 0.5) { gl_FragColor = vec4(vec3(ao), 1.0); return; }
  // premultiplied in, premultiplied out; the transfer curves act on the straight color
  vec3 straight = c.a > 1e-4 ? c.rgb / c.a : vec3(0.0);
  float a = 1.0 - (1.0 - c.a) * ao;
  gl_FragColor = vec4(straight * ao, 1.0);
  #include <tonemapping_fragment>
  #include <colorspace_fragment>
  gl_FragColor.rgb *= c.a;
  gl_FragColor.a = a;
}`;
