function triggerDownload(filename: string, blob: Blob): void {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

/** 把文本内容作为文件下载到本地 (客户端 Blob, 无需后端). */
export function downloadTextFile(filename: string, content: string, mime = 'text/markdown'): void {
  triggerDownload(filename, new Blob([content], { type: `${mime};charset=utf-8` }))
}

/** 下载技能包文件: 文本直接存, base64 解码为二进制. */
export function downloadSkillFile(filename: string, content: string, encoding: string): void {
  if (encoding === 'base64') {
    const bin = atob(content)
    const bytes = new Uint8Array(bin.length)
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i)
    triggerDownload(filename, new Blob([bytes], { type: 'application/octet-stream' }))
  } else {
    downloadTextFile(filename, content, 'text/plain')
  }
}