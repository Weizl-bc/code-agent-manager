import { Space, Tag, Tooltip, Typography } from 'antd'

import { skillCall, skillToken } from '@/utils/skillToken'
import type { SkillSummary } from '@/types'

const { Text } = Typography

interface Props {
  /** 该实例已挂载的库内 slug (instances.skills) —— 只有挂载过的才在这里出现 */
  mounted: readonly string[]
  /** 技能库清单 (取 kind / description 做悬浮说明); slug 不在库里时按原样显示 */
  library: readonly SkillSummary[]
  /** 当前生效的技能 (由消息开头的令牌解析而来); null = 未选, 按普通消息发送 */
  active: string | null
  onToggle: (slug: string) => void
}

/**
 * 输入框上方的调用技能选择器.
 *
 * **单选**是被测行为逼出来的: 一条消息里出现多个令牌时, CLI 只展开首个, 其余整体成为
 * 首个的参数原文 (PoC v6) —— 多选会让用户以为"一次能调多个", 那是假的。所以这里一次
 * 只亮一个, 想把参数写给谁就点谁; 需要连续调用请分多轮发送。
 *
 * 选中的判定不另存状态, 而是从消息开头解析 (leadingSkillSlug): 用户手敲令牌、删掉令牌
 * 都会即时反映到高亮上, 不存在"UI 说选了 A、实际发出去是 B"的错位。
 */
export default function SkillCommandChips({ mounted, library, active, onToggle }: Props) {
  const bySlug = new Map(library.map((s) => [s.slug, s]))

  if (mounted.length === 0) {
    return (
      <Text type="secondary" style={{ fontSize: 12 }}>
        本实例未挂载技能 —— 到上方「技能挂载」卡片选择后可在此一键调用。
      </Text>
    )
  }

  return (
    <Space direction="vertical" size={4} style={{ width: '100%' }}>
      <Space size={6} wrap>
        <Text type="secondary" style={{ fontSize: 12 }}>
          调用技能 (单选):
        </Text>
        {mounted.map((slug) => {
          const meta = bySlug.get(slug)
          const call = skillCall(slug)
          return (
            <Tooltip
              key={slug}
              title={
                <div style={{ maxWidth: 320 }}>
                  <div>令牌 {skillToken(slug)}</div>
                  <div>
                    {meta ? `${meta.kind} · ${meta.description || '(无描述)'}` : '不在技能库中'}
                  </div>
                  <div>点击后在输入框开头写入该令牌; 再点一次取消</div>
                </div>
              }
            >
              <Tag.CheckableTag
                checked={active === slug}
                onChange={() => onToggle(slug)}
                style={active === slug ? undefined : { border: '1px dashed var(--t-border)' }}
              >
                <Text style={{ fontSize: 12 }} strong={active === slug}>
                  {call}
                </Text>
              </Tag.CheckableTag>
            </Tooltip>
          )
        })}
      </Space>
      <Text type="secondary" style={{ fontSize: 12 }}>
        {active ? (
          <>
            本条消息将调用 <Text code style={{ fontSize: 12 }}>{active}</Text>
            ; 令牌之后的文字是该技能收到的参数原文。
          </>
        ) : (
          '一条消息只展开开头的那个令牌 (其余令牌会变成它的参数原文) —— 需要调用多个技能请分多轮发送。'
        )}
      </Text>
    </Space>
  )
}