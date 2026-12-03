# Conversations (Module 14)

Conversations let a person ask questions about the company's data in a chat, follow up on earlier answers
("and by product?", "the same for last month") and answer clarification questions, while every question still goes
through the complete, unchanged pipeline:

```
user message
  └─ ConversationOrchestrator (background task, own database session)
       1. the user and their current permissions (ai.chat.use + the step's own permission, re-read before each step)
       2. the conversation's data source (active, current schema version)
       3. a pending clarification (answered, expired or set aside)
       4. limited conversation context (follow-up detection, earlier interpretations still permitted)
       5. Module 09  question understanding        -> a new BusinessIntent
       6. Module 10  SQL generation                -> candidate SQL (never executed as such)
       7. Module 11  security validation           -> a new single-use approval, or a stop
       8. Module 12  execution of that approval    -> the result (never re-run when the outcome is unknown)
       9. Module 13  answer from the stored result -> the answer text of the reply
      10. Module 15  chart recommendation          -> chart types (optional)
      11. final message, status and artifact references
```

The chat does not generate, validate or execute SQL itself, does not keep results, and never reuses an approval,
execution or authorization from an earlier turn: there is no code path that takes one from the conversation. Route
handlers only persist the message and schedule the turn; the orchestrator calls the modules' own services.

## Data model

| Table | Holds |
| --- | --- |
| `chat_sessions` | one conversation: owner, title, data source, `active` / `archived` / `deleted`, `last_message_at` |
| `chat_messages` | ordered messages (`sequence_number` without gaps), role, type, status, current stage, failure category, correlation id, a small `details` document (interpreted question, follow-up decision, pipeline ids, clarification state) |
| `chat_message_artifacts` | references to the module records behind a reply (`business_intent`, `sql_generation`, `security_validation`, `query_execution`, `business_answer`, `chart_data`): ids and a few status fields, never copies of SQL, rows or answers |
| `chat_message_events` | the status events of a reply (the SSE stream replays them) |
| `chat_events` | the conversation audit log (append-only, protected by the `audit_records_protect` trigger) |

Message lifecycle: the user message is stored `completed`; the assistant message starts `pending`, becomes
`processing`, and ends `completed`, `awaiting_clarification`, `failed` or `cancelled`. Both messages are written in
one transaction while the conversation row is locked, so sequence numbers have no gaps or duplicates. A partial unique
index allows **one unfinished reply per conversation** (a concurrent send gets `409 CHAT_SESSION_BUSY`), and another
makes `client_message_id` idempotent: resending the same request returns the stored pair (`replayed: true`) and
starts nothing.

Migration: `2026_12_01_0015_create_conversation_tables.py` (also seeds the `ai.chat.use` permission and grants it to
the Administrator role).

## API (under `/api/v1/chat`, permission `ai.chat.use`)

| Method and path | Purpose |
| --- | --- |
| `GET /options` | active data sources and the message length limit |
| `POST /sessions` | start a conversation about one data source (`201`) |
| `GET /sessions?status=active\|archived\|all&search=&offset=&limit=` | your conversations, most recent activity first; `search` matches titles and message text |
| `GET /sessions/{id}` | one conversation |
| `PATCH /sessions/{id}` | rename (`title`), archive (`status: archived`) or restore (`status: active`) |
| `DELETE /sessions/{id}` | delete (`204`); removed from the database at the next sweep |
| `POST /sessions/{id}/messages` | ask a question or answer a clarification (`202`); body `{message, client_message_id?, reply_to_clarification?}` |
| `GET /sessions/{id}/messages?before=&after=&limit=` | messages in order; `before` pages back, `after` reads new ones |
| `GET /messages/{id}` | one message |
| `GET /messages/{id}/artifacts` | the module records behind a reply, resolved now with your current permissions |
| `GET /messages/{id}/events?after=` | status events as Server-Sent Events (also resumes from `Last-Event-ID`) |
| `POST /messages/{id}/cancel` | cancel a reply before its query is sent to the company API |
| `POST /messages/{id}/regenerate-answer` | write the answer again from the stored result (`202`; the query is not run again) |
| `GET /search?q=` | search your message history (PostgreSQL full-text, prefix matching) |

Requests take text, ids and filters only. Unknown fields are refused (`422`), so a client cannot send SQL, rows,
intents or approvals. Conversations are private: every lookup filters by the owner, and another user's ids answer
`404`, administrators included.

Rate limits: `CHAT_RATE_LIMIT_PER_USER` messages per minute (default 10), plus the modules' own per-user limits for
understanding, SQL generation, validation, execution and answers, which conversations share with the module pages.

## Status stream

The reply runs as a background task on the API process (`ConversationRunner`). Its progress is stored as events and
pushed to `GET /messages/{id}/events`:

`message_received`, `understanding_question`, `clarification_required`, `generating_sql`, `validating_sql`,
`executing_query`, `generating_answer`, `completed`, `failed`, `cancelled`.

Each event has a sequence number; reconnecting with `?after=N` or the `Last-Event-ID` header replays only what was
missed. The stream ends when the reply is finished, or after `CHAT_STREAM_MAX_SECONDS` (the client reconnects).
Events carry stage names and statuses only: never SQL, rows or answer text. **Disconnecting never cancels or changes a
reply**: it runs to its end and the outcome is in the database whether or not anyone is watching. The web interface
streams with `fetch` (so the bearer token is sent), reconnects with backoff, and polls the message list when no stream
is connected.

## Cancellation

A reply can be cancelled while it is pending or in the understanding, SQL generation or validation stage. The cancel
endpoint and the orchestrator lock the message row at the last point before execution, so a cancellation is either
honoured there or refused (`409 CHAT_MESSAGE_NOT_CANCELLABLE`): once the query may have been sent, it cannot be
cancelled.

## Follow-up questions and context

`classify_follow_up` looks for wording that refers to the conversation (pronouns such as "it", "them", "those",
"that"; references such as "the same period", "previous month", "that category"; continuations such as "and by
product?", "what about Goa?"; questions that are incomplete on their own such as "which region had the most?", "why is
Kerala so low?", "show it as a monthly trend"; very short messages). The first question of a conversation never has
context.

The detection is a hint, not a gate. `ConversationContextBuilder` collects the earlier **completed** replies younger
than `CHAT_CONTEXT_MAX_AGE_MINUTES` (default 1440) and loads their stored `BusinessIntent` (same owner, same data source
and schema version), then:

- a message with follow-up wording always gets the context, marked `probably_follow_up`;
- any other message gets it too while the newest turn is under an hour old, marked `probably_new_question`: the model
  uses it only if the question cannot stand alone, and reports `uses_conversation`. The reply gets the "Follow-up"
  badge when it did.

### What the model sees (token budget)

The full chat is never sent. The context is a compact, rolling summary built from data already stored, with no extra
model call:

| Part | Content | Size |
| --- | --- | --- |
| `previous_turns` | the newest `CHAT_CONTEXT_MAX_TURNS` (default 3) questions with their validated interpretation (metrics, breakdowns, filters, period, sorting, limit; empty fields omitted) | ~300 characters each |
| `answer_ranked` | on the newest turn only: the names its answer ranked, top first ("Kerala", "Goa"), so "the second one" can be resolved. Never figures | a few words |
| `earlier_questions` | up to 6 older questions, one line each (their standalone wording) | ~60 characters each |

Everything is capped by `CHAT_CONTEXT_MAX_CHARS` (default 4000); newest parts are kept first. In a typical seven-message
conversation the section stays around 1,500 characters (about 400 tokens), where sending the chat would grow with
every answer. A model-written summary was not used: it would add a model call (and its delay) to every message and a
second place for mistakes, while the stored interpretations already are a precise summary of what was asked.

Inside Module 09, each earlier interpretation is filtered by the user's **current** permissions: a turn whose measure
is now restricted is dropped, restricted columns are removed, and ranked names are left out unless the newest turn is
still fully permitted. A follow-up may keep the earlier period ("break that down by region" after "revenue last
month"): its time expression may be copied from the earlier questions in the context, and is then resolved and
validated as usual.

What the context never contains: answer text or figures, result tables, SQL, approvals, prompts, credentials, or
anything of failed turns. There is no retrieval, no embeddings and no vector store.

Every turn, follow-up or not, produces a new intent, a new generation, a new validation and approval, and a new
execution. Old results are never treated as current.

## Clarification

When Module 09 or 10 needs more information, the reply becomes a `clarification` message in status
`awaiting_clarification` with the question, its round, the original question and an expiry
(`CHAT_CLARIFICATION_TTL_MINUTES`, default 60).

- The user's next message answers it (unless the request says `reply_to_clarification: false`, the interface's "Ask
  something else instead"). The orchestrator combines the original question with all answers ("original — answer 1 —
  answer 2"), passes the answered clarification keys to Module 09 so the same question is never asked twice, and
  gives Module 09 the exchanges in the conversation section.
- Up to `CHAT_MAX_CLARIFICATION_ROUNDS` (default 3); one more ends the turn as `clarification_unresolved`.
- An expired question is closed (`cancelled`, `clarification_expired`) and the next message is a new question.

## Failures and recovery

Every stage that does not succeed ends the turn with a controlled message; nothing after it runs.

| Failure category | When | Ask again? |
| --- | --- | --- |
| `permission_denied` | a step's permission is missing now | after access is granted |
| `intent_rejected`, `access_denied` | the question cannot be interpreted, or needs data the user may not query | yes |
| `clarification_unresolved`, `clarification_expired` | too many rounds, or the question expired | yes |
| `sql_generation_failed`, `sql_rejected` | Module 10 produced nothing usable; Module 11 blocked the query (its user-facing summary is shown) | yes |
| `approval_expired`, `connector_unavailable`, `rate_limited`, `provider_unavailable` | as named | yes |
| `execution_failed` | the company API reported an error | yes |
| `execution_outcome_unknown` | the company API did not confirm the result (timeout, lost connection, crash while executing) | **never automatically**; the user decides |
| `answer_generation_failed` | the query ran but the answer could not be written | "Write the answer again" regenerates from the stored result |
| `result_unavailable` | the result expired or is no longer permitted | yes |
| `interrupted`, `internal_error` | the process stopped, or an unexpected error | yes |

**Answer regeneration** (`POST /messages/{id}/regenerate-answer`) uses Module 13 (`generate_answer` when no answer
exists, `regenerate` otherwise, with Module 13's per-result limit). The query is never executed again.

**Housekeeping sweep** (`CHAT_SWEEP_INTERVAL_SECONDS`, default 60; 0 turns it off): a reply still pending or
processing after `CHAT_PROCESSING_TIMEOUT_SECONDS` (default 600) is marked failed: `execution_outcome_unknown` if it
stopped while executing, otherwise `interrupted`. Nothing is re-run. Replies the process is working on are skipped.

## Retention (Module 17)

Installation settings › Retention › **Conversation retention** (`retention.conversation_retention_days`, 1 to 3650
days, empty keeps conversations until their owner deletes them). The sweep removes:

- conversations the user deleted, at the next run;
- with a retention period, every conversation whose last activity is older than it.

Messages, artifact references and status events go with their conversation; the module records they point to
(intents, generations, executions, results, answers, charts) follow their own retention. A conversation that is
answering is never removed. The audit log (`chat_events`) is kept and records each removal with its count.

## Security

- Ownership on every read and write; `404` for other users' conversations.
- Current permissions re-read before every step; answer text, interpreted question and pipeline ids of a reply are
  withheld when Module 12's delivery decision says the viewer may no longer see its result (search hides such matches
  too).
- Artifacts are resolved on each read through the owning module with the viewer's current permissions (SQL only with
  `allow_sql_view`; Module 11's user-facing summary, never internal rules).
- Text is validated (length, control characters) and rendered as text by the interface, never as HTML.
- Prompt injection in a message cannot skip a step: whatever the model writes is still validated by Module 11 before
  anything runs.
- The audit log and the application logs hold ids, stages, statuses, durations and categories: never the question
  text, answers, rows, prompts or credentials. The message's correlation id is the request id of every module record
  of the turn, so one id finds the whole trail.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `CHAT_MAX_MESSAGE_CHARS` | 1000 | longest message |
| `CHAT_RATE_LIMIT_PER_USER` | 10 | messages per user per minute |
| `CHAT_CONTEXT_MAX_TURNS` | 3 | earlier turns a follow-up may use (0 turns context off) |
| `CHAT_CONTEXT_MAX_CHARS` | 4000 | size of the conversation section of the prompt |
| `CHAT_CONTEXT_MAX_AGE_MINUTES` | 1440 | older turns are not used as context |
| `CHAT_CLARIFICATION_TTL_MINUTES` | 60 | how long a clarification question can be answered |
| `CHAT_MAX_CLARIFICATION_ROUNDS` | 3 | clarification questions per original question |
| `CHAT_PROCESSING_TIMEOUT_SECONDS` | 600 | after this, an unfinished reply is marked failed by the sweep |
| `CHAT_SWEEP_INTERVAL_SECONDS` | 60 | housekeeping interval (0 = off) |
| `CHAT_STREAM_MAX_SECONDS` | 300 | one status stream's longest life (the client reconnects) |
| `CHAT_MAX_SESSIONS_PER_USER` | 500 | conversations one user may keep |

## Web interface

**Conversations** in the sidebar (permission `ai.chat.use`), also "Ask a question" on the home page:

- conversation list with search (titles and message text), active / archived views, rename, archive, restore and
  delete; a drawer on small screens;
- composer: Enter sends, Shift+Enter adds a line, length counter; disabled while a reply is being prepared;
- live progress of the current step, with Cancel while it is still possible;
- clarification questions with the original question and expiry, and "Ask something else instead";
- each reply shows the interpreted question and the answer, then "Result, answer details and charts" (the Module 12
  result view with the Module 13 answer, Module 15 charts and Module 16 export, exactly as on the execution page) and
  "How this was answered" (the artifacts as the viewer may see them now);
- failures with their category, "Ask again" when safe, "Write the answer again" after an answer failure, and an
  explicit "Outcome unknown" that offers nothing to re-run.

## Example: a multi-turn conversation

The analyst holds `ai.chat.use` and the pipeline permissions, with a data permission limited to the Kerala region.

**1. "Which regions have the highest revenue?"**

`POST /sessions/{id}/messages` answers `202` with the user message (sequence 1) and a pending reply (sequence 2).
The stream shows `message_received → understanding_question → generating_sql → validating_sql → executing_query →
generating_answer → completed`. Module 11 adds the Kerala row filter the model left out; Module 12 runs the approved
query once. The reply reads "Kerala has the highest revenue at 125,000.50…", and its artifacts reference intent `I1`,
generation `G1`, validation `V1`, execution `E1`, answer `A1` and the chart recommendation.

**2. "And only the top three of them?"**

Classified as a follow-up (continuation, pronoun). Module 09 receives the first question and its interpretation
(revenue by region, sorted descending) and writes the standalone question "Which three regions have the highest
revenue?". A **new** intent `I2`, generation `G2`, validation `V2` with a new approval, and execution `E2` follow.
Approval 1 is spent; nothing of turn 1 is reused. The first answer's text was not in the prompt.

**3. "What is our profit?"**

Module 09 finds no definition of profit and asks which measure is meant (its own clarification question). The reply is `awaiting_clarification`, round 1, expiring in 60 minutes. Nothing was generated or run.

**4. "Revenue: the sum of order totals"**

Answers the clarification. Module 09 receives "What is our profit — Revenue: the sum of order totals", the exchange in
the conversation section and the answered clarification key, interprets it, and the pipeline runs as in turn 1. The
clarification message is closed (`completed`).

**5. "Write the answer again"** (on turn 4)

`POST /messages/{id}/regenerate-answer` re-reads the stored result `E4` through Module 13 and writes answer `A4b`.
The company API is not called.

**If the connection had dropped during turn 2's execution**, the reply would end `execution_outcome_unknown` with
the correlation id for the company API team, offer no retry, and the sweep would never run it again.
