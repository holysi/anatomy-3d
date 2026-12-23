import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { loadAnatomyData, loadGeometry } from './anatomyData.js';
import { createFocus } from './focus.js';
import { createMaterials, buildBody, createGhostBody, getClickableMeshes } from './bodyBuilder.js';

// ── Loaded data (populated in init) ────────────────────────────
let parts, layers, regions;
let partIndex = new Map(); // id -> part

// ── State ──────────────────────────────────────────────────────
const activeLayerState = {
  skeleton: true, muscle: false, ligament: false,
  joint: false, meridian: false, nerve: false,
};

let selectedPartId = null;
let materials = null;
let clickableMeshes = [];

let meshMap = null; // partId -> Mesh[] (a parent holds all its descendants' meshes)
const childCount = new Map();       // partId -> number of direct children
const expanded = new Set();         // parts whose children are shown

// [root, …, id] along the part tree
function lineage(id) {
  const chain = [];
  for (let p = partIndex.get(id); p; p = partIndex.get(p.group)) chain.unshift(p.id);
  return chain;
}

// ── DOM refs ───────────────────────────────────────────────────
const canvasWrap = document.getElementById('canvas-wrap');
const tooltip    = document.getElementById('tooltip');
const infoPanel  = document.getElementById('info-panel');

// ── Three.js setup ─────────────────────────────────────────────
const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setSize(canvasWrap.clientWidth, canvasWrap.clientHeight);
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.1;
canvasWrap.appendChild(renderer.domElement);

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x080d14);
scene.fog = new THREE.FogExp2(0x080d14, 0.18);

const camera = new THREE.PerspectiveCamera(42, canvasWrap.clientWidth / canvasWrap.clientHeight, 0.01, 50);
camera.position.set(0, 0.7, 3.2);
camera.lookAt(0, 0.7, 0);

const controls = new OrbitControls(camera, renderer.domElement);
controls.target.set(0, 0.7, 0);
controls.enableDamping = true;
controls.dampingFactor = 0.06;
controls.minDistance = 0.15;
controls.maxDistance = 6;
controls.update();

const focus = createFocus(camera, controls, () => clickableMeshes);

// ── Lighting ───────────────────────────────────────────────────
scene.add(new THREE.AmbientLight(0x2a4a7a, 0.9));
const dirLight = new THREE.DirectionalLight(0xffffff, 1.2);
dirLight.position.set(2, 4, 3);
dirLight.castShadow = true;
scene.add(dirLight);
const fillLight = new THREE.DirectionalLight(0x4488cc, 0.5);
fillLight.position.set(-3, 2, -2);
scene.add(fillLight);
const rimLight = new THREE.DirectionalLight(0x80c0ff, 0.3);
rimLight.position.set(0, -2, -3);
scene.add(rimLight);
const backLight = new THREE.DirectionalLight(0xfff0e0, 0.9); // keeps the back readable
backLight.position.set(-1, 2, -3);
scene.add(backLight);

const grid = new THREE.GridHelper(4, 20, 0x1a2a3a, 0x111a28);
grid.position.y = -0.42;
scene.add(grid);

// ── Raycasting ─────────────────────────────────────────────────
const raycaster  = new THREE.Raycaster();
const mouse      = new THREE.Vector2();
let   hovered    = null;

const getPartInfo        = (id) => partIndex.get(id);
const getPartLayer       = (id) => { const p = partIndex.get(id); return p ? p.layer : null; };
const getMeshes          = (id) => meshMap.get(id) || [];
const isLayerVisible     = (layer) => layer ? activeLayerState[layer] : false;
const isModeled          = (id) => meshMap.has(id);

// Hovered and selected parts glow; recomputed as a whole because a parent and
// its child share meshes.
function refreshHighlight() {
  meshMap.forEach(meshes => meshes.forEach(m => { m.material.emissiveIntensity = 0.3; }));
  for (const id of [hovered, selectedPartId]) {
    if (id) getMeshes(id).forEach(m => { m.material.emissiveIntensity = 0.85; });
  }
}

function pickPart(e) {
  const rect = canvasWrap.getBoundingClientRect();
  mouse.x = ((e.clientX - rect.left) / rect.width)  * 2 - 1;
  mouse.y = -((e.clientY - rect.top)  / rect.height) * 2 + 1;
  raycaster.setFromCamera(mouse, camera);
  const hits = raycaster.intersectObjects(clickableMeshes);
  for (const h of hits) {
    const leaf = h.object.userData.partId;
    if (!leaf || !isLayerVisible(getPartLayer(leaf))) continue;
    // the model is picked at the depth the list is currently opened to
    return lineage(leaf).find(id => !expanded.has(id)) ?? leaf;
  }
  return null;
}

function onMouseMove(e) {
  const id = pickPart(e);
  if (id) {
    if (id !== hovered) {
      hovered = id;
      refreshHighlight();
    }
    showTooltip(e.clientX, e.clientY, getPartInfo(id));
    canvasWrap.style.cursor = 'pointer';
  } else {
    if (hovered) {
      hovered = null;
      refreshHighlight();
    }
    hideTooltip();
    canvasWrap.style.cursor = 'default';
  }
}

function onClick(e) {
  const id = pickPart(e);
  if (id) {
    selectPart(id, false);
  } else {
    clearSelection();
  }
}

// ── Selection ──────────────────────────────────────────────────
function selectPart(id, fromList) {
  selectedPartId = id;
  refreshHighlight();
  lineage(id).slice(0, -1).forEach(a => expanded.add(a));
  if (fromList && childCount.has(id)) expanded.add(id);
  filterList();
  if (!fromList) focus.restore();
  showInfoPanel(getPartInfo(id));
  syncListSelection();
  // Ensure the part's layer is on (so a list click reveals it)
  if (fromList) {
    const layer = getPartLayer(id);
    if (layer && !activeLayerState[layer]) {
      activeLayerState[layer] = true;
      updateLayerButton(layer);
      applyLayerVisibility();
    }
    if (isModeled(id)) focus.frame(getMeshes(id), getPartInfo(id).view);
    else focus.restore();
  }
}

function clearSelection() {
  selectedPartId = null;
  refreshHighlight();
  focus.restore();
  showInfoPanelEmpty();
  syncListSelection();
}

canvasWrap.addEventListener('mousemove', onMouseMove);
canvasWrap.addEventListener('click', onClick);

// ── Tooltip ────────────────────────────────────────────────────
function showTooltip(cx, cy, info) {
  if (!info) return;
  const layer = layers[info.layer];
  tooltip.innerHTML = `
    <div class="tt-zh">${info.name_zh}</div>
    <div class="tt-en">${info.name_en}</div>
    <div class="tt-layer" style="color:${layer.color}">${layer.label_zh} · ${layer.label_en}</div>`;
  const rect = canvasWrap.getBoundingClientRect();
  let x = cx - rect.left + 14, y = cy - rect.top - 10;
  if (x + 210 > rect.width)  x = cx - rect.left - 210;
  if (y + 80  > rect.height) y = cy - rect.top - 80;
  tooltip.style.left = x + 'px';
  tooltip.style.top  = y + 'px';
  tooltip.style.display = 'block';
}
const hideTooltip = () => { tooltip.style.display = 'none'; };

// ── Info panel ─────────────────────────────────────────────────
function showInfoPanel(info) {
  const layer = layers[info.layer];
  const region = regions[info.region];
  const meta = [];
  if (info.name_la) meta.push(`<div class="info-meta-row"><span>拉丁文 Latin</span><b>${info.name_la}</b></div>`);
  if (region)       meta.push(`<div class="info-meta-row"><span>區域 Region</span><b>${region.zh} · ${region.en}</b></div>`);
  if (info.fmaId)   meta.push(`<div class="info-meta-row"><span>FMA ID</span><b>${info.fmaId}</b></div>`);

  // joint-specific classification (from joint reference sheet)
  let jointBlock = '';
  if (info.layer === 'joint' && (info.joint_type || info.articulation_zh)) {
    const jr = [];
    if (info.joint_mobility)  jr.push(`<div class="info-meta-row"><span>動度分類</span><b>${info.joint_mobility}關節</b></div>`);
    if (info.joint_structure) jr.push(`<div class="info-meta-row"><span>構造分類</span><b>${info.joint_structure}關節</b></div>`);
    if (info.joint_type)      jr.push(`<div class="info-meta-row"><span>運動類型</span><b>${info.joint_type}</b></div>`);
    if (info.articulation_zh) jr.push(`<div class="info-meta-row info-meta-wide"><span>關節骨</span><b>${info.articulation_zh}</b></div>`);
    jointBlock = `
      <hr class="info-divider">
      <div class="info-section-title">關節分類 · Joint Classification</div>
      <div class="info-meta">${jr.join('')}</div>`;
  }

  let acu = '';
  if (info.acupoints && info.acupoints.length) {
    const chips = info.acupoints.map(a =>
      `<span class="acu-chip">${a.code} ${a.name_zh}<small>${a.name_en}</small></span>`).join('');
    acu = `
      <hr class="info-divider">
      <div class="info-section-title">代表穴位 · Key Acupoints ${info.acupoint_count ? `(共 ${info.acupoint_count} 穴)` : ''}</div>
      <div class="acu-wrap">${chips}</div>`;
  }

  const notModeled = isModeled(info.id) ? '' :
    `<div class="not-modeled">⚠ 此部位尚未建立 3D 模型，僅供清單查詢</div>`;

  infoPanel.innerHTML = `
    <div class="info-badge" style="--layer-color:${layer.color}">
      <span class="dot"></span>${layer.label_zh} · ${layer.label_en}
    </div>
    <div class="info-name-zh">${info.name_zh}</div>
    <div class="info-name-en">${info.name_en}</div>
    ${notModeled}
    <div class="info-meta">${meta.join('')}</div>
    ${jointBlock}
    <hr class="info-divider">
    <div class="info-section-title">中文說明</div>
    <p class="info-desc">${info.desc_zh}</p>
    <hr class="info-divider">
    <div class="info-section-title">English</div>
    <p class="info-desc">${info.desc_en}</p>
    ${acu}`;
  infoPanel.scrollTop = 0;
}

function showInfoPanelEmpty() {
  infoPanel.innerHTML = `
    <div class="info-empty">
      <span class="arrow">☝️</span>
      點擊 3D 模型上的部位，或從<br>下方清單選擇，查看詳細說明<br><br>
      <small>Click a body part or pick<br>from the list below</small>
    </div>`;
}

// ── Layer visibility ───────────────────────────────────────────
function applyLayerVisibility() {
  meshMap.forEach((meshes, partId) => {
    const visible = isLayerVisible(getPartLayer(partId));
    meshes.forEach(m => { m.visible = visible; });
  });
  filterList();
}

function updateLayerButton(layer) {
  const btn = document.querySelector(`.layer-btn[data-layer="${layer}"]`);
  if (btn) btn.classList.toggle('active', activeLayerState[layer]);
}

// ── Sidebar: layer toggles ─────────────────────────────────────
function buildLayerButtons() {
  const layerContainer = document.getElementById('layer-buttons');
  layerContainer.innerHTML = '';
  Object.entries(layers).forEach(([key, cfg]) => {
    const count = parts.filter(p => p.layer === key).length;
    const btn = document.createElement('button');
    btn.className = 'layer-btn' + (activeLayerState[key] ? ' active' : '');
    btn.style.setProperty('--layer-color', cfg.color);
    btn.dataset.layer = key;
    btn.innerHTML = `
      <span class="layer-dot" style="background:${cfg.color};box-shadow:0 0 6px ${cfg.color}"></span>
      <span class="layer-name-zh">${cfg.label_zh}</span>
      <span class="layer-count">${count}</span>
      <span class="layer-name-en">${cfg.label_en}</span>
      <span class="layer-check"></span>`;
    btn.addEventListener('click', () => {
      activeLayerState[key] = !activeLayerState[key];
      btn.classList.toggle('active', activeLayerState[key]);
      applyLayerVisibility();
      if (selectedPartId && getPartLayer(selectedPartId) === key && !activeLayerState[key]) {
        clearSelection();
      }
    });
    layerContainer.appendChild(btn);
  });
}

// ── Sidebar: searchable part list ──────────────────────────────
let listSearchTerm = '';

function buildPartList() {
  const listEl = document.getElementById('part-list');
  listEl.innerHTML = '';
  // group by layer, preserving layers config order
  Object.keys(layers).forEach(layerKey => {
    const cfg = layers[layerKey];
    const group = parts.filter(p => p.layer === layerKey);
    if (!group.length) return;
    const groupEl = document.createElement('div');
    groupEl.className = 'list-group';
    groupEl.dataset.layer = layerKey;
    groupEl.innerHTML = `<div class="list-group-head" style="--layer-color:${cfg.color}">
      <span class="layer-dot" style="background:${cfg.color}"></span>${cfg.label_zh} ${cfg.label_en}</div>`;
    group.forEach(p => {
      const item = document.createElement('button');
      const kids = childCount.get(p.id);
      item.className = 'list-item';
      item.dataset.id = p.id;
      item.dataset.search = `${p.name_zh} ${p.name_en} ${p.name_la || ''}`.toLowerCase();
      item.style.setProperty('--depth', lineage(p.id).length - 1);
      item.innerHTML = `
        <span class="li-toggle${kids ? '' : ' leaf'}">▸</span>
        <span class="li-zh">${p.name_zh}</span>
        <span class="li-en">${p.name_en}</span>
        ${isModeled(p.id) ? '' : '<span class="li-flag">未建模</span>'}`;
      item.addEventListener('click', (e) => {
        if (kids && e.target.classList.contains('li-toggle')) { // open/close only
          if (!expanded.delete(p.id)) expanded.add(p.id);
          filterList();
          return;
        }
        selectPart(p.id, true);
      });
      groupEl.appendChild(item);
    });
    listEl.appendChild(groupEl);
  });
}

function filterList() {
  const term = listSearchTerm.trim().toLowerCase();
  // a search hit inside a closed branch also shows the path leading to it
  const onPath = new Set();
  if (term) {
    document.querySelectorAll('.list-item').forEach(item => {
      if (item.dataset.search.includes(term)) lineage(item.dataset.id).forEach(id => onPath.add(id));
    });
  }
  document.querySelectorAll('.list-group').forEach(group => {
    const layerKey = group.dataset.layer;
    const layerOn = activeLayerState[layerKey];
    let anyVisible = false;
    group.querySelectorAll('.list-item').forEach(item => {
      const id = item.dataset.id;
      // When searching, show across all layers; otherwise respect layer toggle
      const show = term ? onPath.has(id)
        : layerOn && lineage(id).slice(0, -1).every(a => expanded.has(a));
      item.classList.toggle('open', expanded.has(id));
      item.style.display = show ? '' : 'none';
      if (show) anyVisible = true;
    });
    group.style.display = anyVisible ? '' : 'none';
  });
}

function syncListSelection() {
  document.querySelectorAll('.list-item').forEach(item => {
    item.classList.toggle('selected', item.dataset.id === selectedPartId);
  });
  const sel = document.querySelector('.list-item.selected');
  if (sel) sel.scrollIntoView({ block: 'nearest' });
}

// ── Control buttons ────────────────────────────────────────────
function wireControls() {
  document.getElementById('btn-all').addEventListener('click', () => {
    Object.keys(activeLayerState).forEach(k => activeLayerState[k] = true);
    document.querySelectorAll('.layer-btn').forEach(b => b.classList.add('active'));
    applyLayerVisibility();
  });
  document.getElementById('btn-none').addEventListener('click', () => {
    Object.keys(activeLayerState).forEach(k => activeLayerState[k] = false);
    document.querySelectorAll('.layer-btn').forEach(b => b.classList.remove('active'));
    clearSelection();
    applyLayerVisibility();
  });
  document.getElementById('btn-reset').addEventListener('click', () => {
    focus.cancel();
    focus.restore();
    controls.target.set(0, 0.7, 0);
    camera.position.set(0, 0.7, 3.2);
    controls.update();
  });
  const search = document.getElementById('part-search');
  search.addEventListener('input', () => { listSearchTerm = search.value; filterList(); });
}

// ── Resize ─────────────────────────────────────────────────────
const ro = new ResizeObserver(() => {
  const w = canvasWrap.clientWidth, h = canvasWrap.clientHeight;
  renderer.setSize(w, h);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
});
ro.observe(canvasWrap);

// ── Render loop ────────────────────────────────────────────────
function animate() {
  requestAnimationFrame(animate);
  focus.update(performance.now());
  controls.update();
  renderer.render(scene, camera);
}

// ── Init ───────────────────────────────────────────────────────
async function init() {
  const [data, geometry] = await Promise.all([loadAnatomyData(), loadGeometry()]);
  parts   = data.parts;
  layers  = data.layers;
  regions = data.regions;
  partIndex = new Map(parts.map(p => [p.id, p]));

  materials = createMaterials(layers);

  const body = new THREE.Group();
  scene.add(body);
  meshMap = buildBody(body, materials, parts, geometry);
  // children follow their parent in anatomy.json, so walking backwards fills deepest first
  for (const p of [...parts].reverse()) {
    if (!p.group) continue;
    childCount.set(p.group, (childCount.get(p.group) || 0) + 1);
    meshMap.set(p.group, [...(meshMap.get(p.group) || []), ...(meshMap.get(p.id) || [])]);
  }
  createGhostBody(body, geometry);
  clickableMeshes = getClickableMeshes(body);

  buildLayerButtons();
  buildPartList();
  wireControls();
  applyLayerVisibility();
  showInfoPanelEmpty();
  updateStatLine();

  animate();
}

function updateStatLine() {
  const statEl = document.getElementById('stat-line');
  if (!statEl) return;
  const modeledCount = parts.filter(p => isModeled(p.id)).length;
  statEl.textContent = `${parts.length} 部位 · ${modeledCount} 已建模`;
}

init().catch(err => {
  console.error(err);
  infoPanel.innerHTML = `<div class="info-empty" style="color:#e06">載入資料失敗：${err.message}</div>`;
});
