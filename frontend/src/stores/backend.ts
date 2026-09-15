/**
 * 后端就绪态 store（Zustand）——**全局唯一的 health 轮询**（验收口径 #4）。
 *
 * 数据流：
 *   AppShell 挂载 → `useBackendStore.getState().start()`（幂等）
 *   → 模块级单例 poller（`createBackendPoller`，全 src 只此一处实例化）
 *   → `pollUntilReady`（500ms ×1.5、封顶 2s、总限 30s、单次 3s —— 复用 R3 参数）
 *   → `store.snapshot`（`PollOutcome` 三态 + attempts）
 *   → 顶栏徽标 / 页面占位区**只消费三态**，绝不各自轮询
 *
 * 竞态要点（R3 交接）：
 * ① 轮询只有一份：本文件模块级单例，页面挂载/卸载不影响它（轮询归属 store，不归属组件）；
 * ② `start()` 幂等 + poller 内部 in-flight 守卫 → StrictMode 双挂载不会产生第二条轮询；
 * ③ 懒加载后每个首屏页都可能早于后端就绪，首帧一律 connecting（不闪错）。
 *
 * 纯逻辑（快照形状、三态投影、轮询器本体）在 `./backend-core.ts`，以便 Node 侧冒烟直载。
 */

import { create } from 'zustand'

import { fetchHealth } from '@/api/health'

import {
  ATTEMPT_TIMEOUT_MS,
  INITIAL_BACKEND_SNAPSHOT,
  POLL_TIMEOUT_MS,
  createBackendPoller,
} from './backend-core.ts'
import type { BackendPoller, BackendSnapshot } from './backend-core.ts'

/** store state 与 actions。 */
export interface BackendStore {
  /** 全局后端状态快照（唯一来源：模块级 poller）。 */
  snapshot: BackendSnapshot
  /** 启动全局轮询（AppShell 挂载时调用一次；幂等，StrictMode 安全）。 */
  start: () => void
  /** 用户点「重试」：中断当前轮并重新轮询。 */
  retry: () => void
}

/** 模块级单例 poller：整个前端只有这一份 health 轮询。 */
let poller: BackendPoller | null = null

/**
 * 懒创建单例，并把它绑定到 store 的 `set`。
 *
 * @param set zustand 的 state 写入函数
 * @returns 单例 poller
 */
function backendPoller(set: (partial: Pick<BackendStore, 'snapshot'>) => void): BackendPoller {
  poller ??= createBackendPoller({
    // 复用 R3 参数：单次 3s、总限 30s（退避 500ms ×1.5 封顶 2s 由 poll.ts 默认值给出）
    attempt: (signal) => fetchHealth({ signal, timeoutMs: ATTEMPT_TIMEOUT_MS }),
    timeoutMs: POLL_TIMEOUT_MS,
    onSnapshot: (snapshot) => {
      set({ snapshot })
    },
  })
  return poller
}

export const useBackendStore = create<BackendStore>()((set) => ({
  snapshot: INITIAL_BACKEND_SNAPSHOT,
  start: () => {
    backendPoller(set).start()
  },
  retry: () => {
    backendPoller(set).retry()
  },
}))
