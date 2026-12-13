// 隙间 WebUI — 视频通话的 3D 卧室
//
// 没有 VRM 形象时，通话画面不是黑屏或一张静态图，而是一间用 three.js
// 实时渲染的卧室：木地板、墙面、床、书桌、窗外的夜色、台灯和浮尘都有
// 程序化贴图与光照。角色有可用模型时把模型放进房间，没有模型就保留房间
// 与角色名牌。
//
// three 在第一次挂载时才动态加载，node 测试可以安全 import 本模块。

import {
  disposeVRM,
  loadVRM,
  normalizeVRM,
  relaxDefaultPose,
  resolveModelURL,
} from "./vrm-loader.js";

const RUNTIME = {
  three: "../vendor/three.module.js",
  gltf: "../vendor/addons/loaders/GLTFLoader.js",
  vrm: "../vendor/three-vrm.module.js",
};

function makeCanvas(size = 512) {
  if (typeof document === "undefined") return null;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  return canvas;
}

function canvasTexture(THREE, canvas, repeat = [1, 1]) {
  if (!canvas) return null;
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.wrapS = THREE.RepeatWrapping;
  texture.wrapT = THREE.RepeatWrapping;
  texture.repeat.set(repeat[0], repeat[1]);
  texture.anisotropy = 4;
  return texture;
}

function woodTexture(THREE) {
  const canvas = makeCanvas(512);
  if (!canvas) return null;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#6f4a32";
  ctx.fillRect(0, 0, 512, 512);
  const plank = 64;
  for (let y = 0; y < 512; y += plank) {
    const shade = 92 + Math.round(Math.random() * 26);
    ctx.fillStyle = `rgb(${shade + 22}, ${shade - 12}, ${shade - 34})`;
    ctx.fillRect(0, y + 2, 512, plank - 4);
    ctx.strokeStyle = "rgba(35, 20, 10, 0.42)";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(512, y);
    ctx.stroke();
    for (let i = 0; i < 18; i += 1) {
      const gy = y + 6 + Math.random() * (plank - 12);
      ctx.strokeStyle = `rgba(52, 31, 16, ${0.12 + Math.random() * 0.22})`;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(0, gy);
      ctx.bezierCurveTo(140, gy + 5, 340, gy - 5, 512, gy + 2);
      ctx.stroke();
    }
    const knotX = 60 + Math.random() * 392;
    ctx.strokeStyle = "rgba(40, 22, 10, 0.35)";
    ctx.beginPath();
    ctx.ellipse(knotX, y + plank / 2, 12, 5, 0, 0, Math.PI * 2);
    ctx.stroke();
  }
  return canvasTexture(THREE, canvas, [3, 3]);
}

function wallTexture(THREE) {
  const canvas = makeCanvas(512);
  if (!canvas) return null;
  const ctx = canvas.getContext("2d");
  const grad = ctx.createLinearGradient(0, 0, 0, 512);
  grad.addColorStop(0, "#cbb9a2");
  grad.addColorStop(1, "#b6a28b");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, 512, 512);
  for (let i = 0; i < 9000; i += 1) {
    const tone = Math.random() > 0.5 ? 255 : 60;
    ctx.fillStyle = `rgba(${tone}, ${tone}, ${tone}, ${Math.random() * 0.035})`;
    ctx.fillRect(Math.random() * 512, Math.random() * 512, 1.5, 1.5);
  }
  for (let x = 0; x < 512; x += 96) {
    ctx.fillStyle = "rgba(120, 100, 80, 0.05)";
    ctx.fillRect(x, 0, 2, 512);
  }
  return canvasTexture(THREE, canvas, [2, 1]);
}

function rugTexture(THREE) {
  const canvas = makeCanvas(512);
  if (!canvas) return null;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#5b4a52";
  ctx.fillRect(0, 0, 512, 512);
  const bands = ["#7d5f63", "#3f434f", "#a3826f", "#6a5356"];
  for (let i = 0; i < 7; i += 1) {
    ctx.strokeStyle = bands[i % bands.length];
    ctx.lineWidth = 14;
    ctx.strokeRect(26 + i * 18, 26 + i * 18, 460 - i * 36, 460 - i * 36);
  }
  ctx.strokeStyle = "rgba(220, 198, 178, 0.55)";
  ctx.lineWidth = 3;
  for (let i = 0; i < 12; i += 1) {
    ctx.beginPath();
    ctx.moveTo(40 + i * 36, 40);
    ctx.lineTo(40 + i * 36, 472);
    ctx.stroke();
  }
  for (let i = 0; i < 12; i += 1) {
    ctx.beginPath();
    ctx.moveTo(40, 40 + i * 36);
    ctx.lineTo(472, 40 + i * 36);
    ctx.stroke();
  }
  return canvasTexture(THREE, canvas, [1, 1]);
}

function blanketTexture(THREE) {
  const canvas = makeCanvas(512);
  if (!canvas) return null;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#8c5c52";
  ctx.fillRect(0, 0, 512, 512);
  for (let y = 0; y < 512; y += 26) {
    ctx.fillStyle = y % 52 === 0 ? "rgba(230, 200, 188, 0.12)" : "rgba(60, 26, 24, 0.12)";
    ctx.fillRect(0, y, 512, 12);
  }
  ctx.strokeStyle = "rgba(245, 222, 204, 0.18)";
  ctx.lineWidth = 2;
  for (let x = 0; x < 512; x += 24) {
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x + 12, 512);
    ctx.stroke();
  }
  return canvasTexture(THREE, canvas, [2, 1]);
}

function nightWindowTexture(THREE) {
  const canvas = makeCanvas(512);
  if (!canvas) return null;
  const ctx = canvas.getContext("2d");
  const sky = ctx.createLinearGradient(0, 0, 0, 512);
  sky.addColorStop(0, "#0c1734");
  sky.addColorStop(0.55, "#1c3059");
  sky.addColorStop(1, "#35506f");
  ctx.fillStyle = sky;
  ctx.fillRect(0, 0, 512, 512);
  for (let i = 0; i < 160; i += 1) {
    const radius = Math.random() * 1.4;
    ctx.fillStyle = `rgba(232, 240, 255, ${0.35 + Math.random() * 0.65})`;
    ctx.beginPath();
    ctx.arc(Math.random() * 512, Math.random() * 280, radius, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.fillStyle = "rgba(244, 238, 205, 0.92)";
  ctx.beginPath();
  ctx.arc(392, 96, 34, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = "rgba(210, 220, 240, 0.35)";
  ctx.beginPath();
  ctx.arc(392, 96, 52, 0, Math.PI * 2);
  ctx.fill();
  // 远处的城市轮廓与窗内灯光
  ctx.fillStyle = "#0a1424";
  for (let x = 0; x < 512; x += 28) {
    const height = 40 + Math.random() * 110;
    ctx.fillRect(x, 512 - height, 22, height);
  }
  ctx.fillStyle = "rgba(255, 214, 140, 0.75)";
  for (let i = 0; i < 70; i += 1) {
    const x = Math.random() * 512;
    const y = 400 + Math.random() * 100;
    ctx.fillRect(x, y, 3, 4);
  }
  return canvasTexture(THREE, canvas, [1, 1]);
}

function pictureTexture(THREE) {
  const canvas = makeCanvas(512);
  if (!canvas) return null;
  const ctx = canvas.getContext("2d");
  const grad = ctx.createLinearGradient(0, 0, 512, 512);
  grad.addColorStop(0, "#1f3a4a");
  grad.addColorStop(1, "#b46a4f");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, 512, 512);
  ctx.fillStyle = "rgba(248, 226, 188, 0.72)";
  ctx.beginPath();
  ctx.arc(352, 160, 56, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = "rgba(24, 32, 42, 0.72)";
  ctx.beginPath();
  ctx.moveTo(0, 512);
  ctx.lineTo(0, 340);
  ctx.lineTo(130, 260);
  ctx.lineTo(260, 360);
  ctx.lineTo(390, 280);
  ctx.lineTo(512, 360);
  ctx.lineTo(512, 512);
  ctx.closePath();
  ctx.fill();
  ctx.strokeStyle = "rgba(255, 236, 210, 0.5)";
  ctx.lineWidth = 6;
  ctx.beginPath();
  ctx.moveTo(60, 420);
  ctx.bezierCurveTo(180, 320, 300, 470, 460, 330);
  ctx.stroke();
  return canvasTexture(THREE, canvas, [1, 1]);
}

function box(THREE, width, height, depth, material, x, y, z) {
  const mesh = new THREE.Mesh(new THREE.BoxGeometry(width, height, depth), material);
  mesh.position.set(x, y, z);
  mesh.castShadow = true;
  mesh.receiveShadow = true;
  return mesh;
}

function softMaterial(THREE, color, roughness = 0.85, metalness = 0.05) {
  return new THREE.MeshStandardMaterial({ color, roughness, metalness });
}

export async function mountCallScene(container, { character = null, modelUrl = "", win = globalThis } = {}) {
  const disposeList = [];
  let disposed = false;
  const fallback = () => {
    const node = document.createElement("div");
    node.className = "call-stage-fallback";
    node.innerHTML =
      '<div class="call-stage-fallback-glow"></div>' +
      '<div class="call-stage-fallback-copy">这个浏览器不支持 WebGL，通话画面显示为静态房间。</div>';
    container.append(node);
    return {
      dispose() {
        node.remove();
      },
      setSpeaking() {},
      setListening() {},
    };
  };
  try {
    const canvas = document.createElement("canvas");
    if (!canvas.getContext || !(canvas.getContext("webgl2") || canvas.getContext("webgl"))) {
      return fallback();
    }
  } catch {
    return fallback();
  }

  let THREE;
  try {
    THREE = await import(RUNTIME.three);
  } catch {
    return fallback();
  }
  if (disposed) return { dispose() {}, setSpeaking() {}, setListening() {} };

  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false });
  renderer.setPixelRatio(Math.min(win.devicePixelRatio || 1, 2));
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.12;
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  container.append(renderer.domElement);
  renderer.domElement.className = "call-stage-canvas";

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x0d1018);
  scene.fog = new THREE.Fog(0x0d1018, 9, 18);

  const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 60);
  camera.position.set(0, 1.62, 4.0);
  camera.lookAt(0, 1.02, -0.9);

  const room = new THREE.Group();
  scene.add(room);
  disposeList.push(() => scene.clear());

  const wood = woodTexture(THREE);
  const wall = wallTexture(THREE);
  const rug = rugTexture(THREE);
  const blanket = blanketTexture(THREE);
  const sky = nightWindowTexture(THREE);
  const art = pictureTexture(THREE);

  const floorMat = new THREE.MeshStandardMaterial({ map: wood, roughness: 0.82, metalness: 0.02 });
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(8.4, 8.4), floorMat);
  floor.rotation.x = -Math.PI / 2;
  floor.receiveShadow = true;
  room.add(floor);

  const wallMat = new THREE.MeshStandardMaterial({ map: wall, roughness: 0.96, metalness: 0 });
  const backWall = new THREE.Mesh(new THREE.PlaneGeometry(8.4, 3.4), wallMat);
  backWall.position.set(0, 1.7, -3.2);
  backWall.receiveShadow = true;
  room.add(backWall);
  const leftWall = new THREE.Mesh(new THREE.PlaneGeometry(6.6, 3.4), wallMat);
  leftWall.rotation.y = Math.PI / 2;
  leftWall.position.set(-4.2, 1.7, 0);
  leftWall.receiveShadow = true;
  room.add(leftWall);
  const rightWall = new THREE.Mesh(new THREE.PlaneGeometry(6.6, 3.4), wallMat);
  rightWall.rotation.y = -Math.PI / 2;
  rightWall.position.set(4.2, 1.7, 0);
  rightWall.receiveShadow = true;
  room.add(rightWall);
  const ceiling = new THREE.Mesh(new THREE.PlaneGeometry(8.4, 6.6), softMaterial(THREE, 0xd8cec0, 1));
  ceiling.rotation.x = Math.PI / 2;
  ceiling.position.set(0, 3.4, 0);
  room.add(ceiling);

  // 窗：夜色贴图 + 木框 + 两侧窗帘
  const windowGroup = new THREE.Group();
  windowGroup.position.set(-1.15, 1.95, -3.17);
  room.add(windowGroup);
  const glass = new THREE.Mesh(
    new THREE.PlaneGeometry(2.5, 1.55),
    new THREE.MeshStandardMaterial({
      map: sky,
      emissive: new THREE.Color(0x36527a),
      emissiveMap: sky,
      emissiveIntensity: 0.55,
      roughness: 0.2,
      metalness: 0.1,
    }),
  );
  windowGroup.add(glass);
  const frameMat = softMaterial(THREE, 0x3d2c22, 0.7);
  windowGroup.add(box(THREE, 2.7, 0.12, 0.14, frameMat, 0, 0.84, 0.05));
  windowGroup.add(box(THREE, 2.7, 0.12, 0.14, frameMat, 0, -0.84, 0.05));
  windowGroup.add(box(THREE, 0.12, 1.8, 0.14, frameMat, -1.31, 0, 0.05));
  windowGroup.add(box(THREE, 0.12, 1.8, 0.14, frameMat, 1.31, 0, 0.05));
  windowGroup.add(box(THREE, 0.08, 1.6, 0.1, frameMat, 0, 0, 0.05));
  windowGroup.add(box(THREE, 2.5, 0.08, 0.1, frameMat, 0, 0.1, 0.05));
  const curtainMat = softMaterial(THREE, 0x4c3a3c, 0.95);
  for (const side of [-1, 1]) {
    const curtain = new THREE.Mesh(new THREE.PlaneGeometry(0.62, 2.4, 10, 1), curtainMat);
    for (let i = 0; i < curtain.geometry.attributes.position.count; i += 1) {
      const x = curtain.geometry.attributes.position.getX(i);
      curtain.geometry.attributes.position.setZ(i, Math.sin(x * 24) * 0.05);
    }
    curtain.geometry.computeVertexNormals();
    curtain.position.set(side * 1.72, -0.25, 0.16);
    windowGroup.add(curtain);
  }

  // 月光从窗口洒进来
  const moonLight = new THREE.SpotLight(0x9fc4ff, 26, 11, Math.PI / 4.6, 0.6, 1.2);
  moonLight.position.set(-1.2, 3.1, -2.7);
  moonLight.target.position.set(-0.4, 0.2, 1.2);
  moonLight.castShadow = true;
  moonLight.shadow.mapSize.set(1024, 1024);
  scene.add(moonLight, moonLight.target);

  // 床
  const bedGroup = new THREE.Group();
  bedGroup.position.set(-2.0, 0, -1.7);
  room.add(bedGroup);
  const bedWood = softMaterial(THREE, 0x4b3224, 0.72);
  bedGroup.add(box(THREE, 2.0, 0.24, 2.9, bedWood, 0, 0.3, 0));
  const headboard = box(THREE, 2.1, 1.15, 0.16, bedWood, 0, 0.85, -1.48);
  bedGroup.add(headboard);
  const mattress = box(
    THREE,
    1.86,
    0.28,
    2.72,
    softMaterial(THREE, 0xd9d1c4, 0.95),
    0,
    0.56,
    0.02,
  );
  bedGroup.add(mattress);
  const blanketMesh = box(
    THREE,
    1.9,
    0.16,
    1.7,
    new THREE.MeshStandardMaterial({ map: blanket, roughness: 1 }),
    0,
    0.73,
    0.5,
  );
  bedGroup.add(blanketMesh);
  for (const side of [-0.46, 0.46]) {
    const pillow = box(
      THREE,
      0.76,
      0.18,
      0.42,
      softMaterial(THREE, 0xe8e0d2, 0.98),
      side,
      0.78,
      -1.05,
    );
    pillow.rotation.x = -0.08;
    bedGroup.add(pillow);
  }
  for (const [x, z] of [[-0.88, -1.3], [0.88, -1.3], [-0.88, 1.3], [0.88, 1.3]]) {
    bedGroup.add(box(THREE, 0.12, 0.3, 0.12, bedWood, x, 0.15, z));
  }

  // 床头柜与台灯
  const nightstand = new THREE.Group();
  nightstand.position.set(-3.55, 0, -2.25);
  room.add(nightstand);
  nightstand.add(box(THREE, 0.72, 0.62, 0.62, bedWood, 0, 0.31, 0));
  const lampShade = new THREE.Mesh(
    new THREE.ConeGeometry(0.24, 0.32, 24, 1, true),
    new THREE.MeshStandardMaterial({
      color: 0xffd7a0,
      emissive: 0xffb35c,
      emissiveIntensity: 1.6,
      roughness: 0.6,
      side: THREE.DoubleSide,
    }),
  );
  lampShade.position.set(0, 0.95, 0);
  nightstand.add(lampShade);
  const lampPole = new THREE.Mesh(
    new THREE.CylinderGeometry(0.03, 0.05, 0.42, 12),
    softMaterial(THREE, 0x5a4636, 0.4, 0.6),
  );
  lampPole.position.set(0, 0.74, 0);
  nightstand.add(lampPole);
  const lampLight = new THREE.PointLight(0xffb86b, 14, 5.5, 1.6);
  lampLight.position.set(0, 0.95, 0);
  lampLight.castShadow = true;
  nightstand.add(lampLight);

  // 书桌、椅子、笔电
  const desk = new THREE.Group();
  desk.position.set(2.55, 0, -2.3);
  room.add(desk);
  desk.add(box(THREE, 2.1, 0.12, 1.0, bedWood, 0, 0.86, 0));
  for (const [x, z] of [[-0.92, -0.38], [0.92, -0.38], [-0.92, 0.38], [0.92, 0.38]]) {
    desk.add(box(THREE, 0.09, 0.8, 0.09, bedWood, x, 0.42, z));
  }
  const laptopBase = box(THREE, 0.78, 0.04, 0.54, softMaterial(THREE, 0x2b2d31, 0.5, 0.4), 0, 0.94, 0.04);
  desk.add(laptopBase);
  const laptopScreen = box(
    THREE,
    0.78,
    0.5,
    0.03,
    new THREE.MeshStandardMaterial({
      color: 0x1b2430,
      emissive: 0x4f8fff,
      emissiveIntensity: 0.8,
      roughness: 0.35,
    }),
    0,
    1.2,
    -0.23,
  );
  laptopScreen.rotation.x = -0.18;
  desk.add(laptopScreen);
  const chair = new THREE.Group();
  chair.position.set(2.5, 0, -1.05);
  room.add(chair);
  chair.add(box(THREE, 0.58, 0.08, 0.58, softMaterial(THREE, 0x30343c, 0.9), 0, 0.48, 0));
  chair.add(box(THREE, 0.58, 0.62, 0.08, softMaterial(THREE, 0x30343c, 0.9), 0, 0.82, -0.27));
  const chairPole = new THREE.Mesh(
    new THREE.CylinderGeometry(0.05, 0.05, 0.44, 10),
    softMaterial(THREE, 0x8b8f96, 0.3, 0.7),
  );
  chairPole.position.set(0, 0.24, 0);
  chair.add(chairPole);

  // 地毯
  const rugMesh = new THREE.Mesh(
    new THREE.PlaneGeometry(3.8, 2.8),
    new THREE.MeshStandardMaterial({ map: rug, roughness: 1 }),
  );
  rugMesh.rotation.x = -Math.PI / 2;
  rugMesh.position.set(0.2, 0.012, 0.25);
  rugMesh.receiveShadow = true;
  room.add(rugMesh);

  // 书柜与书
  const shelf = new THREE.Group();
  shelf.position.set(3.85, 0, 0.4);
  shelf.rotation.y = -Math.PI / 2;
  room.add(shelf);
  shelf.add(box(THREE, 2.0, 0.08, 0.34, bedWood, 0, 0.42, 0));
  for (const y of [0.85, 1.28, 1.71]) {
    shelf.add(box(THREE, 2.0, 0.06, 0.34, bedWood, 0, y, 0));
  }
  const bookColors = [0x9a5b4d, 0x537a76, 0xb79a62, 0x5d5a86, 0x8e6b4a, 0x7a8b5a];
  for (let row = 0; row < 3; row += 1) {
    let x = -0.9;
    while (x < 0.9) {
      const width = 0.08 + Math.random() * 0.06;
      const height = 0.24 + Math.random() * 0.1;
      shelf.add(
        box(
          THREE,
          width,
          height,
          0.22,
          softMaterial(THREE, bookColors[Math.floor(Math.random() * bookColors.length)], 0.9),
          x,
          0.46 + row * 0.43 + height / 2,
          0,
        ),
      );
      x += width + 0.025;
    }
  }

  // 绿植
  const plant = new THREE.Group();
  plant.position.set(3.35, 0, -2.55);
  room.add(plant);
  plant.add(
    new THREE.Mesh(
      new THREE.CylinderGeometry(0.26, 0.2, 0.42, 18),
      softMaterial(THREE, 0xa06a4f, 0.85),
    ),
  ).position.set(0, 0.21, 0);
  const leafMat = softMaterial(THREE, 0x4f7d4a, 0.9);
  for (let i = 0; i < 8; i += 1) {
    const leaf = new THREE.Mesh(new THREE.ConeGeometry(0.1, 0.62, 8), leafMat);
    leaf.position.set(Math.sin(i * 1.7) * 0.16, 0.72 + Math.random() * 0.24, Math.cos(i * 1.7) * 0.16);
    leaf.rotation.z = Math.sin(i) * 0.55;
    leaf.rotation.x = Math.cos(i) * 0.35;
    leaf.castShadow = true;
    plant.add(leaf);
  }

  // 墙上挂画
  const artFrame = new THREE.Group();
  artFrame.position.set(1.2, 2.25, -3.16);
  room.add(artFrame);
  artFrame.add(box(THREE, 1.15, 0.82, 0.06, softMaterial(THREE, 0x2f241e, 0.8), 0, 0, 0));
  const artMesh = new THREE.Mesh(
    new THREE.PlaneGeometry(1.0, 0.68),
    new THREE.MeshStandardMaterial({ map: art, roughness: 0.9 }),
  );
  artMesh.position.z = 0.04;
  artFrame.add(artMesh);

  // 串灯：沿后墙的一条弧线
  const stringPoints = [];
  for (let i = 0; i <= 22; i += 1) {
    const t = i / 22;
    stringPoints.push(new THREE.Vector3(-3.8 + t * 7.6, 2.9 - Math.sin(t * Math.PI) * 0.55, -3.0));
  }
  const stringCurve = new THREE.CatmullRomCurve3(stringPoints);
  const wire = new THREE.Mesh(
    new THREE.TubeGeometry(stringCurve, 40, 0.008, 6, false),
    softMaterial(THREE, 0x2a211c, 0.9),
  );
  room.add(wire);
  const bulbMat = new THREE.MeshStandardMaterial({
    color: 0xffe0a8,
    emissive: 0xffc67a,
    emissiveIntensity: 2.4,
    roughness: 0.4,
  });
  for (let i = 2; i < stringPoints.length; i += 3) {
    const bulb = new THREE.Mesh(new THREE.SphereGeometry(0.035, 10, 8), bulbMat);
    bulb.position.copy(stringPoints[i]);
    bulb.position.y -= 0.05;
    room.add(bulb);
  }

  // 浮尘
  const dustCount = 260;
  const dustPositions = new Float32Array(dustCount * 3);
  for (let i = 0; i < dustCount; i += 1) {
    dustPositions[i * 3] = (Math.random() - 0.5) * 7;
    dustPositions[i * 3 + 1] = 0.2 + Math.random() * 2.6;
    dustPositions[i * 3 + 2] = (Math.random() - 0.5) * 5.5;
  }
  const dustGeometry = new THREE.BufferGeometry();
  dustGeometry.setAttribute("position", new THREE.BufferAttribute(dustPositions, 3));
  const dust = new THREE.Points(
    dustGeometry,
    new THREE.PointsMaterial({
      color: 0xffe6be,
      size: 0.018,
      transparent: true,
      opacity: 0.45,
      depthWrite: false,
    }),
  );
  scene.add(dust);

  scene.add(new THREE.HemisphereLight(0xbfd4ff, 0x4a3524, 0.7));
  const ambient = new THREE.AmbientLight(0x6b5747, 0.5);
  scene.add(ambient);

  // 角色：有模型就加载，没有就留一个发光的站台与名牌。
  let vrm = null;
  let mixer = null;
  let modelLoadError = "";
  const pedestal = new THREE.Group();
  pedestal.position.set(0, 0, -0.75);
  scene.add(pedestal);
  const ringMat = new THREE.MeshStandardMaterial({
    color: 0x9fc4ff,
    emissive: 0x5f8fff,
    emissiveIntensity: 1.2,
    transparent: true,
    opacity: 0.55,
    roughness: 0.3,
  });
  const ring = new THREE.Mesh(new THREE.RingGeometry(0.42, 0.5, 48), ringMat);
  ring.rotation.x = -Math.PI / 2;
  ring.position.y = 0.015;
  pedestal.add(ring);
  const glow = new THREE.PointLight(0x6f9fff, 8, 3.2, 1.5);
  glow.position.set(0, 0.8, 0);
  pedestal.add(glow);

  if (modelUrl) {
    try {
      const [gltfModule, vrmModule] = await Promise.all([
        import(RUNTIME.gltf),
        import(RUNTIME.vrm),
      ]);
      const loaded = await loadVRM({
        url: modelUrl,
        THREE,
        GLTFLoader: gltfModule.GLTFLoader,
        VRMLoaderPlugin: vrmModule.VRMLoaderPlugin,
      });
      vrm = loaded.vrm;
      normalizeVRM(vrm, THREE, { targetHeight: 1.62 });
      relaxDefaultPose(vrm, THREE);
      vrm.scene.position.set(0, 0, -0.75);
      scene.add(vrm.scene);
      pedestal.visible = false;
      mixer = new THREE.AnimationMixer(vrm.scene);
      disposeList.push(() => {
        mixer?.stopAllAction();
        disposeVRM(vrm, vrmModule.VRMUtils);
      });
    } catch (error) {
      modelLoadError = String(error?.message || error);
      console.warn("通话舞台加载角色模型失败，保留卧室场景：", error);
    }
  }

  let speaking = false;
  let listening = false;
  let frame = 0;
  let start = performance.now();
  const clock = new THREE.Clock();
  const animate = () => {
    const elapsed = clock.getElapsedTime();
    frame += 1;
    if (mixer) mixer.update(0.016);
    // 灯光轻微呼吸，浮尘缓慢漂移
    const flicker = 1 + Math.sin(elapsed * 3.1) * 0.035 + Math.sin(elapsed * 11.7) * 0.012;
    lampLight.intensity = 14 * flicker;
    dust.rotation.y = elapsed * 0.015;
    const positions = dustGeometry.attributes.position;
    for (let i = 0; i < dustCount; i += 1) {
      positions.setY(i, positions.getY(i) + Math.sin(elapsed * 0.4 + i) * 0.0004);
      if (positions.getY(i) > 2.9) positions.setY(i, 0.15);
    }
    positions.needsUpdate = true;
    // 镜头有一点点呼吸感，避免看起来像静止截图
    camera.position.x = Math.sin(elapsed * 0.22) * 0.035;
    camera.position.y = 1.62 + Math.sin(elapsed * 0.37) * 0.012;
    camera.lookAt(0, 1.02, -0.9);
    // 说话时站台光环更亮；听的时候偏冷
    const targetIntensity = speaking ? 2.6 : listening ? 1.8 : 1.2;
    ringMat.emissiveIntensity += (targetIntensity - ringMat.emissiveIntensity) * 0.12;
    ringMat.opacity = speaking ? 0.72 + Math.sin(elapsed * 6) * 0.12 : 0.55;
    if (vrm && !mixer) {
      vrm.scene.rotation.y = Math.sin(elapsed * 0.4) * 0.03;
    }
    renderer.render(scene, camera);
  };
  renderer.setAnimationLoop(animate);

  const resize = () => {
    const width = container.clientWidth || 1;
    const height = container.clientHeight || 1;
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
  };
  resize();
  const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(resize) : null;
  if (observer) observer.observe(container);
  if (!observer) win.addEventListener?.("resize", resize);

  return {
    dispose() {
      disposed = true;
      renderer.setAnimationLoop(null);
      if (observer) observer.disconnect();
      else win.removeEventListener?.("resize", resize);
      for (const dispose of disposeList) {
        try {
          dispose();
        } catch {
          /* 释放失败不阻断关闭 */
        }
      }
      scene.traverse((node) => {
        node.geometry?.dispose?.();
        const materials = Array.isArray(node.material) ? node.material : [node.material];
        for (const material of materials) {
          if (!material) continue;
          for (const value of Object.values(material)) {
            if (value?.isTexture) value.dispose();
          }
          material.dispose?.();
        }
      });
      renderer.dispose();
      renderer.domElement.remove();
      pedestal.parent?.remove(pedestal);
    },
    setSpeaking(active) {
      speaking = Boolean(active);
    },
    setListening(active) {
      listening = Boolean(active);
    },
    get modelError() {
      return modelLoadError;
    },
  };
}

export function pickCallModel(models) {
  const list = Array.isArray(models) ? models : [];
  return list.find((model) => model?.is_active === 1 || model?.is_active === true) ?? null;
}

export { resolveModelURL };
