import { appendFileSync } from "node:fs"

export default {
  id: "gatekeeper.workspace-memory",
  async setup(ctx) {
    const config = JSON.parse(process.env.GATEKEEPER_TURN_CONFIG)
    const { context, logPath, model, provider, endpoint, temperature, seed, retries, turnTokens } =
      config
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
      try {
        const body = await event.request.clone().json()
        present = Boolean(context) && JSON.stringify(body).includes(JSON.stringify(context).slice(1, -1))
      } catch {
        // The model request is still usable if the transport body is opaque.
      }
      const id = ++nextRequest
      const queue = requests.get(key(event)) ?? []
      queue.push({ id, started: Date.now() })
      requests.set(key(event), queue)
      log("request", { id, kind: event.kind, session: event.sessionID, context_present: present })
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
      const body = response.body.pipeThrough(new TransformStream({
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
