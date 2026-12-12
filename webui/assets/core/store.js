// 隙间 WebUI — 响应式状态容器
//
// 一个对象 + 一组订阅者。订阅方给一个 selector（state → 值），只有当 selector
// 的结果变化时才触发回调，所以视图不需要自己判断「这次变化跟我有没有关系」。
// 比较是浅比较：基本类型按 Object.is，数组/对象比一层键值。
// 订阅时记一份浅拷贝当基线：之后即使有人原地 push 进同一个数组，也能比出变化。

/** 浅比较：数组比长度与元素，对象比一层键值，其余按 Object.is。 */
export function shallowEqual(left, right) {
  if (Object.is(left, right)) return true;
  if (typeof left !== "object" || typeof right !== "object") return false;
  if (left === null || right === null) return false;
  const leftIsArray = Array.isArray(left);
  if (leftIsArray !== Array.isArray(right)) return false;
  if (leftIsArray) {
    if (left.length !== right.length) return false;
    return left.every((item, index) => Object.is(item, right[index]));
  }
  const leftKeys = Object.keys(left);
  const rightKeys = Object.keys(right);
  if (leftKeys.length !== rightKeys.length) return false;
  return leftKeys.every((key) => Object.is(left[key], right[key]));
}

/** 取一份浅拷贝当比较基线；基本类型原样返回。 */
function snapshot(value) {
  if (Array.isArray(value)) return value.slice();
  if (value && typeof value === "object") return { ...value };
  return value;
}

/**
 * 创建 store。
 * get() 返回内部对象本身（同一引用），所以旧代码读 state.x 依旧成立；
 * 写一律走 set(patch)，由 set 负责通知。
 */
export function createStore(initial = {}) {
  const state = { ...initial };
  const subscriptions = [];
  let paused = 0;
  let queued = false;

  function notify() {
    if (paused > 0) {
      queued = true;
      return;
    }
    for (const subscription of subscriptions.slice()) {
      let value;
      try {
        value = subscription.selector(state);
      } catch (error) {
        console.error("store selector failed", error);
        continue;
      }
      const next = snapshot(value);
      if (subscription.seen && shallowEqual(subscription.last, next)) {
        subscription.last = next;
        continue;
      }
      subscription.seen = true;
      subscription.last = next;
      try {
        subscription.fn(value, state);
      } catch (error) {
        console.error(`store subscriber failed for "${subscription.label}"`, error);
      }
    }
  }

  /** 合并一批修改；没有实际变化的键不触发通知。 */
  function set(patch = {}) {
    let changed = false;
    for (const [key, value] of Object.entries(patch)) {
      if (Object.is(state[key], value)) continue;
      state[key] = value;
      changed = true;
    }
    if (changed) notify();
    return state;
  }

  /**
   * 订阅。selector 省略时订阅整个 state。
   * 订阅时的值就是基线：之后的变化才会触发回调。
   * 返回取消订阅的函数。
   */
  function subscribe(selector, fn, { label = "" } = {}) {
    const readSelector = typeof selector === "function" ? selector : (value) => value;
    const callback = typeof selector === "function" ? fn : selector;
    if (typeof callback !== "function") throw new TypeError("subscribe 需要一个回调函数");
    const subscription = { selector: readSelector, fn: callback, last: undefined, seen: false, label };
    try {
      subscription.last = snapshot(readSelector(state));
      subscription.seen = true;
    } catch (error) {
      console.error("store selector failed while subscribing", error);
    }
    subscriptions.push(subscription);
    return () => {
      const index = subscriptions.indexOf(subscription);
      if (index >= 0) subscriptions.splice(index, 1);
    };
  }

  /** 批量修改期间挂起通知，结束之后统一补一次。 */
  function batch(fn) {
    paused += 1;
    try {
      return fn(state);
    } finally {
      paused -= 1;
      if (paused === 0 && queued) {
        queued = false;
        notify();
      }
    }
  }

  /** 就地改过 state 之后补一次通知：selector 结果没变的订阅者仍然不会触发。 */
  function refresh() {
    notify();
    return state;
  }

  return { get: () => state, set, subscribe, batch, refresh };
}
