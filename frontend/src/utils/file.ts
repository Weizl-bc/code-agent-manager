/** 读取上传文件为 {content, encoding}: UTF-8 文本优先, 二进制回退 base64. */
export async function readUploadedFile(file: File): Promise<{ content: string; encoding: 'text' | 'base64' }> {
  const buf = await file.arrayBuffer()
  const bytes = new Uint8Array(buf)
  let isBinary = false
  for (let i = 0; i < Math.min(bytes.length, 8000); i++) {
    if (bytes[i] === 0) {
      isBinary = true
      break
    }
  }
  if (!isBinary) {
    try {
      const text = new TextDecoder('utf-8', { fatal: true }).decode(buf)
      return { content: text, encoding: 'text' }
    } catch {
      // 非 UTF-8 → 按二进制处理
    }
  }
  let binary = ''
  const chunk = 0x8000
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk))
  }
  return { content: btoa(binary), encoding: 'base64' }
}