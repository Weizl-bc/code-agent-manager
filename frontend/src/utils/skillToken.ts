/**
 * 技能调用令牌 —— 与后端 `app/services/plugin_renderer.py` 的同一套约定:
 * 插件名 cam-managed → 库内 slug 在 CLI 侧的令牌是 `cam-managed:<slug>`.
 *
 * 裸名 `/ <slug>` 也能调用 (PoC v2/v3/v6 实测), 但限定名是无歧义的正式形式,
 * 系统对外统一展示限定名。后端改名时这里的 PLUGIN_NAME 要跟着改。
 */
export const PLUGIN_NAME = 'cam-managed'
export const TOKEN_PREFIX = `${PLUGIN_NAME}:`

/** 库内 slug → 该 skill 在 CLI 侧的调用令牌 (与后端 plugin_renderer.skill_token 同形态) */
export function skillToken(slug: string): string {
  return `${TOKEN_PREFIX}${slug}`
}

/** 库内 slug → 写进消息里的调用语法 —— 令牌前加斜杠, 也就是用户实际敲的那个 */
export function skillCall(slug: string): string {
  return `/${skillToken(slug)}`
}

/**
 * 消息开头的调用令牌 → 库内 slug; 开头不是令牌、或该 slug 不在 `mounted` 里则返回 null.
 *
 * 只看开头是有依据的: PoC v6 实测一条消息里出现多个令牌时, CLI 只展开**首个**,
 * 其余整体成为首个的"参数原文"。所以"这条消息调哪个技能"由开头那个令牌唯一决定 ——
 * 输入框据此做成单选。
 */
export function leadingSkillSlug(text: string, mounted: readonly string[]): string | null {
  const m = /^\/\S+/.exec(text.trimStart())
  if (!m) return null
  const token = m[0].slice(1)
  const slug = token.startsWith(TOKEN_PREFIX) ? token.slice(TOKEN_PREFIX.length) : token
  return mounted.includes(slug) ? slug : null
}

/** 开头的调用令牌 (含其后的空白) 的匹配式 —— 只在确认它是已挂载技能后才用来改写 */
const LEADING_TOKEN = /^\/\S+\s*/

/**
 * 切换消息开头的调用令牌, 其余部分 (参数原文) 原样保留.
 *
 * 三种情形都是"以开头令牌为准"的诚实改写:
 * · 点的是当前那个 → 去掉令牌, 其余留作普通消息;
 * · 点的是另一个 → 只换令牌, 已有的参数原文跟着走 (参数属于这次调用, 不该丢);
 * · 开头不是已挂载技能 (如用户自己敲了 `/help`) → 令牌插到最前, 原内容整体作为参数原文。
 */
export function toggleSkillToken(
  draft: string,
  slug: string,
  mounted: readonly string[],
): string {
  const current = leadingSkillSlug(draft, mounted)
  if (current === slug) return draft.replace(LEADING_TOKEN, '')
  if (current !== null) return draft.replace(LEADING_TOKEN, `${skillCall(slug)} `)
  return `${skillCall(slug)} ${draft.replace(/^\s+/, '')}`
}