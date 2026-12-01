const MAX_CHARS = 700

export const SPOKEN_STYLE_INSTRUCTIONS = [
  "Voice output is on: everything in your final reply of each turn above the first line that contains only '---' is read aloud by text-to-speech.",
  "Every final reply must start with a natural spoken paraphrase of one to three short sentences, as you would tell a colleague at the next desk, followed by a line containing only '---'.",
  "Lead with the answer or outcome, use plain conversational words, and leave out anything the user can read on screen.",
  "Above the '---' line never use markdown, lists, tables, code, file paths, URLs, hashes or long identifiers; paraphrase them in words instead, for example 'the mapper file'.",
  "Put necessary detail below the '---' line; it is shown on screen but not spoken.",
  "Never omit the '---' line, do not repeat the summary in the details, and do not announce that something is being read aloud.",
].join(" ")

export function spokenSummary(text) {
  const match = text.match(/^(.*?)\n[ \t]*---[ \t]*(?:\n|$)/s)
  return match ? match[1].trim() : ""
}

export function cleanForSpeech(text) {
  const cleaned = text
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, " ")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/https?:\/\/\S+/g, " ")
    .replace(/`([^`]*)`/g, "$1")
    .replace(/^\s{0,3}#{1,6}\s+/gm, "")
    .replace(/^\s*[-*+]\s+/gm, "")
    .replace(/^\s*\d+[.)]\s+/gm, "")
    .replace(/^\s*>\s?/gm, "")
    .replace(/^\s*-{3,}\s*$/gm, "")
    .replace(/[*_~|]+/g, " ")
    .replace(/\s+/g, " ")
    .trim()
  return truncateAtSentence(cleaned, MAX_CHARS)
}

function truncateAtSentence(text, max) {
  if (text.length <= max) return text
  const head = text.slice(0, max)
  const lastEnd = Math.max(head.lastIndexOf(". "), head.lastIndexOf("! "), head.lastIndexOf("? "))
  return lastEnd > max / 2 ? head.slice(0, lastEnd + 1) : head
}

const GERMAN_WORDS = new Set([
  "der", "die", "das", "und", "ist", "nicht", "ich", "ein", "eine", "mit", "für", "auf", "zu", "den", "dem",
  "es", "sie", "wir", "du", "kann", "wird", "auch", "von", "im", "dass", "oder", "aber", "noch", "habe", "hast",
  "sind", "wurde", "wenn", "dann", "bitte", "schon", "nur", "mir", "dir", "hier", "wie", "was",
])
const ENGLISH_WORDS = new Set([
  "the", "and", "is", "not", "i", "a", "an", "with", "for", "on", "to", "it", "you", "we", "can", "will", "also",
  "of", "in", "that", "or", "but", "have", "has", "are", "was", "if", "then", "please", "just", "only", "this", "what", "how",
])

export function detectLanguage(text) {
  const words = text.toLowerCase().match(/[a-zäöüß]+/g) ?? []
  let german = words.filter((word) => GERMAN_WORDS.has(word)).length
  const english = words.filter((word) => ENGLISH_WORDS.has(word)).length
  if (/[äöüß]/i.test(text)) german += 1
  return german > english ? "de" : "en"
}

export function textToSpeak(text, scope) {
  return cleanForSpeech(scope === "full" ? text : spokenSummary(text))
}
