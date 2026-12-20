# Model routing, fallback and cost accounting: what to take (2026-11-29)

Scope: an existing mechanism for (1) model class -> concrete model + rotation + fallback, (2) cheapest-capable routing, (3) per-request token/cost accounting and budgets. Method: web search and page fetches on 2026-11-29. Items marked (memory) were not re-verified this session.

## Survey

| Tool | What it does | License | Runtime / deps | Local? | Privacy | Maturity |
|---|---|---|---|---|---|---|
| LiteLLM | SDK + proxy, 100+ providers, OpenAI format. Router: named model groups with several deployments, weighted shuffle (default), least-busy, latency, usage-based (TPM/RPM via Redis; docs advise against it in production), cost-based (cheapest deployment under limits), retries, cooldowns, per-group fallbacks. New auto_router/complexity_router: heuristic classifier, SIMPLE/MEDIUM -> fast model, COMPLEX/REASONING -> capable model. Proxy: virtual keys, spend tracking, per-key/user/team budgets, built-in price map. | MIT core, enterprise features under a commercial license (memory; repo page confirms the commercial-license mention) | Python, large dependency tree; proxy needs a DB (Postgres) for budgets | Yes, self-hosted | Logs stay in your DB; third-party callbacks opt-in | Very high, very active. One 2026 report cites a CVSS 8.7 flaw in MCP test endpoints, so patching is needed |
| RouteLLM | Strong/weak binary router trained on Chatbot Arena preference data. Routers: mf (matrix factorization, recommended), sw_ranking (similarity-weighted Elo), bert, causal_llm, random. Threshold calibrated for a target % of strong calls (routellm.calibrate_threshold). Paper claims ~95% of GPT-4 quality with ~26% GPT-4 calls on MT-Bench. OpenAI-compatible server or Python controller. | Apache-2.0 | Python, torch/transformers; mf and sw_ranking need OpenAI embeddings (OPENAI_API_KEY) at routing time | Router yes (Ollama / any OpenAI-compatible base-url); mf embeddings call is external | Prompt text goes to the embedding API | 5.7k stars, 175 commits, no tagged releases, research-grade. Shipped weights are for a GPT-4 vs Mixtral pair, so re-calibrate on own traffic. Paper "Rerouting LLM Routers" shows crafted prompts can fool routers |
| OpenRouter auto | Hosted. openrouter/auto was powered by Not Diamond; newer auto-beta uses OpenRouter's own task-type rankings from live usage; auto-code for coding. No extra fee; you pay the selected model. Docs conflict on which slug is current. | Closed SaaS | HTTP only | No | Prompts go to OpenRouter and the chosen provider | Mature gateway, opaque router |
| Not Diamond | Hosted learned router (per-prompt model choice, can train on your evals). | Closed | HTTP | No self-host found | Prompts sent to vendor | Commercial; one unverified blog ranks it behind open routers on cost/accuracy |
| Martian | Hosted router; reportedly pivoted to interpretability research. | Closed | HTTP | Enterprise VPC only | Vendor | Unclear future, do not depend on it |
| Unify | Hosted router by quality/speed/cost benchmarks. | Closed | HTTP | No | Vendor | Low visibility |
| Portkey gateway | Gateway: retries, fallbacks, load balancing, conditional routing from JSON config, circuit breaker, caching. Blog says budget limits moved into OSS 2.0; a comparison says granular budgets are paid: unresolved. | MIT | TypeScript/Node | Yes | Own logs; hosted control plane optional | Active, but one review saw no merges since May and 2.0 not shipped (sources conflict) |
| Helicone | Observability + gateway: logging, cost/latency analytics, fallbacks. | Apache-2.0 | Next.js, Cloudflare Workers, Express, Supabase, ClickHouse, Minio (heavy) | Docker self-host | Own stores | Active; far too heavy for us |
| Others (unverified) | vLLM Semantic Router, CARROT (open learned routers) named in one blog; no independent confirmation. | ? | ? | ? | ? | Do not rely |

## Recommendation

(1) Class -> model + rotation + fallback: take the LiteLLM Router design (model group name -> ordered list of deployments, each with provider/account key, weight, cooldown after failures, fallback list per group, retry on 429/5xx/timeout). Do not pull the package into a stdlib-only library (huge dependency tree). Alternative if a sidecar is acceptable: run the LiteLLM proxy as an HTTP service and call it; this gives (1) and (3) at once but needs Postgres for budgets and a security-patch routine. The pattern itself is small: roughly 150 lines of stdlib Python.

(2) Cheapest-capable routing: do not take RouteLLM into the core. Its mf/bert routers need torch or an external embeddings API plus trained checkpoints, which breaks stdlib-only and offline. Port the idea. Start with a heuristic and a cascade (below). Keep RouteLLM as an optional HTTP sidecar (OpenAI-compatible server, Apache-2.0) if measured quality of the heuristic is not enough. LiteLLM's complexity_router shows a plain heuristic classifier is accepted practice.

(3) Accounting and budgets: port, do not take. A price table (USD per 1M input/output/cached tokens per model, JSON; LiteLLM's model_prices_and_context_window.json can serve as the data source, check its license first) times the usage fields of each response, appended to a SQLite table (ts, request id, class, model, provider, account, in/out/cached tokens, cost, latency, outcome), plus a budget check before dispatch (per account, per day/month; refuse or downgrade the class at the cap). SQLite is in the stdlib. For streaming take usage from the final chunk, with a local token estimate as fallback.

## Algorithms small enough to port

A. Class resolution + rotation (stdlib, ~150 lines):
1. classes.json maps class -> ordered candidates [(provider, model, account, weight)], e.g. "strong", "cheap".
2. Pick: drop candidates in cooldown or over budget; weighted-random or least-recently-used among the rest.
3. On 429/5xx/timeout: set cooldown (exponential, e.g. 30 s up to 10 min), try the next; if the group is exhausted, walk the fallback class (owner policy, e.g. strong -> mid -> cheap).
4. On auth or quota-exhausted errors: disable that account until its reset time.

B. Cheapest-capable routing, three levels, each useful alone:
1. Rule heuristic (like LiteLLM complexity_router): score by prompt length, code blocks, keywords, tool use, conversation depth, needed context window; low score -> cheap, high -> strong. An explicit class in the request always wins.
2. Cascade "try cheap, escalate": send to the cheap model; accept if a cheap check passes (valid JSON/schema, tests pass, no refusal or hedging markers, optional self-reported confidence, optional judge on sampled traffic); otherwise re-ask the strong model. Pays the cheap call on failures, so it is worth it only when the cheap pass-rate is high (rule of thumb above 60-70%). No training needed.
3. Learned router (RouteLLM mf): embed the prompt, score the win probability of the strong model with a learned bilinear/factorized model, route to strong if p > threshold, with the threshold calibrated so X% of traffic goes strong. Inference is a dot product and trivial to port, but it needs (a) an embedding model (external API or local model, which breaks stdlib-only) and (b) trained weights; the shipped ones are tied to GPT-4/Mixtral. Training our own needs outcome logs, which accounting (3) produces. Defer until logs exist.

Suggested order: A + accounting first, then B1, then B2 with logged outcomes, B3 only if the data shows heuristics leave money on the table.

## Caveats
- Hosted routers (OpenRouter auto, Not Diamond, Martian, Unify) send every prompt to a third party, have opaque selection, and cannot run locally; unsuitable for private or work data.
- Portkey budget availability and the current OpenRouter auto slug could not be settled from the sources found; verify on live docs before any dependency.
- Learned routers can be attacked by crafted prompts (arXiv 2501.01818); keep an explicit class override and never use routing as a security boundary.
- The LiteLLM license text and price-file license are from memory; check the LICENSE file before vendoring.
- Several search summaries were secondary sources (comparison blogs); treat their claims as unverified.

## Sources (accessed 2026-11-29)
- https://github.com/lm-sys/RouteLLM
- https://lmsys.org/blog/2024-07-01-routellm/
- https://arxiv.org/abs/2406.18665
- https://arxiv.org/abs/2501.01818
- https://github.com/BerriAI/litellm
- https://docs.litellm.ai/docs/routing
- https://docs.litellm.ai/docs/router/learn/strategies
- https://openrouter.ai/docs/guides/routing/routers/auto-router
- https://openrouter.ai/docs/guides/features/model-routing
- https://github.com/Portkey-AI/gateway
- https://portkey.ai/blog/gateway-2-0/
- https://geekflare.com/open-source/portkey-gateway/
- https://github.com/Helicone/helicone
- https://www.llmreference.com/router/not-diamond
- https://www.llmreference.com/router/martian
- https://www.llmreference.com/router/unify
- https://www.notdiamond.ai/blog/the-top-10-ai-gateways-for-the-multi-model-future-2026
