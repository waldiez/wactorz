/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * A question its agent closed: no answer is wanted any more. Its reason sits
 * where an answer would, so every place that shows a question says it closed,
 * and why, rather than showing the reason as a pick.
 */
import { describe, it, expect, vi, afterEach } from "vitest";
import { answerFeedItem } from "../agents/mapping";
import { ChatLog } from "../chat/chatLog";
import { emit, Listeners } from "../events";
import { questionMessage } from "../io/openQuestions";
import { normaliseQuestion } from "../io/ServerEventRouter";
import { CLOSED_INDEX, type ChatMessage, type LedgerQuestion } from "../types/agent";
import { ChatAnswers } from "../ui/chat/chatAnswers";
import { buildOptions, buildWordsLink } from "../ui/chat/chatThread";
import { answeredCard } from "../ui/inbox/questionCard";

const listeners = new Listeners();
afterEach(() => listeners.off());

const closedQuestion: LedgerQuestion = {
    id: "q1",
    agent_id: "flow-id",
    agent: "flow",
    text: "Go on?",
    options: ["yes", "no"],
    answer: "yes",
    closed: true,
    answer_channel: "flow",
    answered_at: 1_700_000_100,
};

/** The same question, answered by a person rather than closed. */
const answeredQuestion: LedgerQuestion = {
    id: "q1",
    agent_id: "flow-id",
    agent: "flow",
    text: "Go on?",
    options: ["yes", "no"],
    answer: "yes",
    answer_channel: "telegram",
    answered_at: 1_700_000_100,
};

function asked(over: Partial<ChatMessage> = {}): ChatMessage {
    return {
        id: "q1",
        from: "flow",
        to: "user",
        agentId: "flow-id",
        threadId: "flow-id",
        content: "Go on?",
        timestampMs: 1,
        options: ["yes", "no"],
        ...over,
    };
}

describe("a question its agent closed", () => {
    it("is read from a book or the ledger as closed", () => {
        const record = {
            id: "q1",
            text: "Go on?",
            options: ["yes"],
            answer: "done",
            answer_index: CLOSED_INDEX,
        };

        expect(normaliseQuestion(record, "a", "flow")?.closed).toBe(true);
        expect(normaliseQuestion({ ...record, answer_index: 0 }, "a", "flow")?.closed).toBeUndefined();
    });

    it("becomes a chat message marked closed", () => {
        const msg = questionMessage(closedQuestion);

        expect(msg.answer).toBe("yes");
        expect(msg.answerClosed).toBe(true);
        expect(questionMessage(answeredQuestion).answerClosed).toBeUndefined();
    });

    it("is marked closed in the chat when the close arrives", () => {
        const log = new ChatLog();
        log.add(asked());
        new ChatAnswers({ log, redrawThread: vi.fn(), redrawSidebar: vi.fn(), send: vi.fn() }).wire(
            listeners,
        );

        emit("af-answered", { id: "q1", option: "the run ended", closed: true });

        expect(log.get("q1")).toMatchObject({ answer: "the run ended", answerClosed: true });
    });

    it("closed while the page was away is marked closed when the ledger says so", () => {
        const log = new ChatLog();
        log.add(asked());

        log.reconcile([], [asked({ answer: "the run ended", answerClosed: true })]);

        expect(log.get("q1")).toMatchObject({ answer: "the run ended", answerClosed: true });
    });

    it("shows its buttons off, none picked, and says it closed, even for a reason that reads as an option", () => {
        const shown = buildOptions(asked({ answer: "yes", answerClosed: true }));

        const buttons = [...shown.querySelectorAll("button")];
        expect(buttons.every(b => b.disabled)).toBe(true);
        expect(buttons.some(b => b.getAttribute("aria-pressed") === "true")).toBe(false);
        expect(shown.textContent).toContain("Closed: yes");
    });

    it("asked for words, says it closed where the answer would be", () => {
        const shown = buildWordsLink(
            asked({ options: [], freeText: true, answer: "timed out", answerClosed: true }),
        );

        expect(shown.textContent).toBe("Closed: timed out");
        expect(shown.querySelector("a")).toBeNull();
    });

    it("says in the Inbox that it closed and why, not where it was answered", () => {
        const card = answeredCard(closedQuestion, "flow", document.createElement("span"));

        const outcome = card.querySelector(".af-inbox-answer")?.textContent;
        expect(outcome).toBe("Closed: yes");
    });

    it("is a feed row saying it closed", () => {
        const row = answerFeedItem({
            id: "q1",
            agentId: "a1",
            option: "the run ended",
            index: CLOSED_INDEX,
            channel: "flow",
            timestampMs: 7,
        });

        expect(row.label).toBe("closed: the run ended");
    });
});

describe("a question a person answered", () => {
    it("still shows the pick, pressed", () => {
        const shown = buildOptions(asked({ answer: "yes" }));

        const picked = [...shown.querySelectorAll("button")].filter(
            b => b.getAttribute("aria-pressed") === "true",
        );
        expect(picked.map(b => b.textContent)).toEqual(["yes"]);
        expect(shown.textContent).not.toContain("Closed");
    });

    it("says in the Inbox where it was answered", () => {
        const card = answeredCard(answeredQuestion, "flow", document.createElement("span"));

        expect(card.querySelector(".af-inbox-answer")?.textContent).toBe("Answered: yes (on telegram)");
    });
});
