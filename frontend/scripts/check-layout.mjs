// 前端目录规范检查: 所有 .tsx 文件必须命名为 index.tsx, 页面/组件用
// 目录式组织 (pages/home/index.tsx, components/status-badge/index.tsx)。
// 违反即报错 (exit 1), 已挂载到 npm build 前置步骤。
import { promises as fs } from 'node:fs'
import path from 'node:path'
import process from 'node:process'

const SRC = path.resolve(import.meta.dirname, '..', 'src')

async function main() {
  let tsxCount = 0
  const violations = []

  async function walk(dir) {
    const entries = await fs.readdir(dir, { withFileTypes: true })
    for (const entry of entries) {
      const full = path.join(dir, entry.name)
      if (entry.isDirectory()) {
        if (entry.name === 'node_modules') continue
        await walk(full)
      } else if (entry.name.endsWith('.tsx')) {
        tsxCount += 1
        if (entry.name !== 'index.tsx') {
          violations.push(path.relative(SRC, full))
        }
      }
    }
  }

  await walk(SRC)

  if (violations.length > 0) {
    console.error(`[check:layout] ${violations.length} 个违规文件 (仅允许 index.tsx):`)
    for (const v of violations) console.error(`  ✗ ${v}`)
    process.exit(1)
  }
  console.log(`[check:layout] OK — ${tsxCount} 个 tsx 文件均为 index.tsx`)
}

main().catch((err) => {
  console.error('[check:layout] 检查失败:', err)
  process.exit(1)
})