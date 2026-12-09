import test from 'node:test'
import assert from 'node:assert/strict'
import { parseBoldSegments, splitAnswerParagraphs } from './formatAnswer.js'

test('parseBoldSegments converts single and double asterisk spans to bold segments', () => {
  const input = 'Visit *Krishi Vigyan Kendra (KVK)* or call **Kisan Call Center at 1551**.'
  const segments = parseBoldSegments(input)
  assert.deepEqual(segments, [
    { text: 'Visit ', bold: false },
    { text: 'Krishi Vigyan Kendra (KVK)', bold: true },
    { text: ' or call ', bold: false },
    { text: 'Kisan Call Center at 1551', bold: true },
    { text: '.', bold: false },
  ])
})

test('parseBoldSegments preserves bullet points and spaces around lone asterisks', () => {
  assert.deepEqual(parseBoldSegments('* Water early in morning'), [
    { text: '* Water early in morning', bold: false },
  ])
  assert.deepEqual(parseBoldSegments('Mix 2 * 3 liters'), [
    { text: 'Mix 2 * 3 liters', bold: false },
  ])
  assert.deepEqual(parseBoldSegments('*A* grade seed'), [
    { text: 'A', bold: true },
    { text: ' grade seed', bold: false },
  ])
})

test('splitAnswerParagraphs preserves paragraphs and single line breaks', () => {
  const answer = 'First line\n\n💡 You can also ask:\n1. *Crop* question?\n2. Soil question?'
  const paragraphs = splitAnswerParagraphs(answer)
  assert.equal(paragraphs.length, 2)
  assert.equal(paragraphs[1].length, 3)
  assert.deepEqual(paragraphs[1][1], [
    { text: '1. ', bold: false },
    { text: 'Crop', bold: true },
    { text: ' question?', bold: false },
  ])
})
