# Claude locally (Anthropic API) and in production (Bedrock)

The canvas assistant (chat bar and click-and-ask) and the agents' card wording call Claude through
one module, `teamhub_shared.llm`, built on the official Anthropic SDK. Production uses Amazon
Bedrock (`AnthropicBedrockMantle`); a laptop can use an Anthropic API key instead. Without either,
everything still works on the offline rules, as before.

| Setting | Default | What it does |
| --- | --- | --- |
| `TEAMHUB_MODEL_PROVIDER` | `auto` | `auto`, `anthropic`, `bedrock` or `none` |
| `ANTHROPIC_API_KEY` | unset | Optional key, read from `.env` (no `TEAMHUB_` prefix); without it the `ant auth login` sign-in is used |
| `TEAMHUB_ANTHROPIC_MODEL` | `claude-opus-5-5` | Model on the Anthropic API |
| `TEAMHUB_BEDROCK_MODEL_ID` | unset | Model on Bedrock, e.g. `anthropic.claude-opus-5-5` |
| `TEAMHUB_MODEL_EFFORT` | `medium` | `low` to `max`: how hard Claude thinks |

`auto` picks Bedrock when `TEAMHUB_BEDROCK_MODEL_ID` is set; else, with `TEAMHUB_ENV=local`, the
Anthropic API when `ANTHROPIC_API_KEY` is set or you signed in with `ant auth login`; else no model. **The Anthropic API is for local
testing only**: it is refused whenever `TEAMHUB_ENV` is not `local`.

On the Anthropic API, requests turn on server-side refusal fallbacks (`fallbacks: "default"`): if
Claude declines a request, the API retries it on a fallback model in the same call. Bedrock does not
offer this; a declined call there falls back to the rules.

## Try it

1. Sign in, one of two ways (never paste a key into a chat or a commit):

   - **`ant` sign-in (recommended, no key to manage):**

     ```bash
     brew install anthropics/tap/ant
     ant auth login                # browser opens; Claude Console account
     ant auth status               # check the active credential
     ```

     The hub picks this up by itself (`auto` mode, `TEAMHUB_ENV=local`). Leave `ANTHROPIC_API_KEY`
     empty in `.env`, and make sure your shell does not export it: a set key, even an empty one
     exported in the shell, wins over the sign-in. If Claude Code on the same machine warns that its
     own `/login` is expiring, run `/login` there first, or it can switch to this Console sign-in
     and bill the Console organization.

   - **API key:** set `ANTHROPIC_API_KEY=sk-ant-...` in `.env` yourself (`cp -n .env.example .env`
     first if you have none). `.env` is gitignored.

2. Start the hub:

   ```bash
   make install
   make api                      # first ask logs "canvas assistant model: anthropic:claude-opus-5-5"
   make web                      # http://localhost:5173
   ```

3. **Chat bar.** On the canvas, type something the keyword rules could not handle, for example
   "make the settlement card lead with what is blocking the release" or "show me only the gates
   that failed". The preview names the model it used (`anthropic:claude-opus-5-5`); keep, share or
   discard as before. Every op is still validated by the server.

4. **Click-and-ask.** Click a card part, ask "turn this into a table" or "explain why this is red".

5. **Agents.** Run the agents and push their cards to the canvas:

   ```bash
   uv run python -m teamhub_agents.worker --agent release --team payments-core --ref CHG-1042 \
     --post-to http://localhost:8000
   uv run python -m teamhub_agents.worker --agent briefing --team payments-core \
     --post-to http://localhost:8000
   ```

   The cards now carry a plain-language title, a "why" line and a short summary at the top. Urgency,
   gates, sources and the hold-release review are still decided by the rules, never by the model.

If a call fails (no network, bad key, rate limit), the log says so and the rules take over.

## What it costs

Each chat request or agent card is one Claude call. With Claude Opus 5.5 at medium effort this is
typically a few cents. Set `TEAMHUB_MODEL_EFFORT=low` to make it cheaper and faster.
