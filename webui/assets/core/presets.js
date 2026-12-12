// 隙间 WebUI — 预置 AI 服务商的数据整形
//
// 预置表由 Core 的 /v1/xijian/backend-presets 给。这里只负责查找与排序，
// 让设置页和新人引导共用同一份逻辑。

const GROUP_ORDER = ["intl", "cn", "local"];
const CUSTOM_OPTION = { value: "custom", label: "自定义（自己填 Base URL）" };

export function presetByID(presets, id) {
  return (presets ?? []).find((item) => item.id === id) || null;
}

function normalizeBaseURL(url) {
  return String(url || "").trim().replace(/\/+$/, "");
}

export function presetByBaseURL(presets, url) {
  const normalized = normalizeBaseURL(url);
  if (!normalized) return null;
  return (
    (presets ?? []).find((item) => normalizeBaseURL(item.base_url) === normalized) || null
  );
}

/** 按 国际 / 国内 / 本地 三组排序，组内保持后端给的顺序。 */
export function presetGroups(presets) {
  const list = presets ?? [];
  const groups = GROUP_ORDER.map((group) => ({
    group,
    items: list.filter((item) => item.group === group),
  }));
  const rest = list.filter((item) => !GROUP_ORDER.includes(item.group));
  if (rest.length) groups.push({ group: "other", items: rest });
  return groups.filter((entry) => entry.items.length > 0);
}

/** 下拉框选项：三组依次排开，最后加「自定义」。 */
export function presetOptions(presets) {
  const options = [];
  for (const { items } of presetGroups(presets)) {
    for (const preset of items) options.push({ value: preset.id, label: preset.name });
  }
  options.push({ ...CUSTOM_OPTION });
  return options;
}

export const presets = { byID: presetByID, byBaseURL: presetByBaseURL, groups: presetGroups, options: presetOptions };

export default presets;
