// The hands' drawing helpers (ghud*.js): one translucent material per mark, the vector a mark takes, and the plate's normal
// frame (a mark lies on the plate's top, its normal turned to the plate's). Pure of state: every function takes what it draws with.
export const mat = (THREE, opacity) => new THREE.MeshBasicMaterial({ transparent: true, opacity, depthTest: false, side: THREE.DoubleSide });
export const vecOf = (THREE, p) => (p.isVector3 ? p.clone() : new THREE.Vector3(...p));
// the marks are drawn over the model: a mark is set on the render order that puts it after the scene
export const hide = (o) => {
  o.visible = false;
  o.renderOrder = 5;
  return o;
};
