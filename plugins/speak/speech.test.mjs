import assert from "node:assert/strict"
import test from "node:test"
import { cleanForSpeech, detectLanguage, spokenSummary, textToSpeak } from "./speech.mjs"

test("detectLanguage recognises German and English sentences", () => {
  assert.equal(detectLanguage("Ich habe den Fehler gefunden und es ist nicht schwer."), "de")
  assert.equal(detectLanguage("Ändern wir das für die Größe."), "de")
  assert.equal(detectLanguage("I found the bug and it is not hard to fix."), "en")
  assert.equal(detectLanguage("OK"), "en")
})

test("spokenSummary returns only the text before the first --- line", () => {
  assert.equal(spokenSummary("Done.\n\n---\n\nDetails here.\n\n---\nMore."), "Done.")
  assert.equal(spokenSummary("Done.\n---"), "Done.")
})

test("spokenSummary returns nothing when the --- line is missing", () => {
  assert.equal(spokenSummary("Done.\n\nDetails here."), "")
  assert.equal(spokenSummary("A --- b"), "")
})

test("cleanForSpeech drops code blocks, urls and markdown markers", () => {
  const input = "## Title\n**Bold** and `code` see [docs](https://x.y)\n```kotlin\nval a = 1\n```\n- item https://example.com"
  assert.equal(cleanForSpeech(input), "Title Bold and code see docs item")
})

test("cleanForSpeech truncates long text at a sentence boundary", () => {
  const sentence = "This is a sentence. "
  const result = cleanForSpeech(sentence.repeat(100))
  assert.ok(result.length <= 700)
  assert.ok(result.endsWith("."))
})

test("textToSpeak speaks the summary by default and everything in full scope", () => {
  const text = "Short answer.\n\n---\n\nLong details."
  assert.equal(textToSpeak(text, "summary"), "Short answer.")
  assert.equal(textToSpeak(text, "full"), "Short answer. Long details.")
  assert.equal(textToSpeak("No separator.", "summary"), "")
})
