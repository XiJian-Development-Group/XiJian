# WebUI 第三方库

固定版本，直接从官方 npm dist 取，不做本地构建。浏览器通过 `index.html` 里的
import map 解析裸模块名（`three`、`three/addons/`、`@pixiv/three-vrm`、
`@pixiv/three-vrm-animation`），因此不需要 Node 工具链。

| 文件 | 包 | 版本 | 来源 | 许可证 |
|---|---|---|---|---|
| `three.module.js`、`three.core.js` | [three](https://www.npmjs.com/package/three) | 0.187.0 | `unpkg.com/three@0.187.0/build/` | MIT（`LICENSE-three.txt`） |
| `addons/loaders/GLTFLoader.js` | three | 0.187.0 | `unpkg.com/three@0.187.0/examples/jsm/loaders/` | MIT（`LICENSE-three.txt`） |
| `addons/utils/BufferGeometryUtils.js`、`addons/utils/SkeletonUtils.js` | three | 0.187.0 | `unpkg.com/three@0.187.0/examples/jsm/utils/` | MIT（`LICENSE-three.txt`） |
| `three-vrm.module.js` | [@pixiv/three-vrm](https://www.npmjs.com/package/@pixiv/three-vrm) | 3.6.1 | `unpkg.com/@pixiv/three-vrm@3.6.1/lib/` | MIT（`LICENSE-three-vrm.txt`） |
| `three-vrm-animation.module.js` | [@pixiv/three-vrm-animation](https://www.npmjs.com/package/@pixiv/three-vrm-animation) | 3.6.1 | `unpkg.com/@pixiv/three-vrm-animation@3.6.1/lib/` | MIT（`LICENSE-three-vrm-animation.txt`） |

说明：

- `three.core.js` 是 0.187.0 的 `three.module.js` 依赖，必须与它放在同一目录。
- `addons/` 保持 npm 包里的相对目录结构，`GLTFLoader.js` 内部的
  `../utils/BufferGeometryUtils.js`、`../utils/SkeletonUtils.js` 才能按原路径解析。
- `three-vrm-animation` 只有播放 `.vrma` 动作时才被动态加载；模型加载本身不依赖它。

升级步骤：把上表里的版本号改掉，从对应版本的 `unpkg` 重新下载同名文件，重新
核对 LICENSE 与 import 依赖，然后在浏览器里跑一次舞台出图与动作播放。
