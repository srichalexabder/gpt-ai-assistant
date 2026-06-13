# CLAUDE.md

Guidance for AI assistants (and humans) working in this repository.

## Project Overview

**GPT AI Assistant** is a self-hostable chat bot that bridges the **LINE
Messaging API** and the **OpenAI API**. A user chats with the bot in the LINE
mobile app; LINE forwards each message to this app via a webhook, the app builds
a prompt and calls OpenAI (chat/completions, image generation, or audio
transcription), then replies back through LINE.

- **Runtime:** Node.js (ESM, `"type": "module"`). Targets Node 18 (see
  `Dockerfile`). Hosted serverless on **Vercel** (`api/index.js` is the
  function entry), or runnable as a long-lived Express server / Docker
  container.
- **No build step.** Source runs directly. Babel + Jest are used only for tests.
- **Persistence is unusual:** there is no database. State (registered
  users/groups) is stored as a JSON blob inside a **Vercel environment
  variable** named `APP_STORAGE`, read/written through the Vercel API (see
  `storage/`). Per-conversation prompt state lives in an in-memory `Map` that is
  ephemeral on serverless.

## Commands

```bash
npm run dev     # nodemon api/index.js — local dev with auto-reload
npm start       # node api/index.js — production start
npm test        # jest — run the test suite
npx eslint .    # lint (config: .eslintrc.cjs, airbnb base)
```

There is **no CI workflow** in this repo (`.github/` only contains an issue
template). Run `npm test` and `npx eslint .` manually before committing.

### Test environment behavior

Tests rely on `NODE_ENV` **not** being `production`. Several utilities short-
circuit to mocks when `config.APP_ENV !== 'production'`:

- `utils/generate-completion.js` returns `MOCK_TEXT_OK` instead of calling
  OpenAI.
- `utils/reply-message.js` returns the payload instead of calling LINE.

This is what lets the test suite run with **no API keys and no network**. Keep
this guarantee intact: do not add code paths that hit real external services
during tests.

## Architecture & Request Flow

```
LINE webhook → api/index.js (Express)
  → validateLineSignature middleware (HMAC check)
  → storage.initialize()           (load APP_STORAGE from Vercel)
  → handleEvents(events)           (app/app.js)
       for each event:
         new Event(...)            (model wrapper, app/models/event.js)
         filter to message + (text|audio)
         new Context(event)        (app/context.js)
         context.initialize()      (validate quota, register source, transcribe audio)
         handleContext(context)    (run through the handler chain)
       → replyMessage(context)     (send context.messages back to LINE)
```

### The handler chain (`app/app.js`)

`handleContext` is an **ordered `||` chain** of handlers. Each handler is a
function that returns a falsy value when it does not apply, or a `Promise<Context>`
when it does — so the **first matching handler wins** and ordering matters.

```js
activateHandler || commandHandler || continueHandler || deactivateHandler
  || deployHandler || docHandler || drawHandler || forgetHandler
  || enquireHandler || reportHandler || retryHandler || searchHandler
  || versionHandler || talkHandler || context
```

`talkHandler` is intentionally **last** because it is the catch-all: it fires on
any message when the bot is activated (or when addressed by name / the talk
command). Put new specific handlers *before* `talkHandler`.

### Handler anatomy (convention to follow)

Every file in `app/handlers/` exports a default `exec(context)` and follows the
same shape:

```js
const check = (context) => context.hasCommand(COMMAND_X);   // boolean guard

const exec = (context) => check(context) && (
  async () => {
    // ...do work, then push results onto the context...
    try {
      context.pushText(text, actions);   // or pushImage / pushTemplate
    } catch (err) {
      context.pushError(err);            // standardized error handling
    }
    return context;
  }
)();

export default exec;
```

Key points when adding a handler:
- Guard with a `check()` that returns a boolean (usually `context.hasCommand(...)`
  or a `context.source.bot.isActivated` style condition).
- Never throw out of `exec` — catch and route errors through `context.pushError(err)`.
- Add output via `context.pushText` / `pushImage` / `pushTemplate`. A context
  with zero messages produces no LINE reply.
- Register the handler in `app/handlers/index.js` **and** insert it into the
  chain in `app/app.js` at the correct priority.

## Core Domain Concepts

- **`Context` (`app/context.js`)** — the per-message workhorse. Wraps an `Event`,
  resolves the `Source`, handles quota validation (`APP_MAX_GROUPS` /
  `APP_MAX_USERS`), source registration, audio transcription, text trimming
  (strips the bot name and normalizes whitespace), and exposes the
  `pushText/pushImage/pushTemplate/pushError` builders. `context.id` is the
  group id for groups, otherwise the user id.
- **`Event` (`app/models/event.js`)** — typed wrapper over the raw LINE webhook
  event with `isMessage` / `isText` / `isAudio` / `isGroup` getters.
- **`Source` / `Bot` (`app/models/`)** — a registered user or group and its
  activation state. Persisted via `app/repository/` → `storage/`.
- **`Command` (`app/commands/command.js`)** — declarative `{ type, label, text,
  reply, prompt, aliases }`. Each command is a singleton instance in its own file
  under `app/commands/`, aggregated in `app/commands/index.js` (`ALL_COMMANDS`,
  plus curated groupings `INFO_COMMANDS`, `GENERAL_COMMANDS`, `ENQUIRE_COMMANDS`).
  Command `type` comes from `constants/command.js` (`sum`, `analyze`, `system`,
  `translate`). Matching is done via `context.hasCommand(command)` and
  `utils/get-command.js`, both of which sort by `text.length` descending so the
  most specific alias matches first.
- **`Prompt` (`app/prompt/prompt.js`)** — the rolling OpenAI conversation. Seeds
  3 system/human/AI priming messages, then trims oldest messages (preserving the
  first 3) once `APP_MAX_PROMPT_MESSAGES` or `APP_MAX_PROMPT_TOKENS` is exceeded.
  Token counting uses `gpt-3-encoder`. Stored per-user in an in-memory `Map`
  (`app/prompt/index.js`).
- **`History` (`app/history/history.js`)** — a separate, smaller running log of
  the human-readable conversation (used by `sum`/`analyze`/report features),
  trimmed to half the prompt limits.
- **Messages (`app/messages/`)** — outbound LINE message builders
  (`TextMessage`, `ImageMessage`, `TemplateMessage`) with quick-reply support.

## Directory Map

| Path | Responsibility |
|------|----------------|
| `api/index.js` | Express app + Vercel function entry; routes, webhook, `/info`. |
| `app/app.js` | `handleEvents` + the handler chain (`handleContext`). |
| `app/context.js` | `Context` class — the heart of per-message processing. |
| `app/handlers/` | One file per behavior; each exports `exec(context)`. |
| `app/commands/` | One file per command (declarative `Command` instances). |
| `app/models/` | `Event`, `Source`, `Bot` domain models. |
| `app/prompt/`, `app/history/` | Rolling OpenAI prompt and human-readable log. |
| `app/messages/` | Outbound LINE message builders. |
| `app/repository/` | Read/write `Source` records through `storage`. |
| `services/` | API clients: `openai.js`, `line.js`, `vercel.js`, `serpapi.js`. Shared axios interceptors in `services/utils/`. |
| `storage/` | `APP_STORAGE` JSON-blob persistence via the Vercel env API. |
| `middleware/` | Express middleware (`validate-line-signature.js`). |
| `utils/` | Stateless helpers (fetch*, generate*, get*, text helpers). |
| `config/index.js` | **Single source of truth for all env config.** |
| `constants/` | `command.js` (command types), `mock.js` (test mocks). |
| `locales/` | i18n string tables (`zh`, `en`, `ja`); selected by `APP_LANG`. |
| `tests/` | Jest tests, one per major handler; shared helpers in `tests/utils.js`. |
| `index.html`, `script.js`, `styles.css` | Standalone web-based installer/configurator (not part of the runtime bot). |

## Conventions

- **ESM everywhere.** Use `import`/`export`. Crucially, **always include the
  `.js` extension** in relative imports — this is enforced by ESLint
  (`import/extensions: always`) and required by Node ESM.
- **Barrel files.** Most directories expose an `index.js` that re-exports their
  members. Import from the barrel (e.g. `from '../commands/index.js'`), and when
  you add a module, wire it into the relevant `index.js`.
- **Config access.** Never read `process.env` directly outside `config/index.js`.
  Add new settings there with a sensible default; the config object is
  `Object.freeze`d. Service timeouts default to `APP_API_TIMEOUT`.
- **No hardcoded user-facing strings.** All bot-facing text goes through the
  locale tables and `t('__KEY')`. Some keys are functions (e.g.
  `t('__COMPLETION_DEFAULT_HUMAN_PROMPT')(name)`). When adding a command or
  message, add the corresponding `__*` keys to **all three** locale files
  (`zh`, `en`, `ja`).
- **Linting.** Airbnb base via `.eslintrc.cjs`, with `no-console`,
  `no-param-reassign`, `no-unused-vars`, and `max-len` disabled. JSDoc
  `@param`/`@returns` annotations are used throughout — match the surrounding
  style.
- **Error handling.** Within handlers, funnel all errors to
  `context.pushError(err)`, which classifies timeouts (`ECONNABORTED`) and 5xx
  responses and optionally suppresses messages via `ERROR_MESSAGE_DISABLED`.

## Adding a New Command (end-to-end example)

1. Add locale keys (`__COMMAND_FOO_*`) to `locales/zh.js`, `en.js`, `ja.js`.
2. Create `app/commands/foo.js` exporting `new Command({ type, label, text,
   prompt?, reply?, aliases })`.
3. Register it in `app/commands/index.js` (`ALL_COMMANDS` and the named exports,
   plus any grouping like `GENERAL_COMMANDS` if it should appear in menus).
4. If it needs custom logic, create `app/handlers/foo.js` with the
   `check`/`exec` pattern, export it from `app/handlers/index.js`, and slot it
   into the chain in `app/app.js` *before* `talkHandler`. (Simple `sum`/
   `analyze`/`translate` prompt commands need no new handler — they are driven
   generically by `enquireHandler` based on command `type`.)
5. Add a test under `tests/` mirroring existing ones (`tests/talk.test.js` is a
   good template; use `createEvents` from `tests/utils.js`).

## External Services & Config

| Service | Client | Key env vars |
|---------|--------|--------------|
| OpenAI | `services/openai.js` | `OPENAI_API_KEY`, `OPENAI_COMPLETION_MODEL` (default `gpt-3.5-turbo`), `OPENAI_COMPLETION_*`, `OPENAI_IMAGE_GENERATION_SIZE` |
| LINE | `services/line.js` | `LINE_CHANNEL_ACCESS_TOKEN`, `LINE_CHANNEL_SECRET`, `APP_WEBHOOK_PATH` (default `/webhook`) |
| Vercel (storage + self-deploy) | `services/vercel.js`, `storage/` | `VERCEL_ACCESS_TOKEN`, `VERCEL_PROJECT_NAME`, `VERCEL_TEAM_ID`, `VERCEL_DEPLOY_HOOK_URL` |
| SerpAPI (web search) | `services/serpapi.js` | `SERPAPI_API_KEY`, `SERPAPI_LOCATION`, `SERPAPI_LANG` |

App-level knobs (full list in `config/index.js`): `APP_LANG` (`zh`/`en`/`ja`),
`APP_DEBUG`, `APP_MAX_GROUPS`, `APP_MAX_USERS`, `APP_MAX_PROMPT_MESSAGES`,
`APP_MAX_PROMPT_TOKENS`, `BOT_NAME`, `BOT_DEACTIVATED`, and the various
`*_INIT_PROMPT` / `*_TONE` priming strings.

The completion model branch matters: if `OPENAI_COMPLETION_MODEL` contains
`gpt-3.5-turbo` the app uses the **chat** completions endpoint with
`prompt.messages`; otherwise it falls back to the legacy **text** completions
endpoint with `prompt.toString()` (see `utils/generate-completion.js`).

## Notable Gotchas

- **Prompt state is ephemeral on Vercel.** The per-user `Prompt` `Map` lives only
  in process memory, so conversation memory does not survive cold starts in
  serverless. Only `Source` data (via `APP_STORAGE`) is durable.
- **`storage` and `replyMessage`/`generateCompletion` no-op without prod env +
  tokens.** This is by design for tests and local dev — don't "fix" it.
- **Webhook signature is mandatory in production.** Requests failing the
  `x-line-signature` HMAC check get a 403 before any handler runs.
- **Handler order is load-bearing.** Because the chain uses `||`, a misplaced
  handler can shadow others. `talkHandler` must remain last.
- The repo follows **semantic versioning** (`package.json` `version`); see
  `CHANGELOG.md` for history.
