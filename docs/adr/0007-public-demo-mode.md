# 7. Public demo mode: a read-only flag, an in-memory rate limit and a waking-up gate

- Status: accepted
- Date: 2026-12-08

## Context

The public demo (#1, #21) runs the same EchoLens on free hosting: the backend on a Hugging Face Space that sleeps when idle, the frontend on Vercel. Anyone can reach it, so it must not be changeable, and one visitor must not use up the free providers' daily quotas. Its UI must explain a cold start rather than look broken, suggest questions, and credit each recording's creator.

## Decision

- **Read-only mode is one setting, `ECHOLENS_READ_ONLY`, enforced by an ASGI middleware** (`demo.py`) that refuses with 403 every request whose method isn't a read (GET, HEAD, OPTIONS), except `POST /ask`, which only reads the archive. Refusing by method rather than marking each mutating endpoint means an endpoint added later is refused too unless it is listed as a read; the API test enumerates every route to check this. The middleware sits inside CORS, so the browser can read the refusal's message.
- **The rate limit counts questions only** (`ECHOLENS_ASK_RATE_LIMIT` per minute per client), because asking is what spends provider quota; reading the archive costs only the demo's own resources. A refused question gets 429, a message saying the limit and when to try again, and `Retry-After`.
- **It is counted in memory**, a sliding window per client in the API process. The demo runs a single API process, so nothing is shared; Redis would add a dependency to the read path for no gain there, and a restart resetting the counts is harmless. A deployment with several API processes would need a shared store.
- **Clients are told apart by address.** Behind a hosting platform's proxy every request comes from the proxy, so `ECHOLENS_TRUSTED_PROXIES` says how many proxies append to X-Forwarded-For, and the address the outermost one appended is used. The entries before it are whatever the visitor sent, so they are never trusted; with 0 (the default) the header is ignored.
- **The UI learns the deployment from the backend** (`GET /deployment`: `read_only`, `example_questions`), not from a build-time flag, so one frontend build serves both, and the backend that enforces read-only mode is also what says so. Until it has said, the UI offers no change at all, so the demo never flashes forms it would refuse.
- **One gate for every deployment, on the API alone.** The frontend asks `/deployment` when it loads; a running API answers in a moment, so the screens show then; if it hasn't answered within 1.5 s the "waking up" screen shows, polling until it does. The page stays empty meanwhile rather than showing screens that would be swapped out under the visitor (and lose what they typed) once the API turned out to be asleep. A sleeping Space doesn't answer at all, so the API answering is what "awake" means. The gate doesn't wait for `/ready`: its dependency checks open fresh connections with a 2 s timeout and fail under load, which in the end-to-end tests hid a working app behind the waking screen. Dependencies are reported by the system status panel instead. Once the API has answered, the screens stay: a later outage shows in their own errors. A self-hosted EchoLens whose API is down gets the same screen, naming the address it waits for.
- **Example questions are a setting** (`ECHOLENS_EXAMPLE_QUESTIONS`, a JSON list), filled in once the demo corpus and its golden set exist (#20).
- **Attribution uses what ingestion already stores**: each video Source's channel, license and YouTube link show in the library and on its transcript.

## Consequences

- The demo needs no code of its own: `ECHOLENS_READ_ONLY=true`, `ECHOLENS_LICENSE_POLICY=cc-only`, a rate limit, trusted proxies and example questions turn any EchoLens into it.
- A visitor behind a shared address (an office, a carrier NAT) shares its limit with everyone there.
