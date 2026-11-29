import type { ApprovalQuestion, ApprovalRecord, QuestionOption } from '@/types'

/**
 * AskUserQuestion 的审批适配层。
 *
 * CLI 在 plan 模式等场景下用 AskUserQuestion 向用户提问, 但它同样走 can_use_tool
 * 审批通道 (载荷: `{questions: [{question, header, options, multiSelect}]}`),
 * 所以后端不需要特判 —— 问题与答案都在入参/回包里, 由前端把「允许/拒绝」换成作答 UI。
 */

/** 审批项是否为问询类 (AskUserQuestion 可能带 mcp 前缀, 用包含判断) */
export function isQuestionApproval(approval: ApprovalRecord): boolean {
  return approval.tool_name.includes('AskUserQuestion')
}

function toOption(raw: unknown): QuestionOption | null {
  if (typeof raw !== 'object' || raw === null) return null
  const o = raw as Record<string, unknown>
  if (typeof o.label !== 'string' || o.label === '') return null
  return {
    label: o.label,
    description: typeof o.description === 'string' ? o.description : '',
    ...(typeof o.preview === 'string' && o.preview ? { preview: o.preview } : {}),
  }
}

/**
 * 从审批项解出问题清单; 非问询类审批或载荷形状不合规返回 null
 * (调用方回退到通用审批卡片, 不让畸形载荷把 UI 卡死)。
 *
 * 只做形状校验、不改写内容: 回包必须原样回显 questions, 否则 CLI 侧
 * 针对工具入参的 schema 校验会判整个 updatedInput 无效。
 */
export function parseApprovalQuestions(approval: ApprovalRecord): ApprovalQuestion[] | null {
  if (!isQuestionApproval(approval)) return null
  const raw = approval.input?.questions
  if (!Array.isArray(raw) || raw.length === 0) return null

  const questions: ApprovalQuestion[] = []
  for (const item of raw) {
    if (typeof item !== 'object' || item === null) return null
    const q = item as Record<string, unknown>
    if (typeof q.question !== 'string' || q.question === '') return null
    if (!Array.isArray(q.options) || q.options.length === 0) return null
    const options = q.options.map(toOption)
    if (options.some((o) => o === null)) return null
    questions.push({
      question: q.question,
      header: typeof q.header === 'string' ? q.header : '',
      options: options as QuestionOption[],
      multiSelect: q.multiSelect === true,
    })
  }
  return questions
}

/**
 * 组装 allow 的 updatedInput: 原样回显 questions + 填入 answers。
 *
 * answers 键为问题全文 (与 questions[i].question 逐字一致), 值为所选 label
 * (多选按逗号连接, 自由输入原样传)。CLI 的 AskUserQuestion 只按问题文本取值,
 * 键错位就会退化成没有答案的 allow, 所以这里的键必须逐字对齐。
 */
export function buildQuestionInput(
  approval: ApprovalRecord,
  answers: Record<string, string>,
): Record<string, unknown> {
  return { questions: approval.input?.questions, answers }
}