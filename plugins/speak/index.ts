import { Plugin } from "@opencode/plugin"
import { spawn, type ChildProcess } from "node:child_process"
import { readFileSync, rmSync, writeFileSync } from "node:fs"
import { mkdtemp, rm } from "node:fs/promises"
import { homedir, tmpdir } from "node:os"
import { join } from "node:path"
import { SPOKEN_STYLE_INSTRUCTIONS, detectLanguage, textToSpeak } from "./speech.mjs"

const VOICES: Record<string, string> = {
  ryan: "en_US-ryan-high",
  anna: "en_US-libritts_r-medium",
  bryce: "en_US-bryce-medium",
  holly: "en_US-hfc_female-medium",
}
const GERMAN_VOICE = "de_DE-thorsten-high"
const FALLBACK_SAY_VOICE = "Matilda (Premium)"
const TEST_SENTENCE = "The quick brown fox jumps over the lazy dog."
const capitalize = (name: string) => name.charAt(0).toUpperCase() + name.slice(1)
const CANCELLED = -1
const PID_FILE = join(tmpdir(), "opencode-speak-players.json")

const readSharedPids = (): number[] => {
  try {
    const pids = JSON.parse(readFileSync(PID_FILE, "utf8"))
    return Array.isArray(pids) ? pids.filter((pid) => Number.isInteger(pid) && pid > 1) : []
  } catch {
    return []
  }
}

const writeSharedPids = (pids: number[]) => {
  try {
    if (pids.length) writeFileSync(PID_FILE, JSON.stringify(pids))
    else rmSync(PID_FILE, { force: true })
  } catch {}
}

export default Plugin.define({
  id: "local.speak",
  async setup(ctx) {
    const piper = typeof ctx.options.piper === "string" ? ctx.options.piper : join(homedir(), ".local/bin/piper")
    const voiceDir =
      typeof ctx.options.voiceDir === "string" ? ctx.options.voiceDir : join(homedir(), ".local/share/piper-voices")
    const lengthScale = typeof ctx.options.lengthScale === "number" ? ctx.options.lengthScale : 1
    const scope = ctx.options.scope === "full" ? "full" : "summary"
    const germanVoiceForGerman = ctx.options.germanVoice === true

    let enabled = (await ctx.storage.get("enabled")) !== false
    const storedVoice = await ctx.storage.get("voice")
    let voice = typeof storedVoice === "string" && storedVoice in VOICES ? storedVoice : "ryan"
    const storedSpeed = await ctx.storage.get("lengthScale")
    let speed = typeof storedSpeed === "number" ? storedSpeed : lengthScale

    let generation = 0
    let running: ChildProcess[] = []
    const lastText = new Map<string, string>()
    let lastSpoken = ""

    const trackPid = (pid: number | undefined) => pid && writeSharedPids([...readSharedPids(), pid])
    const untrackPid = (pid: number | undefined) => writeSharedPids(readSharedPids().filter((item) => item !== pid))

    const killOthers = () => {
      const own = new Set(running.map((child) => child.pid))
      for (const pid of readSharedPids()) {
        if (own.has(pid)) continue
        try {
          process.kill(pid)
        } catch {}
        untrackPid(pid)
      }
    }

    const stop = () => {
      generation++
      for (const pid of readSharedPids()) {
        try {
          process.kill(pid)
        } catch {}
      }
      writeSharedPids([])
      for (const child of running) child.kill()
      for (const child of running) untrackPid(child.pid)
      running = []
    }

    const run = (command: string, args: string[], input?: string) =>
      new Promise<number>((resolve) => {
        const child = spawn(command, args, { stdio: [input === undefined ? "ignore" : "pipe", "ignore", "ignore"] })
        running.push(child)
        trackPid(child.pid)
        child.on("error", () => resolve(1))
        child.on("close", (code) => {
          running = running.filter((item) => item !== child)
          untrackPid(child.pid)
          resolve(code ?? CANCELLED)
        })
        if (input !== undefined) {
          child.stdin?.on("error", () => undefined)
          child.stdin?.end(input)
        }
      })

    const sayFallback = (text: string) => run("say", ["-v", FALLBACK_SAY_VOICE], text)

    const speak = async (text: string) => {
      if (!text) return
      stop()
      const mine = generation
      const model = germanVoiceForGerman && detectLanguage(text) === "de" ? GERMAN_VOICE : VOICES[voice]
      const dir = await mkdtemp(join(tmpdir(), "speak-"))
      const file = join(dir, "speech.wav")
      try {
        if (mine !== generation) return
        const code = await run(
          piper,
          ["-m", join(voiceDir, `${model}.onnx`), "--length-scale", String(speed), "-f", file],
          text,
        )
        if (mine !== generation) return
        if (code === CANCELLED || mine !== generation) return
        killOthers()
        const played = code === 0 ? await run("afplay", [file]) : 1
        if (played === CANCELLED) return
        if (played !== 0 && mine === generation) await sayFallback(text)
      } finally {
        await rm(dir, { recursive: true, force: true })
      }
    }

    const isRootSession = async (sessionID: string) => {
      const result: any = await ctx.session.get({ sessionID })
      return !(result?.data ?? result)?.parentID
    }

    const abort = new AbortController()
    void (async () => {
      for await (const event of ctx.event.subscribe({
        types: ["session.text.ended", "session.step.ended"],
        signal: abort.signal,
      })) {
        try {
          const { sessionID } = event.data
          if (event.type === "session.text.ended") {
            lastText.set(sessionID, event.data.text)
            continue
          }
          const text = lastText.get(sessionID)
          lastText.delete(sessionID)
          if (event.data.finish !== "stop") continue
          const root = text ? await isRootSession(sessionID) : false
          if (!enabled || !text || !root) continue
          const spoken = textToSpeak(text, scope)
          if (spoken) lastSpoken = spoken
          void speak(spoken)
        } catch (error) {
          console.error("speak: failed to handle event", error)
        }
      }
    })()

    await ctx.session.hook("prompt", () => stop())

    await ctx.session.hook("context", (event) => {
      if (enabled) event.system.push({ type: "text", text: SPOKEN_STYLE_INSTRUCTIONS })
    })

    await ctx.command.transform((editor) => {
      editor.add({
        name: "speak",
        description: "Voice output: on | off | status | stop | again | voice <ryan|anna|bryce|holly> | speed <0.5-2> | test",
        execute: async ({ prompt }) => {
          const [command = "", argument = ""] = prompt.text.trim().toLowerCase().split(/\s+/)
          if (command === "stop") return stop()
          if (command === "status") return void speak(enabled ? "Voice output is on." : "Voice output is off.")
          if (command === "again" || command === "repeat" || command === "reread") {
            return void speak(lastSpoken || "Nothing to repeat.")
          }
          if (command === "voice") {
            if (!(argument in VOICES)) {
              return void speak(`Voices are ${Object.keys(VOICES).map(capitalize).join(", ")}.`)
            }
            voice = argument
            await ctx.storage.set("voice", voice)
            return void speak(`Hi, I'm ${capitalize(voice)}. ${TEST_SENTENCE}`)
          }
          if (command === "speed") {
            const factor = Number(argument)
            if (!(factor >= 0.5 && factor <= 2)) return void speak("Speed must be between 0.5 and 2.")
            speed = 1 / factor
            await ctx.storage.set("lengthScale", speed)
            return void speak(`Speed set to ${factor}. ${TEST_SENTENCE}`)
          }
          if (command === "test") return void speak(TEST_SENTENCE)
          const wasEnabled = enabled
          enabled = command === "on" ? true : command === "off" ? false : !enabled
          await ctx.storage.set("enabled", enabled)
          if (enabled && !wasEnabled) void speak("Voice output on.")
          else if (!enabled) {
            stop()
            if (wasEnabled) void speak("Voice output off.")
          }
        },
      })
    })

    return () => {
      abort.abort()
      stop()
    }
  },
})
