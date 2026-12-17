const BOLD_TOKEN_PATTERN = /(\*\*[^\s*](?:[^*]*?[^\s*])?\*\*|\*[^\s*](?:[^*]*?[^\s*])?\*)/g

export function parseBoldSegments(line) {
  if (!line) return []

  const segments = []
  let lastIndex = 0

  for (const match of line.matchAll(BOLD_TOKEN_PATTERN)) {
    const token = match[0]
    const index = match.index ?? 0
    if (index > lastIndex) {
      segments.push({ text: line.slice(lastIndex, index), bold: false })
    }
    const delimiterLength = token.startsWith('**') ? 2 : 1
    segments.push({
      text: token.slice(delimiterLength, token.length - delimiterLength),
      bold: true,
    })
    lastIndex = index + token.length
  }

  if (lastIndex < line.length) {
    segments.push({ text: line.slice(lastIndex), bold: false })
  }

  return segments.length > 0 ? segments : [{ text: line, bold: false }]
}

export function splitAnswerParagraphs(answer) {
  if (!answer) return []
  return answer.split(/\n{2,}/).map((paragraph) =>
    paragraph.split('\n').map((line) => parseBoldSegments(line))
  )
}
