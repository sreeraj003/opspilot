import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { parseEvents } from "@/services/chatService";
import {
  REPLY_ID,
  SESSION_ID,
  USER_MESSAGE_ID,
  makeArtifacts,
  makeMessagePage,
  makeOptions,
  makeReply,
  makeSession,
  makeSessionPage,
  makeUserMessage,
  sseBody,
  sseResponse,
} from "@/test/chatFixtures";
import { EXECUTION_ID, makeExecution } from "@/test/queryExecutionFixtures";
import { SCHEMA_ID } from "@/test/schemaFixtures";
import { errorResponse, jsonResponse, makeCurrentUser, renderRoute, routeFetch } from "@/test/utils";

const chatter = makeCurrentUser({ permissions: ["ai.chat.use"] });

type Handlers = Parameters<typeof routeFetch>[0];

function api(overrides: Handlers = {}) {
  return routeFetch({
    "GET /api/v1/chat/options": () => jsonResponse(makeOptions()),
    "GET /api/v1/chat/sessions": () => jsonResponse(makeSessionPage()),
    [`GET /api/v1/chat/sessions/${SESSION_ID}`]: () => jsonResponse(makeSession()),
    [`GET /api/v1/chat/sessions/${SESSION_ID}/messages`]: () => jsonResponse(makeMessagePage()),
    [`GET /api/v1/ai/sql/executions/${EXECUTION_ID}`]: () => jsonResponse(makeExecution({ execution_id: EXECUTION_ID })),
    "GET /api/v1/chat/search": () => jsonResponse({ items: [], total: 0, offset: 0, limit: 20 }),
    ...overrides,
  });
}

function posted(fetchImpl: ReturnType<typeof routeFetch>, suffix: string): Record<string, unknown>[] {
  return fetchImpl.mock.calls
    .filter(([url, init]) => init?.method === "POST" && String(url).split("?")[0]!.endsWith(suffix))
    .map(([, init]) => (init?.body ? JSON.parse(String(init.body)) : {}));
}

describe("parseEvents", () => {
  it("reads complete events and keeps the unfinished rest", () => {
    const text = sseBody([{ event_type: "understanding_question" }, { event_type: "generating_sql" }]);
    const cut = text.length - 10;
    const first = parseEvents(text.slice(0, cut));
    expect(first.events.map((e) => e.event_type)).toEqual(["understanding_question"]);
    const second = parseEvents(first.rest + text.slice(cut));
    expect(second.events.map((e) => e.sequence)).toEqual([2]);
    expect(second.rest).toBe("");
  });

  it("skips comments, retry lines and malformed data", () => {
    const { events } = parseEvents(": keep-alive\n\nretry: 2000\n\ndata: {not json\n\ndata: {\"sequence\":3,\"event_type\":\"completed\"}\r\n\r\n");
    expect(events.map((e) => e.sequence)).toEqual([3]);
  });
});

describe("ChatPage", () => {
  it("is in the navigation only for users who may use conversations", async () => {
    renderRoute("/", api(), chatter);
    expect(await screen.findByRole("link", { name: "Ask a question" })).toHaveAttribute("href", "/chat");
    expect(screen.getAllByRole("link", { name: "Conversations" }).length).toBeGreaterThan(0);
  });

  it("refuses the page without the permission", async () => {
    renderRoute("/chat", api(), makeCurrentUser({ permissions: [] }));
    expect(await screen.findByText(/do not have permission|not permitted|access/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New conversation" })).not.toBeInTheDocument();
  });

  it("starts a conversation about the data source", async () => {
    const fetchImpl = api({
      "POST /api/v1/chat/sessions": () => jsonResponse(makeSession({ title: "New conversation", message_count: 0 }), 201),
      [`GET /api/v1/chat/sessions/${SESSION_ID}/messages`]: () => jsonResponse(makeMessagePage([])),
    });
    const { router } = renderRoute("/chat", fetchImpl, chatter);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Start a conversation about Sales DB" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/chat/${SESSION_ID}`));
    expect(posted(fetchImpl, "/chat/sessions")[0]).toEqual({ schema_source_id: SCHEMA_ID });
    expect(await screen.findByText("Ask your first question")).toBeInTheDocument();
  });

  it("shows the conversation, the answer and how it was produced", async () => {
    const fetchImpl = api({ [`GET /api/v1/chat/messages/${REPLY_ID}/artifacts`]: () => jsonResponse(makeArtifacts()) });
    renderRoute(`/chat/${SESSION_ID}`, fetchImpl, chatter);
    const list = await screen.findByRole("list", { name: "Messages" });
    expect(within(list).getByText("Which regions have the highest revenue?", { selector: "p" })).toBeInTheDocument();
    expect(within(list).getByText("Kerala has the highest revenue at 125,000.50.")).toBeInTheDocument();
    // The latest reply's result opens through the Module 12 view.
    expect(await screen.findByRole("region", { name: "Execution result" })).toBeInTheDocument();

    await userEvent.setup().click(screen.getByText("How this was answered"));
    const steps = await screen.findByRole("list", { name: "How this reply was produced" });
    expect(within(steps).getByText("Approved for one run")).toBeInTheDocument();
    expect(within(steps).getByText("Your data permissions do not include viewing SQL.")).toBeInTheDocument();
    expect(within(steps).getByText("Your current permissions do not include this step.")).toBeInTheDocument();
    expect(within(steps).getByText(/succeeded · 3 rows/i)).toBeInTheDocument();
  });

  it("sends with Enter and keeps Shift+Enter for new lines", async () => {
    const fetchImpl = api({
      [`POST /api/v1/chat/sessions/${SESSION_ID}/messages`]: () =>
        jsonResponse({ user_message: makeUserMessage({ id: "u2", sequence_number: 3 }), assistant_message: makeReply({ id: "r2", status: "pending" }), replayed: false }, 202),
    });
    renderRoute(`/chat/${SESSION_ID}`, fetchImpl, chatter);
    const user = userEvent.setup();
    const input = await screen.findByLabelText("Your question");
    await user.type(input, "And by product?{Shift>}{Enter}{/Shift}only top 3");
    expect(posted(fetchImpl, "/messages")).toHaveLength(0);
    expect(input).toHaveValue("And by product?\nonly top 3");
    await user.type(input, "{Enter}");
    await waitFor(() => expect(posted(fetchImpl, "/messages")).toHaveLength(1));
    const body = posted(fetchImpl, "/messages")[0]!;
    expect(body.message).toBe("And by product?\nonly top 3");
    expect(body.reply_to_clarification).toBeNull();
    expect(String(body.client_message_id)).toMatch(/^[A-Za-z0-9_-]{8,64}$/);
    await waitFor(() => expect(input).toHaveValue(""));
  });

  it("shows the question in the conversation before the server has answered", async () => {
    let release: (value: Response) => void = () => undefined;
    const fetchImpl = api({
      [`POST /api/v1/chat/sessions/${SESSION_ID}/messages`]: () => new Promise<Response>((resolve) => (release = resolve)),
    });
    renderRoute(`/chat/${SESSION_ID}`, fetchImpl, chatter);
    const user = userEvent.setup();
    const input = await screen.findByLabelText("Your question");
    await user.type(input, "How many orders per status?{Enter}");

    const list = screen.getByRole("list", { name: "Messages" });
    expect(await within(list).findByText("How many orders per status?")).toBeInTheDocument();
    expect(input).toHaveValue("");

    release(jsonResponse({ user_message: makeUserMessage({ id: "u2", sequence_number: 3, content: "How many orders per status?" }), assistant_message: makeReply({ id: "r2", status: "pending" }), replayed: false }, 202));
    await waitFor(() => expect(posted(fetchImpl, "/messages")).toHaveLength(1));
  });

  it("puts the question back in the box when it could not be sent", async () => {
    const fetchImpl = api({
      [`POST /api/v1/chat/sessions/${SESSION_ID}/messages`]: () => errorResponse(409, "CHAT_SESSION_BUSY", "busy"),
    });
    renderRoute(`/chat/${SESSION_ID}`, fetchImpl, chatter);
    const input = await screen.findByLabelText("Your question");
    await userEvent.setup().type(input, "Next?{Enter}");
    await waitFor(() => expect(input).toHaveValue("Next?"));
    expect(within(screen.getByRole("list", { name: "Messages" })).queryByText("Next?")).not.toBeInTheDocument();
  });

  it("follows a reply's progress over the status stream", async () => {
    let finished = false;
    const fetchImpl = api({
      "GET /api/v1/chat/sessions": () => jsonResponse(makeSessionPage([makeSession({ processing: !finished })])),
      [`GET /api/v1/chat/sessions/${SESSION_ID}/messages`]: () =>
        jsonResponse(makeMessagePage([makeUserMessage(), finished ? makeReply() : makeReply({ status: "processing", stage: "generating_sql", content: "", execution_id: null, answer_id: null, actions: { can_cancel: true, can_retry: false, can_regenerate_answer: false } })])),
      [`GET /api/v1/chat/messages/${REPLY_ID}/events`]: () =>
        new Response(
          new ReadableStream({
            start(controller) {
              controller.enqueue(new TextEncoder().encode(sseBody([{ event_type: "understanding_question" }, { event_type: "validating_sql" }])));
              setTimeout(() => {
                finished = true;
                controller.enqueue(new TextEncoder().encode(sseBody([]).replace("retry: 2000\n\n", "") + `data: ${JSON.stringify({ id: `${REPLY_ID}:3`, message_id: REPLY_ID, sequence: 3, event_type: "completed", created_at: "2026-12-01T08:00:00Z", payload: {} })}\n\n`));
                controller.close();
              }, 50);
            },
          }),
          { status: 200, headers: { "Content-Type": "text/event-stream" } },
        ),
      [`GET /api/v1/chat/messages/${REPLY_ID}`]: () => jsonResponse(makeReply()),
    });
    renderRoute(`/chat/${SESSION_ID}`, fetchImpl, chatter);
    expect(await screen.findByText(/Checking it.s safe and within your access…/)).toBeInTheDocument();
    expect(screen.getByLabelText("Your question")).toBeDisabled();
    expect(await screen.findByText("Kerala has the highest revenue at 125,000.50.")).toBeInTheDocument();
    // The conversation list is refreshed when the reply finishes, so its "Working" badge clears.
    await waitFor(() => expect(screen.queryByText("Working")).not.toBeInTheDocument());
    const streamCalls = fetchImpl.mock.calls.filter(([url]) => String(url).includes("/events"));
    expect(String(streamCalls[0]![0])).toContain("after=0");
    expect((streamCalls[0]![1]?.headers as Record<string, string>).Accept).toBe("text/event-stream");
  });

  it("cancels a reply before its query runs", async () => {
    const fetchImpl = api({
      [`GET /api/v1/chat/sessions/${SESSION_ID}/messages`]: () =>
        jsonResponse(makeMessagePage([makeUserMessage(), makeReply({ status: "pending", stage: null, content: "", execution_id: null, answer_id: null, actions: { can_cancel: true, can_retry: false, can_regenerate_answer: false } })])),
      [`GET /api/v1/chat/messages/${REPLY_ID}/events`]: () => sseResponse([]),
      [`GET /api/v1/chat/messages/${REPLY_ID}`]: () => jsonResponse(makeReply({ status: "pending" })),
      [`POST /api/v1/chat/messages/${REPLY_ID}/cancel`]: () => jsonResponse(makeReply({ status: "cancelled", message_type: "error" })),
    });
    renderRoute(`/chat/${SESSION_ID}`, fetchImpl, chatter);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(posted(fetchImpl, "/cancel")).toHaveLength(1));
  });

  it("asks a clarification question and lets the user ask something else instead", async () => {
    const clarification = makeReply({
      status: "awaiting_clarification",
      message_type: "clarification",
      content: "Which measure do you mean by profit?",
      execution_id: null,
      answer_id: null,
      interpreted_question: null,
      actions: { can_cancel: false, can_retry: false, can_regenerate_answer: false },
      clarification: { question: "Which measure do you mean by profit?", round: 1, original_question: "What is our profit?", expires_at: "2026-12-01T09:00:00Z", options: [] },
    });
    const fetchImpl = api({
      [`GET /api/v1/chat/sessions/${SESSION_ID}/messages`]: () => jsonResponse(makeMessagePage([makeUserMessage({ content: "What is our profit?" }), clarification])),
      [`POST /api/v1/chat/sessions/${SESSION_ID}/messages`]: () =>
        jsonResponse({ user_message: makeUserMessage({ id: "u2" }), assistant_message: makeReply({ id: "r2", status: "pending" }), replayed: false }, 202),
    });
    renderRoute(`/chat/${SESSION_ID}`, fetchImpl, chatter);
    expect(await screen.findByText("Which measure do you mean by profit?")).toBeInTheDocument();
    expect(screen.getByText(/About: “What is our profit\?”/)).toBeInTheDocument();
    expect(screen.getByText("Your next message answers the clarification question.")).toBeInTheDocument();
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Your answer"), "Revenue minus cost{Enter}");
    await waitFor(() => expect(posted(fetchImpl, "/messages")[0]!.reply_to_clarification).toBe(true));

    await user.click(screen.getByRole("button", { name: "Ask something else instead" }));
    await user.type(screen.getByLabelText("Your question"), "Top regions?{Enter}");
    await waitFor(() => expect(posted(fetchImpl, "/messages")[1]!.reply_to_clarification).toBe(false));
  });

  it("explains an unknown outcome without offering to run it again", async () => {
    const failed = makeReply({
      status: "failed",
      message_type: "error",
      failure_category: "execution_outcome_unknown",
      content: "The company API did not confirm the result in time. The query may or may not have run; it was not retried automatically.",
      execution_id: null,
      answer_id: null,
      actions: { can_cancel: false, can_retry: false, can_regenerate_answer: false },
    });
    const fetchImpl = api({
      [`GET /api/v1/chat/sessions/${SESSION_ID}/messages`]: () => jsonResponse(makeMessagePage([makeUserMessage(), failed])),
    });
    renderRoute(`/chat/${SESSION_ID}`, fetchImpl, chatter);
    expect(await screen.findByText("Not sure it finished")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Ask again" })).not.toBeInTheDocument();
  });

  it("offers to write a failed answer again without running the query", async () => {
    const failed = makeReply({
      status: "failed",
      message_type: "error",
      failure_category: "answer_generation_failed",
      content: "The query ran, but the answer could not be written.",
      answer_id: null,
      actions: { can_cancel: false, can_retry: false, can_regenerate_answer: true },
    });
    const fetchImpl = api({
      [`GET /api/v1/chat/sessions/${SESSION_ID}/messages`]: () => jsonResponse(makeMessagePage([makeUserMessage(), failed])),
      [`POST /api/v1/chat/messages/${REPLY_ID}/regenerate-answer`]: () => jsonResponse(makeReply({ status: "pending" }), 202),
      [`GET /api/v1/chat/messages/${REPLY_ID}/events`]: () => sseResponse([]),
      [`GET /api/v1/chat/messages/${REPLY_ID}`]: () => jsonResponse(makeReply()),
    });
    renderRoute(`/chat/${SESSION_ID}`, fetchImpl, chatter);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Write the answer again" }));
    await waitFor(() => expect(posted(fetchImpl, "/regenerate-answer")).toHaveLength(1));
    expect(posted(fetchImpl, "/execute")).toHaveLength(0);
  });

  it("renders message text as text, never as HTML", async () => {
    const hostile = "<img src=x onerror=alert(1)> **bold**";
    const fetchImpl = api({
      [`GET /api/v1/chat/sessions/${SESSION_ID}/messages`]: () =>
        jsonResponse(makeMessagePage([makeUserMessage({ content: hostile }), makeReply({ content: hostile, execution_id: null })])),
    });
    const { container } = renderRoute(`/chat/${SESSION_ID}`, fetchImpl, chatter);
    expect((await screen.findAllByText(hostile)).length).toBe(2);
    expect(container.querySelector("img")).toBeNull();
  });

  it("shows withheld answers as withheld", async () => {
    const fetchImpl = api({
      [`GET /api/v1/chat/sessions/${SESSION_ID}/messages`]: () =>
        jsonResponse(makeMessagePage([makeUserMessage(), makeReply({ withheld: true, content: "This answer is no longer available to you because your data permissions changed.", execution_id: null, answer_id: null })])),
    });
    renderRoute(`/chat/${SESSION_ID}`, fetchImpl, chatter);
    expect(await screen.findByText("Answer withheld")).toBeInTheDocument();
    expect(screen.queryByText("Result, answer details and charts")).not.toBeInTheDocument();
  });

  it("keeps archived conversations read-only until restored", async () => {
    const fetchImpl = api({
      [`GET /api/v1/chat/sessions/${SESSION_ID}`]: () => jsonResponse(makeSession({ status: "archived", archived_at: "2026-12-01T09:00:00Z" })),
      [`PATCH /api/v1/chat/sessions/${SESSION_ID}`]: () => jsonResponse(makeSession()),
    });
    renderRoute(`/chat/${SESSION_ID}`, fetchImpl, chatter);
    expect(await screen.findByText("This conversation is archived")).toBeInTheDocument();
    expect(screen.queryByLabelText("Your question")).not.toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Restore conversation" }));
    await waitFor(() => {
      const patch = fetchImpl.mock.calls.find(([, init]) => init?.method === "PATCH");
      expect(JSON.parse(String(patch![1]!.body))).toEqual({ status: "active" });
    });
  });

  it("deletes a conversation after confirmation", async () => {
    const fetchImpl = api({
      [`DELETE /api/v1/chat/sessions/${SESSION_ID}`]: () => new Response(null, { status: 204 }),
    });
    const { router } = renderRoute(`/chat/${SESSION_ID}`, fetchImpl, chatter);
    const user = userEvent.setup();
    const [menu] = await screen.findAllByRole("button", { name: "Actions for Revenue by region" });
    await user.click(menu!);
    await user.click(await screen.findByRole("menuitem", { name: "Delete" }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/chat"));
  });

  it("reports a missing conversation", async () => {
    const fetchImpl = api({
      [`GET /api/v1/chat/sessions/${SESSION_ID}`]: () => errorResponse(404, "CHAT_SESSION_NOT_FOUND", "The conversation was not found."),
    });
    renderRoute(`/chat/${SESSION_ID}`, fetchImpl, chatter);
    expect(await screen.findByText("This conversation does not exist or was deleted.")).toBeInTheDocument();
  });

  it("tells the user when the previous question is still being answered", async () => {
    const fetchImpl = api({
      [`POST /api/v1/chat/sessions/${SESSION_ID}/messages`]: () => errorResponse(409, "CHAT_SESSION_BUSY", "busy"),
    });
    renderRoute(`/chat/${SESSION_ID}`, fetchImpl, chatter);
    await userEvent.setup().type(await screen.findByLabelText("Your question"), "Next?{Enter}");
    expect(await screen.findByText(/still answering your previous question/)).toBeInTheDocument();
    expect(USER_MESSAGE_ID).toBeTruthy();
  });
});
