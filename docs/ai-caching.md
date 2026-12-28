# AI history caching

Each chat turn sends recent channel messages as history. The window is chosen
so that consecutive turns can repeat the same prefix and hit the provider's
input cache. Bounds count messages, not tokens; defaults are **15** (min) and
**30** (max).

## The rule

The bot remembers where the last successful request's history started (its
first message, the *anchor*).

- If the last successful send in this conversation was within five
  minutes, and the anchor is still within the newest **max** messages, the new
  window starts at the same anchor and runs through the trigger message. The prefix repeats; the window grows.
- Otherwise (or when that window would be no longer than min) the window is
  the newest **min** messages, and its first message becomes the new anchor.

There is no cost comparison and no token estimate. A conversation is keyed by
`(guild, channel, provider, model, tool names)`, so changing the model or the
offered tools starts fresh. State lives in memory (`core/ai_history.py`), is
capped at 256 entries, and resets on restart. Only a successful model call
commits it: an extension keeps the anchor and refreshes the send time. Turns
in one channel run one at a time.

History is fetched again every turn, through the trigger message, so edits and
deletions show and later messages are excluded. Messages a turn replies to
(referenced messages) are added if missing and placed at their chronological
position. Only this bot's own messages become assistant turns; other bots'
messages are user turns like anyone else's.

The system prompt comes first, then history, then the changing request context
(invoking user, trigger id, user-name mapping). xAI requests carry a stable
`x-grok-conv-id` per guild/channel/model.

## Operator settings

`/aisettings` → **Server config** → **History** sets both bounds: the first
number is Min, the second Max. **Other…** accepts any bounds from 1 to 1000
messages.

- **Min** is the normal context size. To always send more context, raise Min.
- **Max** caps how far a kept anchor may fall behind. Equal bounds give a
  fixed-size window. Referenced messages can add messages beyond Max.

## Image inputs

Image input is on unless the model entry sets `vision: false`. Attachment
images and embed images/thumbnails belong to their source turn, including
referenced messages and bot posts. Pydantic-ai response parts cannot carry
input images, so bot-posted pixels go in a labeled user part right after the
bot's text.

Each request sends at most eight images. Trigger images come first, then the
reply target's, each in attachment/embed order. Remaining slots keep earlier
selections for this conversation while they stay in the window, so text-only
follow-ups keep the prefix stable; only new trigger/reply images evict the
oldest. Free slots fill from the newest other images. Images over the limit,
failed downloads and images on `vision: false` models become
`[image: filename]` placeholders.

`core/ai_images.py` keeps an LRU of normalized JPEG/PNG bytes (64 entries,
64 MiB), keyed by attachment ID or by URL without query/fragment. Failed loads
are cached for 30 seconds. At most four downloads run at once, and Pillow work
runs off the event loop. Only Discord CDN hosts are fetched, bodies are capped
at 8 MiB, images are scaled to at most 2048 pixels, and redirects are refused.
A signed-URL 403/404 refreshes the source message once, then retries.

## Usage and cost logs

Each model request logs an `llm_usage` line with prompt, cached prompt,
completion and reasoning tokens, `cost_usd` and `cost_source`. Completion tokens
include reasoning tokens, which are billed as output. xAI leaves them out of its
own `completion_tokens` count, so the bot uses `total_tokens` minus prompt
tokens when that is larger. The separate reasoning count is a part of
completion tokens, not an addition.

Each chat turn also appends one row to `logs/agent_tools/YYYY-MM-DD.jsonl`
(`core/tool_telemetry.py`): the Discord `message_id`, the ordered tool calls with
status and timing, `requests`, `prompt_tokens`, `cached_prompt_tokens`,
`completion_tokens`, `reasoning_tokens`, `cost_usd`, `cost_source` (the least
certain one in the turn) and, for a failed turn, `error`: the error type and HTTP
status, such as `ModelHTTPError 403`. Rows never hold message text, arguments,
results or a provider's error text; look the message up in the bot's log for
those. `venv/bin/python scripts/tool_usage.py [--days N] [--guild ID]
[--model NAME]` summarizes them by model, cost source, error and tool.

`cost_source` says where a cost came from:

- `reported`: the price in the response's usage object, whichever provider sent
  it: `cost_in_usd_ticks` (10^10 per dollar), else `cost` in dollars, plus
  `cost_details.upstream_inference_cost` when `is_byok` is true. A value that is
  not a finite number of at least 0 is ignored.
- `estimated`: tokens times the price in the
  [genai-prices](https://github.com/pydantic/genai-prices) package, found by the
  provider's base URL, or by its ID when it has none. Update the package for new
  models. Models whose ID ends in `:free` and local providers
  (`requires_api_key: false`) are $0.
- `assumed`: no price is known. Tokens count as $5 per million in and $30 per
  million out. A request with no token counts, or one that timed out or was
  cancelled and may still be billed, counts as $0.05.

A failed turn keeps the cost of the requests that completed. A request answered
with HTTP 403 also counts as $0.05, because a provider may charge for a request
it refuses under its usage rules; xAI documents that amount. An account without
credit gets a 403 too and counts the same. Other HTTP errors and failed
connections cost nothing. These costs feed the
[AI budgets](config-system.md#ai-budgets).
