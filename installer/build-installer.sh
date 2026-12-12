#!/usr/bin/env bash
# build-installer.sh — 构建「隙间安装器」，并把 Core、Agent、快捷入口打进 payload。
#
# 产物：installer/dist/隙间安装器.app
# 签名：构建期完成（Core 内每个 Mach-O、Agent、快捷入口、安装器本体）。
#
# 用法
#   ./build-installer.sh                 # 全量：冻结 Core → 组装 → 签名
#   CORE_DIST=/path ./build-installer.sh # 复用已有的 Core 冻结产物
#   SKIP_SIGN=1 ./build-installer.sh     # 只组装（本机自测用）
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${HERE}/.." && pwd)"
cd "${HERE}"

VERSION="$(python3 - <<'PY'
import re, pathlib
text = pathlib.Path("../core/xijian_api/_version.py").read_text(encoding="utf-8")
match = re.search(r"CORE_VERSION\s*=\s*'v?([^']+)'", text)
print(match.group(1) if match else "0.0.0")
PY
)"
echo "==> 版本 ${VERSION}"

BUILD="${HERE}/build"
PAYLOAD="${BUILD}/Payload"
APP="${HERE}/dist/隙间安装器.app"
rm -rf "${BUILD}" "${APP}"
mkdir -p "${PAYLOAD}/core" "${PAYLOAD}/agent" "${PAYLOAD}/launcher" "${PAYLOAD}/bin"

echo "==> Core 冻结产物"
if [[ -n "${CORE_DIST:-}" ]]; then
    CORE_SRC="${CORE_DIST}"
else
    CORE_SRC="${BUILD}/core-dist"
    ( cd "${ROOT}/core" && "${ROOT}/.venv-rebuild/bin/python" -m PyInstaller --noconfirm \
        --distpath "${CORE_SRC}" --workpath "${BUILD}/core-work" scripts/xijian-api.spec > "${BUILD}/core-build.log" 2>&1 )
fi
cp -R "${CORE_SRC}/xijian-api/." "${PAYLOAD}/core/"
# WebUI 不在冻结产物里，单独带上。
cp -R "${ROOT}/webui" "${PAYLOAD}/core/webui"
# 版本文件：安装器的 status 读它，避免运行 payload 里的二进制污染签名。
printf '%s\n' "${VERSION}" > "${PAYLOAD}/core/VERSION"

echo "==> Agent"
if [[ ! -d "${ROOT}/agent/dist/隙间 Agent.app" ]]; then
    ( cd "${ROOT}/agent" && ./build-agent.sh )
fi
cp -R "${ROOT}/agent/dist/隙间 Agent.app" "${PAYLOAD}/agent/"

echo "==> 编译安装器与快捷入口（release）"
swift build -c release

LAUNCHER="${BUILD}/隙间.app"
mkdir -p "${LAUNCHER}/Contents/MacOS" "${LAUNCHER}/Contents/Resources"
cp "${HERE}/.build/release/XiJianLauncher" "${LAUNCHER}/Contents/MacOS/XiJianLauncher"
sed "s/__VERSION__/${VERSION}/g" "${HERE}/Launcher-Info.plist" > "${LAUNCHER}/Contents/Info.plist"
cp -R "${LAUNCHER}" "${PAYLOAD}/launcher/隙间.app"

cat > "${PAYLOAD}/bin/xijian" <<'SHIM'
#!/bin/sh
# 安装时由安装器替换为指向 Core 的真实入口。
echo "隙间还没有安装，先运行安装器。" >&2
exit 1
SHIM
chmod +x "${PAYLOAD}/bin/xijian"

# ---- 签名 ----
if [[ "${SKIP_SIGN:-0}" -eq 1 ]]; then
    echo "==> 跳过签名"
else
    REQUESTED="${XIJIAN_SIGN_IDENTITY:-Skyc8266}"
    HASH=""
    while IFS= read -r line; do
        [[ "${line}" =~ ^[[:space:]]*[0-9]+\)[[:space:]]+([0-9A-F]{40})[[:space:]]+\"(.*)\" ]] || continue
        if [[ "${BASH_REMATCH[2]}" == "${REQUESTED}" ]]; then
            HASH="${BASH_REMATCH[1]}"
            break
        fi
    done < <(security find-identity -v -p codesigning 2>/dev/null || true)
    if [[ -z "${HASH}" ]]; then
        echo "ERROR: 钥匙串里找不到签名身份「${REQUESTED}」" >&2
        exit 1
    fi
    echo "==> 签名（${REQUESTED} / ${HASH}）"
    REQ="=designated => certificate leaf = H\"${HASH}\""

    sign_plain() {
        codesign --force --timestamp=none --sign "${HASH}" --requirements "${REQ}" "$1"
    }
    sign_runtime() {
        codesign --force --options runtime --timestamp=none --sign "${HASH}" --requirements "${REQ}" "$1"
    }

    # Core 里的 .so / .dylib / 主程序：从最深的开始签。
    echo "    Core 内层二进制"
    find "${PAYLOAD}/core" -type f -print0 \
        | xargs -0 file \
        | grep -E 'Mach-O' \
        | cut -d: -f1 \
        | awk -F/ '{print NF"\t"$0}' \
        | sort -rn \
        | cut -f2- \
        | while IFS= read -r binary; do
            # Core 用普通签名：开启 hardened runtime 后，PyInstaller 自带的
            # Python.framework 与主程序会因 Team ID 不同被库校验拒绝加载。
            sign_plain "${binary}"
        done

    echo "    Agent"
    sign_runtime "${PAYLOAD}/agent/隙间 Agent.app/Contents/MacOS/XiJianAgent"
    sign_runtime "${PAYLOAD}/agent/隙间 Agent.app"

    echo "    快捷入口"
    sign_runtime "${PAYLOAD}/launcher/隙间.app/Contents/MacOS/XiJianLauncher"
    sign_runtime "${PAYLOAD}/launcher/隙间.app"

    echo "    安装器"
    mkdir -p "${APP}/Contents/MacOS" "${APP}/Contents/Resources"
    cp "${HERE}/.build/release/XiJianInstaller" "${APP}/Contents/MacOS/XiJianInstaller"
    sed "s/__VERSION__/${VERSION}/g" "${HERE}/Info.plist" > "${APP}/Contents/Info.plist"
    cp -R "${PAYLOAD}" "${APP}/Contents/Resources/Payload"
    sign_runtime "${APP}/Contents/MacOS/XiJianInstaller"
    sign_runtime "${APP}"

    echo "==> 验证"
    codesign --verify --deep --strict --verbose=2 "${APP}" 2>&1 | tail -2
    codesign --verify --strict --verbose=2 "${PAYLOAD}/agent/隙间 Agent.app" 2>&1 | tail -1
    codesign --verify --strict --verbose=2 "${PAYLOAD}/launcher/隙间.app" 2>&1 | tail -1
    codesign -dv --verbose=4 "${PAYLOAD}/core/xijian-api" 2>&1 | grep -E 'Authority|Signature' | head -3
    echo "签名指纹：${HASH}"
fi

if [[ ! -d "${APP}" ]]; then
    # SKIP_SIGN 时也要产出可运行的 .app（未签名）。
    mkdir -p "${APP}/Contents/MacOS" "${APP}/Contents/Resources"
    cp "${HERE}/.build/release/XiJianInstaller" "${APP}/Contents/MacOS/XiJianInstaller"
    sed "s/__VERSION__/${VERSION}/g" "${HERE}/Info.plist" > "${APP}/Contents/Info.plist"
    cp -R "${PAYLOAD}" "${APP}/Contents/Resources/Payload"
fi

echo "==> 完成：${APP}"
du -sh "${APP}"
