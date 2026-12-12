#!/usr/bin/env bash
# build-agent.sh — 构建并签名「隙间 Agent」。
#
# 产物：agent/dist/隙间 Agent.app
# 签名：与 macapp 相同的 ServBay 自签证书（证书指纹固定，授权能跨版本保留）。
#
# 用法
#   ./build-agent.sh              # release，自动签名
#   ./build-agent.sh --skip-sign  # 只构建
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${HERE}"

SKIP_SIGN=0
for arg in "$@"; do
    case "${arg}" in
        --skip-sign) SKIP_SIGN=1 ;;
        *) echo "未知参数：${arg}" >&2; exit 1 ;;
    esac
done

echo "==> 编译（release）"
swift build -c release

APP="${HERE}/dist/隙间 Agent.app"
BIN=".build/release/XiJianAgent"

if [[ ! -x "${BIN}" ]]; then
    echo "ERROR: 找不到构建产物 ${BIN}" >&2
    exit 1
fi

echo "==> 组装 .app"
rm -rf "${APP}"
mkdir -p "${APP}/Contents/MacOS" "${APP}/Contents/Resources"
cp "${BIN}" "${APP}/Contents/MacOS/XiJianAgent"
cp "${HERE}/Info.plist" "${APP}/Contents/Info.plist"

# 版本号只认 Config/Config.json，避免 Info.plist 与构建版本各写各的。
VERSION="$(/usr/bin/python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["Version"]["CoreApi"].lstrip("v"))' "${HERE}/../Config/Config.json")"
if [[ -z "${VERSION}" ]]; then
    echo "ERROR: 无法从 Config/Config.json 读取 Version.CoreApi" >&2
    exit 1
fi
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString ${VERSION}" "${APP}/Contents/Info.plist" 2>/dev/null \
    || /usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string ${VERSION}" "${APP}/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion ${VERSION}" "${APP}/Contents/Info.plist" 2>/dev/null \
    || /usr/libexec/PlistBuddy -c "Add :CFBundleVersion string ${VERSION}" "${APP}/Contents/Info.plist"
echo "==> 版本 ${VERSION}"

if [[ "${SKIP_SIGN}" -eq 1 ]]; then
    echo "==> 跳过签名"
    echo "产物：${APP}"
    exit 0
fi

# 解析签名身份：钥匙串里同时有 Skyc8266 与 skyc8266，必须用指纹。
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
    echo "ERROR: 钥匙串里找不到签名身份「${REQUESTED}」。" >&2
    echo "可用身份：" >&2
    security find-identity -v -p codesigning >&2 || true
    exit 1
fi

echo "==> 签名（${REQUESTED} / ${HASH}）"
REQ="=designated => certificate leaf = H\"${HASH}\""

# 先签内层二进制，再签外层 bundle。
codesign --force --options runtime --timestamp=none \
    --sign "${HASH}" --requirements "${REQ}" \
    "${APP}/Contents/MacOS/XiJianAgent"
codesign --force --options runtime --timestamp=none \
    --sign "${HASH}" --requirements "${REQ}" \
    "${APP}"

echo "==> 验证"
codesign --verify --strict --verbose=2 "${APP}"
echo "==> 完成：${APP}"
