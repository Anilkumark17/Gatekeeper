import { appendFileSync } from "node:fs"

const MAX_BUFFER = 2 * 1024 * 1024
const BENCHMARK_TOOLS = new Set(["read", "edit", "write", "glob", "grep", "shell"])

export function normalizeTextToolStream(body, allowed, onConverted) {
  const decoder = new TextDecoder()
  const encoder = new TextEncoder()
  let chunks = []
  let size = 0
  return body.pipeThrough(new TransformStream({
    transform(chunk, controller) {
      size += chunk.byteLength
      if (size > MAX_BUFFER) {
        for (const buffered of chunks) controller.enqueue(buffered)
        chunks = []
        controller.enqueue(chunk)
      } else {
        chunks.push(chunk)
      }
    },
    flush(controller) {
      if (!chunks.length) return
      const original = chunks.map(chunk => decoder.decode(chunk, { stream: true })).join("") +
        decoder.decode()
      const lines = original.split("\n")
      const frames = new Map()
      let content = ""
      let stopIndex = -1
      try {
        for (const [index, line] of lines.entries()) {
          if (!line.startsWith("data:")) continue
          const data = line.slice(5).trim()
          if (data === "[DONE]") continue
          const frame = JSON.parse(data)
          const choices = frame.choices ?? []
          if (choices.length === 0) continue
          const choice = choices[0]
          if (choices.length !== 1 || choice.delta?.tool_calls || choice.delta?.function_call) {
            throw new Error("Preserve native tool calls")
          }
          content += choice.delta?.content ?? ""
          if (choice.finish_reason === "stop") stopIndex = index
          frames.set(index, frame)
        }
        if (stopIndex < 0) throw new Error("No completed response")
        const wrapped = content.trim().match(/^```(?:json)?\s*([\s\S]*?)\s*```$/i)
        const call = JSON.parse(wrapped ? wrapped[1] : content)
        if (
          !call || !allowed.has(call.name) || !BENCHMARK_TOOLS.has(call.name) ||
          Object.keys(call).length !== 2 || !call.arguments ||
          typeof call.arguments !== "object" || Array.isArray(call.arguments)
        ) throw new Error("Not a declared tool call")
        for (const [index, frame] of frames) {
          const choice = frame.choices[0]
          if (choice.delta) delete choice.delta.content
          if (index === stopIndex) {
            const toolFrame = { ...frame, choices: [{
              index: choice.index ?? 0, finish_reason: null,
              delta: { tool_calls: [{
                index: 0, id: `call_${crypto.randomUUID()}`, type: "function",
                function: { name: call.name, arguments: JSON.stringify(call.arguments) },
              }] },
            }] }
            choice.finish_reason = "tool_calls"
            lines[index] = `data: ${JSON.stringify(toolFrame)}\n\ndata: ${JSON.stringify(frame)}`
          } else {
            lines[index] = `data: ${JSON.stringify(frame)}`
          }
        }
        onConverted(call.name)
        controller.enqueue(encoder.encode(lines.join("\n")))
      } catch {
        for (const chunk of chunks) controller.enqueue(chunk)
      }
    },
  }))
}

export default {
  id: "gatekeeper.workspace-memory",
  async setup(ctx) {
    const config = JSON.parse(process.env.GATEKEEPER_TURN_CONFIG)
    const { context, logPath, traceContext, model, provider, endpoint, temperature, seed, retries, turnTokens } =
      config
    const reasoningEffort = typeof config.thinking === "boolean"
      ? (config.thinking ? "medium" : "none")
      : undefined
    const requests = new Map()
    let nextRequest = 0
    let spent = 0
    const log = (type, fields = {}) => {
      try {
        appendFileSync(logPath, JSON.stringify({ type, ...fields }) + "\n")
      } catch {
        // Telemetry failures must not interrupt an OpenCode turn.
      }
    }
    const key = (event) => event.sessionID + ":" + event.kind
    const generation = (event) => {
      if (temperature !== null) event.options.temperature = temperature
      if (seed !== null) event.options.seed = seed
    }
    await ctx.session.hook("context", (event) => {
      generation(event)
      if (config.normalizeTextTools) {
        event.system.push({
          type: "text",
          text: "Read the actual file before editing. Match the exact existing source when using edit. " +
            "Use a native tool call, or reply with exactly one JSON object containing the tool's " +
            "name and arguments. Wait for the tool result before making another call or summarizing.",
        })
      }
      if (context) event.system.push({ type: "text", text: context })
      log("context", { session: event.sessionID, injected: Boolean(context) })
    })
    for (const kind of ["title", "generate", "compaction"]) {
      await ctx.session.hook(kind, generation)
    }
    await ctx.session.hook("retry", (event) => {
      const allowed = event.attempt <= retries + 1 && (!turnTokens || spent < turnTokens)
      if (!allowed) event.decision = { retry: false }
      log("retry", { attempt: event.attempt, scheduled: event.decision.retry })
    })
    await ctx.session.hook("http.request", async (event) => {
      const url = new URL(event.request.url)
      const base = new URL(endpoint)
      if (
        url.origin !== base.origin ||
        !url.pathname.startsWith(base.pathname.replace(/\/$/, "") + "/") ||
        event.model.providerID !== provider ||
        event.model.id !== model
      ) {
        log("blocked", { reason: "provider_mismatch", kind: event.kind })
        throw new Error("Gatekeeper allows only its configured OpenCode model endpoint")
      }
      if (turnTokens && spent >= turnTokens) {
        log("blocked", { reason: "turn_token_budget", kind: event.kind })
        throw new Error("Gatekeeper turn token budget exhausted")
      }
      let present = null
      let messages = null
      let allowedTools = null
      try {
        const body = await event.request.clone().json()
        if (reasoningEffort !== undefined) {
          body.reasoning_effort = reasoningEffort
          // Ollama gives nested reasoning.effort precedence over reasoning_effort.
          if (body.reasoning != null) body.reasoning.effort = reasoningEffort
        }
        if (config.omitRequestTokenLimit) {
          delete body.max_tokens
          delete body.max_completion_tokens
        }
        if (reasoningEffort !== undefined || config.omitRequestTokenLimit) {
          const headers = new Headers(event.request.headers)
          headers.delete("content-length")
          event.request = new Request(event.request, { headers, body: JSON.stringify(body) })
        }
        if (config.normalizeTextTools && event.kind === "primary" && Array.isArray(body.tools)) {
          allowedTools = new Set(body.tools.map(tool => tool.function?.name))
        }
        present = Boolean(context) && JSON.stringify(body).includes(JSON.stringify(context).slice(1, -1))
        if (traceContext && Array.isArray(body.messages)) {
          messages = body.messages.map(({ role, content }) => ({
            role,
            text: typeof content === "string" ? content : Array.isArray(content) ?
              content.filter(part => ["text", "input_text", "output_text"].includes(part.type))
                .map(part => part.text).join("\n") : "",
          }))
        }
      } catch (error) {
        if (reasoningEffort !== undefined || config.omitRequestTokenLimit) {
          throw new Error("Could not configure the OpenCode model request", { cause: error })
        }
        // The model request is still usable if the transport body is opaque.
      }
      const id = ++nextRequest
      const queue = requests.get(key(event)) ?? []
      queue.push({ id, started: Date.now(), allowedTools })
      requests.set(key(event), queue)
      log("request", {
        id, kind: event.kind, session: event.sessionID, context_present: present,
        ...(reasoningEffort !== undefined ? { reasoning_effort: reasoningEffort } : {}),
        ...(traceContext ? { messages } : {}),
      })
    })
    await ctx.session.hook("http.response", (event) => {
      const request = requests.get(key(event))?.shift()
      const response = event.response
      log("response", {
        id: request?.id, kind: event.kind, status: response.status,
        milliseconds: request ? Date.now() - request.started : null,
      })
      if (!response.body) return
      const sse = response.headers.get("content-type")?.includes("text/event-stream")
      if (!sse && !response.headers.get("content-type")?.includes("application/json")) return
      const decoder = new TextDecoder()
      let pending = ""
      let recordedTokens = null
      function observe(line) {
        try {
          const body = JSON.parse(sse ? line.slice(5).trim() : line)
          const usage = body.usage
          if (!usage || (usage.prompt_tokens == null && usage.total_tokens == null)) return
          const tokens = usage.total_tokens ??
            ((usage.prompt_tokens ?? 0) + (usage.completion_tokens ?? 0))
          if (tokens === recordedTokens) return
          spent += tokens - (recordedTokens ?? 0)
          recordedTokens = tokens
          log("usage", {
            id: request?.id, kind: event.kind, usage, accounted_tokens: tokens,
            milliseconds: request ? Date.now() - request.started : null,
          })
        } catch {
          // Non-JSON lines and SSE terminators carry no usage.
        }
      }
      function lines(text) {
        pending += text
        if (sse) {
          const segments = pending.split("\n")
          pending = segments.pop()
          for (const line of segments) {
            if (line.startsWith("data:")) observe(line)
          }
        }
        if (pending.length > 1_000_000) pending = ""
      }
      const upstream = sse && response.ok && request?.allowedTools?.size
        ? normalizeTextToolStream(response.body, request.allowedTools, name =>
          log("normalized_tool_call", { id: request.id, name }))
        : response.body
      const body = upstream.pipeThrough(new TransformStream({
        transform(chunk, controller) {
          lines(decoder.decode(chunk, { stream: true }))
          controller.enqueue(chunk)
        },
        flush() {
          lines(decoder.decode())
          if (pending && (!sse || pending.startsWith("data:"))) observe(pending)
          if (recordedTokens === null) {
            log("usage_unavailable", {
              id: request?.id, kind: event.kind,
              milliseconds: request ? Date.now() - request.started : null,
            })
          }
        },
      }))
      event.response = new Response(body, {
        headers: response.headers, status: response.status, statusText: response.statusText,
      })
    })
    log("setup", { version: ctx.app.version })
  },
}
