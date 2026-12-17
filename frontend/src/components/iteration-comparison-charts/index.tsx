import { Col, Empty, Row, Typography } from 'antd'
import { useMemo } from 'react'
import {
  CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ReferenceLine,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts'

import type { VersionMetrics } from '@/types'
import { formatCost, formatDuration, formatTokens } from '@/utils/format'

const AXIS_TICK = { fill: 'var(--t-dim)', fontSize: 11 }
const AXIS_LINE = { stroke: 'var(--t-border2)' }
const GRID = 'var(--t-border)'
const TOOLTIP_STYLE = {
  background: 'var(--t-panel)',
  border: '1px solid var(--t-border2)',
  borderRadius: 8,
  fontSize: 12,
}
const PALETTE = [
  'var(--t-palette-1)', 'var(--t-palette-2)', 'var(--t-palette-3)', 'var(--t-palette-4)',
  'var(--t-palette-5)', 'var(--t-palette-6)', 'var(--t-palette-7)', 'var(--t-palette-8)',
]

interface Point {
  name: string
  runCount: number
  succeeded: number
  successRate: number | null
  avgDurationMs: number | null
  totalTokens: number
  avgCost: number | null
}

type MetricKey = 'successRate' | 'avgDurationMs' | 'totalTokens' | 'avgCost'

const METRICS: { key: MetricKey; label: string; color: string; fmt: (v: number) => string }[] = [
  { key: 'successRate', label: '成功率', color: 'var(--t-green)', fmt: (v) => `${v.toFixed(0)}%` },
  { key: 'avgDurationMs', label: '平均耗时', color: 'var(--t-amber)', fmt: formatDuration },
  { key: 'totalTokens', label: '总 Token', color: 'var(--t-cyan)', fmt: formatTokens },
  { key: 'avgCost', label: '平均费用', color: 'var(--t-violet)', fmt: formatCost },
]

function ChartCard({ title, children, height }: { title: string; children: React.ReactNode; height: number }) {
  return (
    <div className="app-surface" style={{ padding: '10px 12px 4px' }}>
      <Typography.Text style={{ fontSize: 12, color: 'var(--t-muted)' }}>{title}</Typography.Text>
      <div style={{ height }}>{children}</div>
    </div>
  )
}

interface TooltipPayloadItem {
  dataKey?: string | number
  value?: number | string | null
}

/** 四个指标单位不同, 共用 Y 轴时按首个有效值归一化为指数 (100 = 基线); tooltip 展示原始值. */
function CombinedTrendTooltip({
  active, label, payload, points,
}: {
  active?: boolean
  label?: string | number
  payload?: TooltipPayloadItem[]
  points: Point[]
}) {
  if (!active || !payload?.length) return null
  const point = points.find((p) => p.name === label)
  return (
    <div style={{ ...TOOLTIP_STYLE, padding: '8px 10px', minWidth: 180 }}>
      <div style={{ color: 'var(--t-fg)', marginBottom: 4 }}>{label}</div>
      {METRICS.map((m) => {
        const raw = point?.[m.key]
        const idx = payload.find((p) => p.dataKey === m.key)?.value
        return (
          <div key={m.key} style={{ display: 'flex', alignItems: 'center', gap: 6, color: 'var(--t-muted)' }}>
            <span style={{ width: 7, height: 7, borderRadius: '50%', background: m.color, flex: 'none' }} />
            <span>{m.label}</span>
            <span style={{ marginLeft: 'auto', fontVariantNumeric: 'tabular-nums', color: 'var(--t-fg)' }}>
              {raw == null ? '-' : m.fmt(raw)}
              {idx != null && <span style={{ color: 'var(--t-dim)' }}> · {Number(idx).toFixed(0)}</span>}
            </span>
          </div>
        )
      })}
    </div>
  )
}

function SharePie({
  title, data, formatter,
}: {
  title: string
  data: { name: string; value: number }[]
  formatter: (v: number) => string
}) {
  const total = data.reduce((sum, d) => sum + d.value, 0)
  return (
    <ChartCard title={title} height={170}>
      <ResponsiveContainer width="100%" height="100%">
        <PieChart>
          <Pie
            data={data} dataKey="value" nameKey="name" cx="36%" cy="50%"
            innerRadius={40} outerRadius={62} paddingAngle={2} stroke="none"
          >
            {data.map((d, i) => <Cell key={d.name} fill={PALETTE[i % PALETTE.length]} />)}
          </Pie>
          <Tooltip
            contentStyle={TOOLTIP_STYLE} labelStyle={{ color: 'var(--t-fg)' }}
            formatter={(value) => [formatter(Number(value)), title]}
          />
          <Legend
            layout="vertical" align="right" verticalAlign="middle" iconSize={8}
            formatter={(name) => {
              const item = data.find((d) => d.name === name)
              const pct = total > 0 ? (((item?.value ?? 0) / total) * 100).toFixed(0) : '0'
              return <span style={{ color: 'var(--t-dim)', fontSize: 11 }}>{name} · {pct}%</span>
            }}
          />
        </PieChart>
      </ResponsiveContainer>
    </ChartCard>
  )
}

/** 版本对比图表: 四项指标归一化趋势 (单图多线) + 总 Token / 成功数占比. */
export default function IterationComparisonCharts({ versions }: { versions: VersionMetrics[] }) {
  const points = useMemo<Point[]>(
    () => [...versions]
      .filter((v) => v.version != null)
      .sort((a, b) => (a.version ?? 0) - (b.version ?? 0))
      .map((v) => ({
        name: `v${v.version}`,
        runCount: v.run_count,
        succeeded: v.succeeded_count,
        successRate: v.success_rate == null ? null : Number((v.success_rate * 100).toFixed(1)),
        avgDurationMs: v.avg_duration_ms,
        totalTokens: v.total_tokens,
        avgCost: v.avg_cost_usd,
      })),
    [versions],
  )

  // 每个指标取首个非空非零值作基线, 避免单个指标缺失拉平整张图
  const chartData = useMemo(() => {
    const baselines = Object.fromEntries(
      METRICS.map((m) => {
        const base = points.map((p) => p[m.key]).find((v) => v != null && v !== 0)
        return [m.key, base ?? null]
      }),
    ) as Record<MetricKey, number | null>
    return points.map((p) => {
      const row: Record<string, number | string | null> = { name: p.name }
      for (const m of METRICS) {
        const base = baselines[m.key]
        const v = p[m.key]
        row[m.key] = base != null && v != null ? Number(((v / base) * 100).toFixed(1)) : null
      }
      return row
    })
  }, [points])

  if (points.length === 0 || !points.some((p) => p.runCount > 0)) {
    return <Empty description="当前测试集还没有运行数据" />
  }

  const tokenShare = points
    .filter((p) => p.totalTokens > 0)
    .map((p) => ({ name: p.name, value: p.totalTokens }))
  const succeeded = points.reduce((sum, p) => sum + p.succeeded, 0)
  const failed = points.reduce((sum, p) => sum + Math.max(p.runCount - p.succeeded, 0), 0)
  const outcomeShare = [
    ...(succeeded > 0 ? [{ name: '成功', value: succeeded }] : []),
    ...(failed > 0 ? [{ name: '未成功', value: failed }] : []),
  ]

  return (
    <div style={{ marginBottom: 16 }}>
      <Typography.Title level={5} style={{ marginTop: 0 }}>
        指标趋势
        <Typography.Text type="secondary" style={{ fontSize: 12, fontWeight: 400, marginLeft: 8 }}>
          各指标以首个有效版本为 100 归一化，悬停查看原始值
        </Typography.Text>
      </Typography.Title>
      <ChartCard title="版本趋势（指数）" height={260}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={chartData} margin={{ top: 10, right: 16, bottom: 0, left: 0 }}>
            <CartesianGrid stroke={GRID} vertical={false} />
            <XAxis dataKey="name" tick={AXIS_TICK} axisLine={AXIS_LINE} tickLine={false} />
            <YAxis tick={AXIS_TICK} axisLine={AXIS_LINE} tickLine={false} width={48}
              tickFormatter={(v: number) => `${v}`} />
            <ReferenceLine y={100} stroke="var(--t-border2)" strokeDasharray="4 4" />
            <Tooltip
              content={<CombinedTrendTooltip points={points} />}
              labelStyle={{ color: 'var(--t-fg)' }}
            />
            <Legend iconType="plainline" wrapperStyle={{ fontSize: 11, color: 'var(--t-dim)' }} />
            {METRICS.map((m) => (
              <Line
                key={m.key} type="monotone" dataKey={m.key} name={m.label}
                stroke={m.color} strokeWidth={2} dot={{ r: 3, fill: m.color, strokeWidth: 0 }}
                activeDot={{ r: 4 }} connectNulls={false}
              />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </ChartCard>
      <Typography.Title level={5} style={{ marginTop: 16 }}>占比分布</Typography.Title>
      <Row gutter={[12, 12]}>
        <Col xs={24} xl={12}>
          <SharePie title="总 Token 占比" data={tokenShare} formatter={(v) => formatTokens(v)} />
        </Col>
        <Col xs={24} xl={12}>
          <SharePie title="成功 / 未成功占比" data={outcomeShare} formatter={(v) => `${v} 条`} />
        </Col>
      </Row>
    </div>
  )
}
