import * as THREE from 'three';

// Flies the camera to a part and fades everything else so deep parts stay visible.

const DURATION = 650;        // ms
const MIN_DISTANCE = 0.2;    // keeps some surrounding anatomy in view
const FADED = 0.09;          // opacity multiplier for the other parts

// Points to frame. Paired parts stored under one id (both hands, both knees)
// would centre on the empty space between them, so frame the subject's left only.
function framingBox(meshes) {
  const all = new THREE.Box3(), left = new THREE.Box3();
  let nearMidline = false, negative = false, positive = false;
  const p = new THREE.Vector3();
  for (const mesh of meshes) {
    const pos = mesh.geometry.getAttribute('position');
    for (let i = 0; i < pos.count; i++) {
      p.fromBufferAttribute(pos, i);
      all.expandByPoint(p);
      if (Math.abs(p.x) < 0.06) nearMidline = true;
      else if (p.x > 0) { positive = true; left.expandByPoint(p); }
      else negative = true;
    }
  }
  return !nearMidline && positive && negative ? left : all;
}

export function createFocus(camera, controls, getAllMeshes) {
  let tween = null;
  const original = new Map(); // material -> { opacity, depthWrite }

  controls.addEventListener('start', () => { tween = null; }); // the user takes over

  function restore() {
    original.forEach((o, mat) => { mat.opacity = o.opacity; mat.depthWrite = o.depthWrite; });
    original.clear();
  }

  function isolate(meshes, faded) {
    restore();
    const keep = new Set(meshes);
    for (const mesh of getAllMeshes()) {
      if (keep.has(mesh)) continue;
      const mat = mesh.material;
      original.set(mat, { opacity: mat.opacity, depthWrite: mat.depthWrite });
      mat.opacity *= faded;
      mat.depthWrite = false;
    }
  }

  // view: 'front' | 'back' | 'below' (soles); chosen from the position if absent
  function frame(meshes, view) {
    if (!meshes.length) return;
    // from underneath the whole body stacks up behind the foot, so fade it further
    isolate(meshes, view === 'below' ? FADED / 3 : FADED);
    const box = framingBox(meshes);
    const target = box.getCenter(new THREE.Vector3());
    const radius = box.getSize(new THREE.Vector3()).length() / 2;
    const half = THREE.MathUtils.degToRad(camera.fov / 2);
    const fit = radius / Math.sin(Math.atan(Math.tan(half) * Math.min(camera.aspect, 1)));
    const distance = THREE.MathUtils.clamp(fit * 1.05, MIN_DISTANCE, controls.maxDistance);

    // look from behind at parts on the back, slightly from the side they are on
    const fromBack = view ? view === 'back' : target.z < -0.045;
    let azimuth = fromBack ? Math.PI : 0;
    if (!view && Math.abs(target.x) > 0.06) azimuth += Math.sign(target.x) * (fromBack ? -0.45 : 0.45);
    const polar = view === 'below' ? 2.75 : Math.PI / 2;

    const from = new THREE.Spherical().setFromVector3(camera.position.clone().sub(controls.target));
    const to = new THREE.Spherical(distance, polar, azimuth);
    // turn the short way round
    to.theta = from.theta + Math.atan2(Math.sin(to.theta - from.theta), Math.cos(to.theta - from.theta));
    tween = { start: performance.now(), from, to, fromTarget: controls.target.clone(), target };
  }

  function update(now) {
    if (!tween) return;
    const t = Math.min((now - tween.start) / DURATION, 1);
    const e = t * t * (3 - 2 * t);
    const { from, to } = tween;
    controls.target.lerpVectors(tween.fromTarget, tween.target, e);
    camera.position.setFromSpherical(new THREE.Spherical(
      THREE.MathUtils.lerp(from.radius, to.radius, e),
      THREE.MathUtils.lerp(from.phi, to.phi, e),
      THREE.MathUtils.lerp(from.theta, to.theta, e),
    )).add(controls.target);
    if (t === 1) tween = null;
  }

  return { frame, update, restore, cancel: () => { tween = null; } };
}
