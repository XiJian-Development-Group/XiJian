// 隙间 WebUI — VRM 加载、校验、归一化、卸载
//
// three / three-vrm 由调用方注入（stage.js 里动态 import），这样本文件在 node
// 里也能测 resolveModelURL 这类纯逻辑，测试环境不会去碰 WebGL。

const TARGET_HEIGHT = 1.62;

/** 模型记录 → 浏览器能 fetch 的 URL。 */
export function resolveModelURL(model) {
  if (!model || typeof model !== "object") return "";
  const direct = [model.model_url, model.url];
  for (const raw of direct) {
    const value = typeof raw === "string" ? raw.trim() : "";
    if (!value) continue;
    if (/^(https?:)?\/\//i.test(value) || value.startsWith("/") || value.startsWith("./")) {
      return value;
    }
  }
  // Core 通过 /v1/files/<id>/content 提供上传的文件；file_id 优先于服务器本地路径，
  // 后者（如 D:\models\x.vrm）浏览器访问不到。
  if (model.file_id) return `/v1/files/${encodeURIComponent(String(model.file_id))}/content`;
  const path = typeof model.file_path === "string" ? model.file_path.trim() : "";
  if (path && (/^(https?:)?\/\//i.test(path) || path.startsWith("/") || path.startsWith("./"))) {
    return path;
  }
  return "";
}

/** 动作文件地址（.vrma / .glb / .vrm）。 */
export function resolveAssetURL(value) {
  const raw = typeof value === "string" ? value.trim() : "";
  if (!raw) return "";
  if (/^(https?:)?\/\//i.test(raw) || raw.startsWith("/") || raw.startsWith("./")) return raw;
  // 裸文件名或文件 id：都走 Core 的文件内容接口。
  if (/^[A-Za-z0-9_.-]{1,128}$/.test(raw)) return `/v1/files/${encodeURIComponent(raw)}/content`;
  return "";
}

/** 这个 VRM 是不是 1.0。three-vrm 把 0.x 的 metaVersion 记成 "0"。 */
export function vrmSpecVersion(vrm) {
  const meta = vrm?.meta ?? null;
  const raw = meta?.metaVersion ?? meta?.specVersion ?? vrm?.metaVersion ?? "";
  return String(raw ?? "");
}

export function isVRM1(vrm) {
  return vrmSpecVersion(vrm) === "1" || vrmSpecVersion(vrm) === "1.0";
}

/**
 * 把模型缩放到统一身高、脚底对齐 y=0、以胯部为中心水平对齐。
 * 用胯部而不是整体包围盒，是因为部分模型带单侧大配件（机械臂、武器），
 * 按包围盒居中会把身体挤到画面一侧。
 * 返回 {height, scale}，height 是归一化前的原始高度（米）。
 */
export function normalizeVRM(vrm, THREE, { targetHeight = TARGET_HEIGHT } = {}) {
  if (!vrm?.scene || !THREE?.Box3) return { height: 0, scale: 1 };
  const scene = vrm.scene;
  scene.updateMatrixWorld(true);
  const box = new THREE.Box3().setFromObject(scene);
  const size = box.getSize(new THREE.Vector3());
  const height = Number.isFinite(size.y) && size.y > 0 ? size.y : 1;
  const scale = targetHeight / height;
  scene.scale.setScalar(scale);
  scene.updateMatrixWorld(true);

  const fitted = new THREE.Box3().setFromObject(scene);
  const hips = vrm.humanoid?.getNormalizedBoneNode?.("hips")
    ?? vrm.humanoid?.getRawBoneNode?.("hips")
    ?? null;
  if (hips) {
    const hipsPosition = hips.getWorldPosition(new THREE.Vector3());
    scene.position.set(-hipsPosition.x, -fitted.min.y, -hipsPosition.z);
  } else {
    const center = fitted.getCenter(new THREE.Vector3());
    scene.position.set(-center.x, -fitted.min.y, -center.z);
  }
  return { height, scale };
}

/**
 * 模型没有待机动作时的默认姿势：把水平伸展的上臂放下成 A-pose。
 * 只在上臂接近水平（T-pose）时动手，已经 A-pose 或摆好姿势的模型不动。
 * 返回是否真的调整过。
 */
export function relaxDefaultPose(vrm, THREE) {
  const humanoid = vrm?.humanoid;
  if (!humanoid) return false;
  const leftUpper = humanoid.getNormalizedBoneNode?.("leftUpperArm");
  const leftLower = humanoid.getNormalizedBoneNode?.("leftLowerArm");
  const rightUpper = humanoid.getNormalizedBoneNode?.("rightUpperArm");
  const rightLower = humanoid.getNormalizedBoneNode?.("rightLowerArm");
  if (!leftUpper || !leftLower || !rightUpper || !rightLower) return false;

  vrm.scene.updateMatrixWorld(true);
  const vector = new THREE.Vector3();
  vector.subVectors(
    leftLower.getWorldPosition(new THREE.Vector3()),
    leftUpper.getWorldPosition(new THREE.Vector3()),
  );
  const horizontal = Math.abs(vector.x) > Math.abs(vector.y) * 1.8;
  if (!horizontal) return false;

  leftUpper.rotation.z -= 1.05;
  rightUpper.rotation.z += 1.05;
  vrm.scene.updateMatrixWorld(true);
  return true;
}

/**
 * 加载一个 VRM 1.0 文件。
 * 只做加载与校验；归一化和加入场景由调用方负责。
 */
export async function loadVRM({
  url,
  THREE,
  GLTFLoader,
  VRMLoaderPlugin,
  signal = null,
  onProgress = null,
} = {}) {
  if (!url) throw new Error("模型没有可访问的文件地址");
  if (!GLTFLoader || !VRMLoaderPlugin) throw new Error("3D 运行时没有就绪");
  const loader = new GLTFLoader();
  loader.register((parser) => new VRMLoaderPlugin(parser));

  const gltf = await loader.loadAsync(url, (event) => {
    if (!onProgress) return;
    const total = Number(event?.total) || 0;
    const loaded = Number(event?.loaded) || 0;
    onProgress(total > 0 ? loaded / total : null, loaded, total);
  });
  if (signal?.aborted) throw new Error("已取消");

  const vrm = gltf?.userData?.vrm ?? null;
  if (!vrm) throw new Error("这个文件不是 VRM 模型");
  if (!vrm.humanoid) throw new Error("VRM 缺少 humanoid 骨骼");
  if (!isVRM1(vrm)) {
    throw new Error(`只支持 VRM 1.0，收到的是 ${vrmSpecVersion(vrm) || "未知版本"}`);
  }
  return { vrm, gltf };
}

/** 释放一整套 VRM 资源（geometry / material / texture / 骨骼）。 */
export function disposeVRM(vrm, VRMUtils) {
  if (!vrm) return;
  try {
    if (VRMUtils?.deepDispose) VRMUtils.deepDispose(vrm.scene);
    else vrm.scene?.traverse?.((node) => {
      node.geometry?.dispose?.();
      const materials = Array.isArray(node.material) ? node.material : [node.material];
      for (const material of materials) {
        if (!material) continue;
        for (const value of Object.values(material)) {
          if (value && value.isTexture) value.dispose();
        }
        material.dispose?.();
      }
    });
  } catch {
    /* 释放失败不影响换下一个模型 */
  }
  try {
    vrm.scene?.removeFromParent?.();
  } catch {
    /* 已经不在场景里 */
  }
}

/** 模型的表情名列表，供 expression 解析使用。 */
export function expressionNames(vrm) {
  const expressions = vrm?.expressionManager?.expressions;
  if (!Array.isArray(expressions)) return [];
  return expressions
    .map((expression) => expression?.expressionName)
    .filter((name) => typeof name === "string" && name);
}
