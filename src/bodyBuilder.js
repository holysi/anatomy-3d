import * as THREE from 'three';
import { styleMaterial, addFibres } from './appearance.js';

// Build layer materials from the layers config (loaded from anatomy.json)
export function createMaterials(layers) {
  const mats = {};
  for (const [key, cfg] of Object.entries(layers)) {
    mats[key] = new THREE.MeshPhongMaterial({
      color: new THREE.Color(cfg.color),
      emissive: new THREE.Color(cfg.emissive),
      emissiveIntensity: 0.3,
      shininess: 60,
      transparent: true,
      opacity: 0.88,
    });
  }
  return mats;
}

// All shapes come from data/geometry.json, which scripts/build_geometry.py derives
// from the BodyParts3D meshes.
function meshGeometry({ p, i }) {
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(p, 3));
  geo.setIndex(i);
  geo.computeVertexNormals();
  return geo;
}

// Sweep an elliptical cross-section along the path. Tubes (nerves, meridians)
// are round and may taper; bands (ligaments) are flat, flare at their
// attachments and carry fibre striations.
function sweepGeometry(c) {
  const pts = c.pts.map(p => new THREE.Vector3(...p));
  const band = c.kind === 'band';
  const around = band ? 16 : 7;
  const pos = [], col = [], idx = [];
  const tan = new THREE.Vector3(), a = new THREE.Vector3(), b = new THREE.Vector3(), v = new THREE.Vector3();

  pts.forEach((p, i) => {
    const u = i / (pts.length - 1);
    tan.subVectors(pts[Math.min(i + 1, pts.length - 1)], pts[Math.max(i - 1, 0)]).normalize();
    if (band) {
      a.set(...c.side[i]);
    } else {
      a.set(1, 0, 0);
      if (Math.abs(tan.x) > 0.9) a.set(0, 1, 0);
    }
    a.addScaledVector(tan, -a.dot(tan)).normalize();
    b.crossVectors(tan, a);

    let ra, rb;
    if (band) {
      const flare = 1 + c.flare * (2 * u - 1) ** 4;
      ra = c.w / 2 * flare;
      rb = c.t / 2;
    } else {
      ra = rb = c.r * (1 - (1 - (c.taper ?? 1)) * u);
    }
    for (let k = 0; k < around; k++) {
      const t = k / around * Math.PI * 2;
      v.copy(p).addScaledVector(a, Math.cos(t) * ra).addScaledVector(b, Math.sin(t) * rb);
      pos.push(v.x, v.y, v.z);
      if (band) {
        const shade = k % 2 ? 0.62 : 1;
        col.push(shade, shade, shade);
      }
    }
  });

  for (let i = 0; i < pts.length - 1; i++) {
    for (let k = 0; k < around; k++) {
      const n = (k + 1) % around;
      const q = i * around, r = q + around;
      idx.push(q + k, q + n, r + k, q + n, r + n, r + k);
    }
  }
  for (const [start, flip] of [[0, false], [(pts.length - 1) * around, true]]) {
    for (let k = 1; k < around - 1; k++) {
      idx.push(start, ...(flip ? [start + k, start + k + 1] : [start + k + 1, start + k]));
    }
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  if (band) geo.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
  geo.setIndex(idx);
  geo.computeVertexNormals();
  return geo;
}

// Create a ghost body outline (semi-transparent real skin, for reference)
export function createGhostBody(scene, geometry) {
  const mat = new THREE.MeshPhongMaterial({
    color: 0xc8a882,
    emissive: 0x3a2510,
    transparent: true,
    opacity: 0.09,
    side: THREE.FrontSide,
    depthWrite: false,
  });
  const skin = new THREE.Mesh(meshGeometry(geometry.ghost), mat);
  skin.userData.isGhost = true;
  scene.add(skin);
}

// Main body builder — returns Map<partId, THREE.Mesh[]>
export function buildBody(scene, materials, parts, geometry) {
  const meshMap = new Map(); // partId -> Mesh[]
  const partById = new Map(parts.map(p => [p.id, p]));

  function addMesh(id, geo) {
    const partData = partById.get(id);
    if (!partData) return;
    const mat = materials[partData.layer].clone();
    if (geo.getAttribute('color')) mat.vertexColors = true;
    styleMaterial(mat, partData);
    // decimated meshes can have the odd flipped triangle, which would show as a hole
    if (partData.layer === 'skeleton' || partData.layer === 'muscle') mat.side = THREE.DoubleSide;
    const mesh = new THREE.Mesh(geo, mat);
    mesh.castShadow = true;
    mesh.userData.partId = id;
    if (partData.layer === 'muscle' && !partData.color) addFibres(mesh);
    scene.add(mesh);
    if (!meshMap.has(id)) meshMap.set(id, []);
    meshMap.get(id).push(mesh);
  }

  for (const [id, list] of Object.entries(geometry.meshes)) {
    list.forEach(m => addMesh(id, meshGeometry(m)));
  }
  for (const [id, list] of Object.entries(geometry.curves)) {
    list.forEach(c => addMesh(id, sweepGeometry(c)));
  }
  return meshMap;
}

// Collect all clickable meshes (non-ghost)
export function getClickableMeshes(scene) {
  const result = [];
  scene.traverse(obj => {
    if (obj.isMesh && !obj.userData.isGhost) result.push(obj);
  });
  return result;
}
