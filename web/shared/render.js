// How the scene reaches the canvas. Tone mapping is ACES filmic with sRGB
// output (AgX washed the CAD's blue and yellow out, and parts are identified by
// color); occlusion is screen-space, where the device can afford it.
//   direct  — renderer.render to the canvas (canvas MSAA, tone mapping in the
//             material shaders). Phones, weak machines, the camera-window view.
//   ao      — scene into an MSAA half-float target with a depth texture, a
//             half-resolution depth-only occlusion pass (Alchemy-style: no
//             normal pre-pass, so the model is drawn once), then one composite
//             pass: depth-aware 4x4 blur, occlusion, tone mapping, sRGB, to the canvas.
// Cost is paid per draw (the page renders on demand). quality(): 'high' | 'low'
// from ?quality=low|high, else the device (phone or few cores = low); ?ao=0|1
// overrides AO. uniforms: the occlusion's knobs (radius mm, strength; composite.debug = 1
// shows the occlusion alone). No input handling.
import * as THREE from 'three';
import { FullScreenQuad } from 'three/addons/postprocessing/Pass.js';
import { AO_VERT, AO_FRAG, COMPOSITE_FRAG } from './render-glsl.js';

export const EXPOSURE = 0.72;
const NEAR_PER_DIST = 0.1, NEAR_MAX = 300; // mm

export function quality() {
  const q = new URLSearchParams(location.search).get('quality');
  if (q === 'low' || q === 'high') return q;
  const phone = matchMedia('(pointer: coarse)').matches || Math.min(screen.width, screen.height) < 600;
  return phone || (navigator.hardwareConcurrency || 8) <= 4 ? 'low' : 'high';
}

export function createRender(renderer, scene, camera, target) {
  const tier = quality();
  const flag = new URLSearchParams(location.search).get('ao');
  let ao = flag === null ? tier === 'high' : flag !== '0';
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = EXPOSURE;

  let rt = null, aoRt = null;
  const size = new THREE.Vector2();
  const aoMat = new THREE.ShaderMaterial({
    vertexShader: AO_VERT, fragmentShader: AO_FRAG, depthTest: false, depthWrite: false, toneMapped: false,
    uniforms: { tDepth: { value: null }, full: { value: new THREE.Vector2() }, near: { value: 1 }, far: { value: 1e4 },
      tanHalf: { value: new THREE.Vector2() }, radius: { value: 40 }, strength: { value: 1.6 } },
  });
  const comp = new THREE.ShaderMaterial({
    vertexShader: AO_VERT, fragmentShader: COMPOSITE_FRAG, depthTest: false, depthWrite: false,
    uniforms: { tColor: { value: null }, tAO: { value: null }, tDepth: { value: null }, near: { value: 1 },
      far: { value: 1e4 }, debug: { value: 0 }, full: { value: new THREE.Vector2() }, depthTol: { value: 6 } },
  });
  const quad = new FullScreenQuad(aoMat);

  function targets(w, h) {
    if (rt && rt.width === w && rt.height === h) return;
    rt?.dispose(); rt?.depthTexture?.dispose(); aoRt?.dispose();
    const depth = new THREE.DepthTexture(w, h);
    rt = new THREE.WebGLRenderTarget(w, h, { type: THREE.HalfFloatType, samples: 4, depthTexture: depth,
      minFilter: THREE.NearestFilter, magFilter: THREE.NearestFilter });
    aoRt = new THREE.WebGLRenderTarget(Math.ceil(w / 2), Math.ceil(h / 2), { depthBuffer: false,
      minFilter: THREE.NearestFilter, magFilter: THREE.NearestFilter });
  }

  // lens: looking through the rig camera (letterboxed viewport, its own near plane): direct
  function draw(lens) {
    if (!ao || lens) { renderer.render(scene, camera); return; }
    renderer.getDrawingBufferSize(size);
    targets(size.x, size.y);
    // a 24-bit depth buffer at near 1 is 0.06 mm per step at 900 mm, which turns a shallow
    // floor into stripes once the occlusion pass takes normals from it: the near plane
    // follows the view distance for this draw (x/y of the projection do not depend on it)
    const near0 = camera.near;
    camera.near = Math.max(near0, Math.min(NEAR_MAX, NEAR_PER_DIST * camera.position.distanceTo(target)));
    camera.updateProjectionMatrix();
    renderer.setRenderTarget(rt);
    renderer.render(scene, camera);
    const { near, far } = camera, tan = camera.projectionMatrixInverse; // inverse: its [0], [5] are tan(fov/2) × aspect, × 1
    const tanHalf = new THREE.Vector2(tan.elements[0], tan.elements[5]);
    camera.near = near0;
    camera.updateProjectionMatrix();
    for (const u of [aoMat.uniforms, comp.uniforms]) { u.near.value = near; u.far.value = far; }
    aoMat.uniforms.tDepth.value = rt.depthTexture;
    aoMat.uniforms.full.value.set(size.x, size.y);
    comp.uniforms.full.value.set(size.x, size.y);
    aoMat.uniforms.tanHalf.value.copy(tanHalf);
    quad.material = aoMat;
    renderer.setRenderTarget(aoRt);
    quad.render(renderer);
    comp.uniforms.tColor.value = rt.texture;
    comp.uniforms.tDepth.value = rt.depthTexture;
    comp.uniforms.tAO.value = aoRt.texture;
    quad.material = comp;
    renderer.setRenderTarget(null);
    quad.render(renderer);
  }

  return {
    tier, draw, get ao() { return ao; }, uniforms: { ao: aoMat.uniforms, composite: comp.uniforms },
    setAO(on) { ao = !!on; },
    setRadius(mm) { aoMat.uniforms.radius.value = mm; },
    setStrength(k) { aoMat.uniforms.strength.value = k; },
    dispose() { rt?.dispose(); aoRt?.dispose(); aoMat.dispose(); comp.dispose(); quad.dispose(); },
  };
}
