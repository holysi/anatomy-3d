import * as THREE from 'three';

// Looks only: per-region bone tones, per-muscle shade variation and procedural
// fibre striations. Adds nothing to the download and leaves geometry untouched.

const BONE_TONE = {
  head_neck: 0xf1e6d2,
  trunk: 0xe6d3ae,
  upper_limb: 0xdcc596,
  lower_limb: 0xd2b581,
};

// Stable pseudo-random number in [0, 1) from a string.
function hash(text) {
  let h = 2166136261;
  for (const ch of text) h = Math.imul(h ^ ch.charCodeAt(0), 16777619);
  return (h >>> 0) / 4294967296;
}

export function styleMaterial(mat, part) {
  if (part.color) {
    mat.color.set(part.color);
    mat.side = THREE.DoubleSide;
  } else if (part.layer === 'skeleton') {
    mat.color.set(BONE_TONE[part.region] ?? BONE_TONE.trunk);
    mat.shininess = 25;
    // neighbouring small bones (carpals, phalanges) get slightly different tones
    if (part.group) mat.color.offsetHSL(0, 0, (hash(part.id.replace(/_[lr]$/, '')) - 0.5) * 0.14);
  } else if (part.layer === 'muscle') {
    // neighbours get slightly different reds so their borders read; L/R match
    const base = part.id.replace(/_[lr]$/, '');
    mat.color.offsetHSL((hash(base) - 0.5) * 0.045, 0, (hash(base + '#') - 0.5) * 0.14);
    mat.shininess = 30;
  }
  mat.emissive.copy(mat.color).multiplyScalar(0.55);
}

// Principal axis of a point cloud (power iteration on the covariance matrix).
function principalAxis(pos, centre) {
  const c = [0, 0, 0, 0, 0, 0]; // xx xy xz yy yz zz
  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i) - centre.x, y = pos.getY(i) - centre.y, z = pos.getZ(i) - centre.z;
    c[0] += x * x; c[1] += x * y; c[2] += x * z; c[3] += y * y; c[4] += y * z; c[5] += z * z;
  }
  const v = new THREE.Vector3(0.3, 1, 0.2).normalize();
  for (let n = 0; n < 24; n++) {
    v.set(c[0] * v.x + c[1] * v.y + c[2] * v.z,
          c[1] * v.x + c[3] * v.y + c[4] * v.z,
          c[2] * v.x + c[4] * v.y + c[5] * v.z).normalize();
  }
  return v;
}

// Streaks running along each muscle's long axis, drawn in the fragment shader
// so they stay sharp on the low-poly mesh and fade out before they can shimmer.
export function addFibres(mesh) {
  const pos = mesh.geometry.getAttribute('position');
  mesh.geometry.computeBoundingBox();
  const centre = mesh.geometry.boundingBox.getCenter(new THREE.Vector3());
  const axis = principalAxis(pos, centre);
  const u = new THREE.Vector3(1, 0, 0);
  if (Math.abs(axis.x) > 0.8) u.set(0, 0, 1);
  u.addScaledVector(axis, -u.dot(axis)).normalize();
  const w = new THREE.Vector3().crossVectors(axis, u);

  const fibre = new Float32Array(pos.count * 3);
  const p = new THREE.Vector3();
  for (let i = 0; i < pos.count; i++) {
    p.fromBufferAttribute(pos, i).sub(centre);
    fibre.set([p.dot(u), p.dot(w), p.dot(axis)], i * 3);
  }
  mesh.geometry.setAttribute('fibre', new THREE.BufferAttribute(fibre, 3));

  mesh.material.onBeforeCompile = (shader) => {
    shader.vertexShader = shader.vertexShader
      .replace('#include <common>', '#include <common>\nattribute vec3 fibre;\nvarying vec3 vFibre;')
      .replace('#include <begin_vertex>', '#include <begin_vertex>\nvFibre = fibre;');
    shader.fragmentShader = shader.fragmentShader
      .replace('#include <common>', '#include <common>\nvarying vec3 vFibre;')
      .replace('#include <color_fragment>', `#include <color_fragment>
        {
          float across = (vFibre.x * 0.8 + vFibre.y) * 900.0 + 1.8 * sin(vFibre.z * 55.0);
          float fine = sin(across) * 0.6 + sin(across * 0.43 + vFibre.y * 310.0) * 0.4;
          float keep = clamp(1.4 - fwidth(across) * 0.55, 0.0, 1.0);
          diffuseColor.rgb *= 1.0 + 0.22 * fine * keep;
        }`);
  };
}
