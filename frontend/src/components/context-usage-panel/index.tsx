import {
  Alert,
  Button,
  Descriptions,
  Empty,
  Segmented,
  Skeleton,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import { ReloadOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { useState } from 'react'

import { useContextUsage } from '@/hooks/useContextUsage'
import type {
  ContextCategoryKind,
  ContextDetail,
  ContextUsage,
  ContextUsageCategory,
} from '@/types'
import { formatTime, formatTokens } from '@/utils/format'

const { Text } = Typography

/** CLI 上报的分类名是英文, 已知项翻成中文, 未知项原样展示 */
const CATEGORY_LABEL: Record<string, string> = {
  'System prompt': '系统提示',
  'System tools': '系统工具',
  'MCP tools': 'MCP 工具',
  'Memory files': '记忆文件',
  Skills: '技能',
  Messages: '对话消息',
  'Free space': '剩余空间',
  'Autocompact buffer': '压缩预留',
}

const KIND_LABEL: Record<string, string> = {
  used: '已占用',
  free: '剩余',
  buffer: '压缩预留',
  deferred: '窗口外',
}

const KIND_COLOR: Record<string, string> = {
  used: 'blue',
  free: 'default',
  buffer: 'orange',
  deferred: 'purple',
}

/** CLI 的 color 字段是主题 token 名; 未知 token 用回退色板 */
const TOKEN_COLORS: Record<string, string> = {
  claude: '#d97757',
  promptBorder: '#8c8c8c',
  inactive: '#bfbfbf',
  warning: '#faad14',
  success: '#52c41a',
  error: '#ff4d4f',
  text: '#595959',
}
const FALLBACK_COLORS = ['#1677ff', '#13c2c2', '#722ed1', '#eb2f96', '#fa8c16']

function categoryLabel(name: string): string {
  return CATEGORY_LABEL[name] ?? name
}

function categoryColor(category: ContextUsageCategory, index: number): string {
  if (category.color && TOKEN_COLORS[category.color]) return TOKEN_COLORS[category.color]
  return FALLBACK_COLORS[index % FALLBACK_COLORS.length]
}

function percent(value: number): string {
  return `${value.toFixed(1)}%`
}

function kindTag(kind: ContextCategoryKind | string | null) {
  if (!kind) return null
  return (
    <Tag color={KIND_COLOR[kind] ?? 'default'} style={{ marginInlineEnd: 0 }}>
      {KIND_LABEL[kind] ?? kind}
    </Tag>
  )
}

function UsageBreakdown({ data }: { data: ContextUsage }) {
  const breakdown = data.message_breakdown
  const breakdownItems = breakdown
    ? [
        { key: 'user', label: '用户消息', value: breakdown.user_message_tokens },
        { key: 'assistant', label: '助手消息', value: breakdown.assistant_message_tokens },
        { key: 'tool_call', label: '工具调用', value: breakdown.tool_call_tokens },
        { key: 'tool_result', label: '工具结果', value: breakdown.tool_result_tokens },
        { key: 'attachment', label: '附件', value: breakdown.attachment_tokens },
        { key: 'redirected', label: '重定向上下文', value: breakdown.redirected_context_tokens },
        { key: 'unattributed', label: '未归因', value: breakdown.unattributed_tokens },
      ].filter((item) => item.value > 0)
    : []

  const hasSkills = Boolean(data.skills || data.slash_commands)
  const hasTools = data.mcp_tools.length > 0 || data.agents.length > 0

  if (!breakdownItems.length && !data.memory_files.length && !hasSkills && !hasTools) {
    return <Empty description="CLI 未上报更多明细" style={{ padding: 16 }} />
  }

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      {breakdownItems.length > 0 && (
        <div>
          <Text strong>消息构成</Text>
          <Descriptions
            size="small"
            column={{ xs: 1, sm: 2, lg: 4 }}
            style={{ marginTop: 8 }}
            items={breakdownItems.map((item) => ({
              key: item.key,
              label: item.label,
              children: formatTokens(item.value),
            }))}
          />
        </div>
      )}

      {data.memory_files.length > 0 && (
        <div>
          <Text strong>记忆文件</Text>
          <Space direction="vertical" size={4} style={{ width: '100%', marginTop: 8 }}>
            {data.memory_files.map((file) => (
              <div key={file.path} style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                <Text code style={{ fontSize: 12, wordBreak: 'break-all' }}>
                  {file.path}
                </Text>
                {file.type && <Tag style={{ marginInlineEnd: 0 }}>{file.type}</Tag>}
                <Text type="secondary" style={{ marginLeft: 'auto', fontSize: 12 }}>
                  {formatTokens(file.tokens)}
                </Text>
              </div>
            ))}
          </Space>
        </div>
      )}

      {hasSkills && (
        <div>
          <Text strong>技能与命令</Text>
          <Descriptions
            size="small"
            column={{ xs: 1, sm: 2, lg: 3 }}
            style={{ marginTop: 8 }}
            items={[
              ...(data.skills
                ? [
                    {
                      key: 'skills',
                      label: '技能',
                      children: `${data.skills.included_skills}/${data.skills.total_skills} 个 · ${formatTokens(data.skills.tokens)}`,
                    },
                  ]
                : []),
              ...(data.slash_commands
                ? [
                    {
                      key: 'commands',
                      label: '斜杠命令',
                      children: `${data.slash_commands.included_commands}/${data.slash_commands.total_commands} 个 · ${formatTokens(data.slash_commands.tokens)}`,
                    },
                  ]
                : []),
            ]}
          />
          {data.skills && data.skills.skill_frontmatter.length > 0 && (
            <Space wrap size={[6, 6]} style={{ marginTop: 8 }}>
              {data.skills.skill_frontmatter.map((skill) => (
                <Tooltip
                  key={skill.name}
                  title={`${skill.source ?? '未知来源'} · ${formatTokens(skill.tokens)}`}
                >
                  <Tag style={{ marginInlineEnd: 0 }}>
                    {skill.name} · {formatTokens(skill.tokens)}
                  </Tag>
                </Tooltip>
              ))}
            </Space>
          )}
        </div>
      )}

      {hasTools && (
        <Descriptions
          size="small"
          column={{ xs: 1, sm: 2, lg: 3 }}
          items={[
            { key: 'mcp', label: 'MCP 工具', children: `${data.mcp_tools.length} 个` },
            {
              key: 'agents',
              label: 'Agents',
              children: data.agents.length
                ? data.agents
                    .map((agent) => String(agent.name ?? agent.agentType ?? '?'))
                    .join(', ')
                : '0 个',
            },
          ]}
        />
      )}
    </Space>
  )
}

interface Props {
  instanceId: string
  /** 实例是否可通信; 停止/崩溃时置 false, 不发查询 */
  enabled?: boolean
}

/**
 * 上下文占用面板 — CLI get_context_usage 的可视化.
 *
 * Tab 首次激活时才挂载 (antd Tabs 懒渲染), 因此挂载即查询一次; 之后由刷新按钮/
 * 切换明细级别触发, 不做定时轮询 (每次查询都是一条 control_request)。
 */
export default function ContextUsagePanel({ instanceId, enabled = true }: Props) {
  const [detail, setDetail] = useState<ContextDetail>('summary')
  const { data, loading, error, refresh } = useContextUsage(instanceId, enabled, detail)

  if (!enabled) {
    return <Empty description="实例未在运行, 无法查询上下文占用" style={{ padding: 32 }} />
  }

  const columns: ColumnsType<ContextUsageCategory> = [
    {
      title: '分类',
      dataIndex: 'name',
      render: (_: string, record, index) => (
        <Space size={6}>
          <span
            style={{
              display: 'inline-block',
              width: 10,
              height: 10,
              borderRadius: 2,
              background: categoryColor(record, index),
              opacity: record.kind === 'free' ? 0.35 : 1,
            }}
          />
          <Text>{categoryLabel(record.name)}</Text>
          {record.is_deferred && <Tag style={{ marginInlineEnd: 0 }}>延迟加载</Tag>}
        </Space>
      ),
    },
    {
      title: 'Token',
      dataIndex: 'tokens',
      width: 120,
      align: 'right',
      render: (tokens: number) => formatTokens(tokens),
    },
    {
      title: '窗口占比',
      dataIndex: 'percentage',
      width: 110,
      align: 'right',
      render: (value: number) => percent(value),
    },
    {
      title: '类型',
      dataIndex: 'kind',
      width: 110,
      render: (kind: ContextCategoryKind | null) => kindTag(kind) ?? '-',
    },
  ]

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', alignItems: 'center' }}>
        <Space wrap size={8}>
          <Text strong style={{ fontSize: 16 }}>
            上下文窗口
          </Text>
          {data?.model && <Tag color="blue">{data.model}</Tag>}
          {data?.is_auto_compact_enabled != null && (
            <Tag color={data.is_auto_compact_enabled ? 'green' : 'default'}>
              自动压缩{data.is_auto_compact_enabled ? '开启' : '关闭'}
            </Tag>
          )}
        </Space>
        <Space size={8} style={{ marginLeft: 'auto' }}>
          <Segmented
            size="small"
            value={detail}
            options={[
              { label: '概要', value: 'summary' },
              { label: '完整', value: 'full' },
            ]}
            onChange={(value) => setDetail(value as ContextDetail)}
          />
          <Button
            size="small"
            icon={<ReloadOutlined />}
            loading={loading}
            onClick={() => void refresh()}
          >
            刷新
          </Button>
        </Space>
      </div>

      {error && (
        <Alert
          type="error"
          showIcon
          message="获取上下文用量失败"
          description={error}
          action={
            <Button size="small" onClick={() => void refresh()}>
              重试
            </Button>
          }
        />
      )}

      {!data ? (
        loading ? (
          <Skeleton active paragraph={{ rows: 6 }} />
        ) : (
          !error && <Empty description="暂无上下文数据" style={{ padding: 32 }} />
        )
      ) : (
        <>
          <Descriptions
            size="small"
            column={{ xs: 1, sm: 2, lg: 4 }}
            items={[
              {
                key: 'used',
                label: '已占用',
                children: (
                  <Text strong>
                    {formatTokens(data.total_tokens)} ({percent(data.percentage)})
                  </Text>
                ),
              },
              {
                key: 'max',
                label: '窗口上限',
                children: data.max_tokens == null ? '-' : formatTokens(data.max_tokens),
              },
              {
                key: 'threshold',
                label: '自动压缩阈值',
                children:
                  data.auto_compact_threshold == null
                    ? '-'
                    : formatTokens(data.auto_compact_threshold),
              },
              {
                key: 'fetched',
                label: '查询时间',
                children: formatTime(data.fetched_at),
              },
            ]}
          />

          {detail === 'full' && (
            <Text type="secondary" style={{ fontSize: 12 }}>
              完整明细由 CLI 的 full 模式计算，已占用可能小于概要视图（部分系统工具不计入）。
            </Text>
          )}

          <div
            style={{
              display: 'flex',
              height: 24,
              borderRadius: 6,
              overflow: 'hidden',
              border: '1px solid var(--t-border)',
              background: 'var(--t-panel2)',
            }}
          >
            {data.categories.map((category, index) => (
              <Tooltip
                key={`${category.name}-${index}`}
                title={`${categoryLabel(category.name)}: ${formatTokens(category.tokens)} (${percent(category.percentage)})`}
              >
                <div
                  style={{
                    width: `${category.percentage}%`,
                    minWidth: category.tokens > 0 ? 2 : 0,
                    background: categoryColor(category, index),
                    opacity:
                      category.kind === 'free' ? 0.18 : category.kind === 'buffer' ? 0.45 : 0.9,
                  }}
                />
              </Tooltip>
            ))}
          </div>

          <Table<ContextUsageCategory>
            size="small"
            rowKey={(record) => `${record.name}-${record.kind ?? 'none'}`}
            dataSource={data.categories}
            columns={columns}
            pagination={false}
          />

          {loading && data.detail !== detail && (
            <Text type="secondary" style={{ fontSize: 12 }}>
              正在获取{detail === 'full' ? '完整' : '概要'}明细…
            </Text>
          )}

          {detail === 'full' && <UsageBreakdown data={data} />}
        </>
      )}
    </Space>
  )
}
