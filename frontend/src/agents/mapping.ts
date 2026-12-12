/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * Pure mappers from server payloads to UI models.
 *
 * - `toAgentInfo` / `buildMetricsUpdate`: WS state-patch / MQTT metrics → {@link AgentInfo}.
 * - `mapLogFeedItem`: a WS `log_feed` entry → an {@link FeedItem} (or null to drop).
 * - the `*FeedItem` builders near the end: live MQTT event payloads → {@link FeedItem}
 *   (the real-time counterpart of the WS `log_feed` replay above).
 *
 * Kept free of DOM / side effects so they are trivially unit-testable.
 */
import type {
    AgentInfo,
    AlertPayload,
    AnswerPayload,
    ChatMessage,
    HeartbeatPayload,
    LogPayload,
    MetricsPayload,
    NodeHeartbeatPayload,
    QaFlagPayload,
    SpawnPayload,
} from "../types/agent";
import { CLOSED_INDEX } from "../types/agent";
import type { StatePatchAgent, LogFeedItem } from "../types/ws";
import type { FeedItem } from "../types/feed";
import type { ChatHandler } from "../io/WSClient";
import { uid } from "../ids";
import { avatarField } from "./avatarSpec";
import { nameFromWid, resolveAgentName } from "./naming";
import { parseAgentState } from "./states";

// --- untrusted-payload field coercers (raw MQTT JSON) -------------------------
/** Coerce to a plain object; null/primitive payloads become `{}`. */
function asObj(p: unknown): Record<string, unknown> {
    return p !== null && typeof p === "object" ? (p as Record<string, unknown>) : {};
}
/** A string value, or "" when not a string. */
function asStr(v: unknown): string {
    return typeof v === "string" ? v : "";
}
/** A finite number, or undefined otherwise. */
function asNum(v: unknown): number | undefined {
    return typeof v === "number" && Number.isFinite(v) ? v : undefined;
}

/** Build an {@link AgentInfo} from a WS state-patch agent (caller ensures `agent_id`). */
export function toAgentInfo(a: StatePatchAgent): AgentInfo {
    const update: AgentInfo = {
        id: a.agent_id,
        name: resolveAgentName(a.name, a.agent_id),
        state: parseAgentState(a.state ?? a.status),
        protected: a.protected ?? false,
        essential: a.essential ?? false,
        ...avatarField(a.avatar),
    };
    if (a.messages_processed != null) {
        update.messagesProcessed = a.messages_processed;
    }
    if (a.cost_usd != null) {
        update.costUsd = a.cost_usd;
    }
    if (a.uptime != null) {
        update.uptime = a.uptime;
    }
    if (a.cpu != null) {
        update.cpu = a.cpu;
    }
    if (a.mem != null) {
        update.mem = a.mem;
    }
    if (a.task != null) {
        update.task = a.task;
    }
    if (a.agent_type != null) {
        update.agentType = a.agent_type;
    }
    // Remote agents aren't in the /api/actors REST list; the node marks them so the
    // REST reconcile doesn't evict them (see AgentStore.reconcileAgents).
    if (a.node != null) {
        update.node = a.node;
    }
    return update;
}

/**
 * Live actor list from `/api/actors` → store-ready agents: drop those the
 * deletion guard still suppresses and resolve a display name for each.
 */
export function reconcileActorList(actors: AgentInfo[], isDeleted: (id: string) => boolean): AgentInfo[] {
    // The list is the server's JSON, typed but never checked: its state is read
    // like every other path's, or a "failed" there would show as itself, green.
    return actors
        .filter(a => !isDeleted(a.id))
        .map(a => {
            const { avatar: said, ...rest } = a;
            return {
                ...rest,
                name: resolveAgentName(a.name, a.id),
                state: parseAgentState(a.state),
                ...avatarField(said),
            };
        });
}

/**
 * Merge cost/message/uptime metrics onto an existing agent, preserving its
 * identity/state and copying only the fields the payload actually carries
 * (so `exactOptionalPropertyTypes` stays happy and undefined never clobbers).
 */
export function buildMetricsUpdate(p: MetricsPayload, existing: AgentInfo): AgentInfo {
    const update: AgentInfo = {
        id: p.agentId,
        name: existing.name,
        state: existing.state,
        protected: existing.protected,
    };
    if (existing.essential !== undefined) {
        update.essential = existing.essential;
    }
    if (p.messagesProcessed !== undefined) {
        update.messagesProcessed = p.messagesProcessed;
    }
    if (p.costUsd !== undefined) {
        update.costUsd = p.costUsd;
    }
    if (p.inputTokens !== undefined) {
        update.inputTokens = p.inputTokens;
    }
    if (p.outputTokens !== undefined) {
        update.outputTokens = p.outputTokens;
    }
    if (p.uptime !== undefined) {
        update.uptime = p.uptime;
    }
    return update;
}

interface FeedCtx {
    agentName: string;
    ts: number;
}

/** Per-`type` builders for log-feed entries; missing types are dropped. */
const FEED_MAPPERS: Record<string, (item: LogFeedItem, ctx: FeedCtx) => FeedItem | null> = {
    spawned: (item, { agentName, ts }) => ({
        type: "spawn",
        label: `spawned (${item.agentType ?? item.agent_type ?? "agent"})`,
        agentName: item.agentName ?? item.name ?? agentName,
        timestamp: ts,
    }),
    completed: (_item, { agentName, ts }) => completedFeedItem({ agentName }, ts),
    log: (item, { agentName, ts }) => {
        const msg = item.message ?? item.text ?? "";
        return msg ? { type: "chat", label: msg, agentName, timestamp: ts } : null;
    },
    status: (item, { agentName, ts }) =>
        (item.status?.["state"] as string | undefined) === "stopped"
            ? stoppedFeedItem({ agentName }, ts)
            : null,
    alert: (item, { agentName, ts }) => ({
        type: alertKind(item.severity),
        label: item.message ?? "",
        agentName: item.name ?? agentName,
        timestamp: ts,
    }),
    answer: (item, { agentName, ts }) =>
        item.option
            ? {
                  type: "chat",
                  label: answerLabel(item.option, item.index),
                  agentName,
                  timestamp: ts,
                  role: "user",
              }
            : null,
};

/**
 * Build an `agent_id → friendly name` index from a log_feed batch.
 *
 * Many entries (notably `log`) carry only the agent's id; the friendly name
 * arrives on the `spawned` entry for the same agent. Scanning the whole batch
 * first lets us attribute those nameless entries on reload, when no live MQTT
 * spawn event is available to populate the store.
 */
export function buildNameIndex(items: LogFeedItem[]): Map<string, string> {
    const index = new Map<string, string>();
    for (const item of items) {
        const id = item.agent_id;
        const name = item.name ?? item.agentName;
        if (id && name) {
            index.set(id, resolveAgentName(name, id));
        }
    }
    return index;
}

/**
 * Map a WS `log_feed` entry to a feed item, or null when it should be dropped.
 *
 * `resolveName` supplies a friendly name for entries that carry only an id
 * (see {@link buildNameIndex}); it typically combines the batch index with the
 * live store. Falls back to the id-derived name only when nothing else resolves.
 */
export function mapLogFeedItem(
    item: LogFeedItem,
    resolveName?: (agentId: string) => string | undefined,
): FeedItem | null {
    const agentId = item.agent_id ?? "";
    const resolved = item.name ?? item.agentName ?? resolveName?.(agentId);
    const agentName = resolved ?? (nameFromWid(agentId) || agentId.slice(0, 8) || "system");
    const ts = item.timestamp ? item.timestamp * 1000 : Date.now();
    return FEED_MAPPERS[item.type]?.(item, { agentName, ts }) ?? null;
}

/** High-water mark for log_feed replay, advanced in place by {@link selectLogFeedReplay}. */
export interface LogFeedReplayState {
    maxTs: number;
    initialized: boolean;
}

/**
 * Decide which `log_feed` items to (re)push, advancing `state` in place.
 *
 * The first batch replays the whole backlog (it happened before the browser
 * connected — MQTT won't re-deliver it). Later batches emit only items newer
 * than the high-water mark; the mark is still advanced even when nothing is
 * pushed, so a reconnect doesn't replay the backlog. While direct MQTT is live
 * it already delivers these events, so we skip (but keep advancing the mark).
 * Returned items are oldest-first and exclude entries that don't map to a feed.
 */
export function selectLogFeedReplay(
    items: LogFeedItem[],
    state: LogFeedReplayState,
    mqttLive: boolean,
    resolveName?: (agentId: string) => string | undefined,
): FeedItem[] {
    const toFeed = (subset: LogFeedItem[]): FeedItem[] =>
        [...subset]
            .reverse()
            .map(item => mapLogFeedItem(item, resolveName))
            .filter((f): f is FeedItem => f !== null);

    if (!state.initialized) {
        state.initialized = true;
        state.maxTs = items.length ? Math.max(...items.map(i => i.timestamp ?? 0)) : 0;
        return toFeed(items);
    }

    const newItems = items.filter(item => (item.timestamp ?? 0) > state.maxTs);
    if (newItems.length) {
        state.maxTs = Math.max(...newItems.map(i => i.timestamp ?? 0));
    }
    return mqttLive ? [] : toFeed(newItems);
}

// ── Live MQTT event payloads → feed rows ───────────────────────────────────
// Real-time counterpart of the `log_feed` replay above (which maps the same
// events from the server's stored shape, via FEED_MAPPERS).

/** Feed row for a heartbeat tick. */
export function heartbeatFeedItem(p: HeartbeatPayload): FeedItem {
    return { type: "heartbeat", label: "heartbeat", agentName: p.agentName, timestamp: p.timestampMs };
}

/** Display agent type — falls back to "agent" when the normaliser yields "". */
export function spawnTypeLabel(p: SpawnPayload): string {
    return p.agentType || "agent";
}

/** Feed row for a spawn. */
export function spawnFeedItem(p: SpawnPayload): FeedItem {
    return {
        type: "spawn",
        label: `spawned (${spawnTypeLabel(p)})`,
        agentName: p.agentName,
        timestamp: p.timestampMs,
    };
}

/**
 * Severity → alert kind, used for BOTH feed rows and toasts (and the WS log_feed
 * alert mapper). "error" and "critical" are both errors — critical is the most
 * severe level, never a mere warning; everything else is a warning. Single source
 * so the feed and toast can't disagree on a severity (they once did for "critical").
 */
export function alertKind(severity: string | undefined): "alert-error" | "alert-warning" {
    return severity === "error" || severity === "critical" ? "alert-error" : "alert-warning";
}

/** Feed row for a live alert (message/agent default to ""/"system"). */
export function alertFeedItem(p: AlertPayload): FeedItem {
    return {
        type: alertKind(p.severity),
        label: p.message ?? "",
        agentName: p.agentName ?? "system",
        timestamp: p.timestampMs,
    };
}

/** A raw `/api/feed` row (server sends Unix *seconds*) → a chat feed row. */
export function feedSeedItem(raw: {
    label: string;
    agentName: string;
    timestamp?: number;
    role?: string;
}): FeedItem {
    return {
        type: "chat",
        label: raw.label,
        agentName: raw.agentName,
        timestamp: raw.timestamp ? raw.timestamp * 1000 : Date.now(),
        role: raw.role,
    };
}

/** Feed row for a chat message: its words, and whom it was to when that is not the person. */
export function chatFeedItem(msg: ChatMessage): FeedItem {
    return {
        type: "chat",
        label: msg.to && msg.to !== "user" ? `→ ${msg.to}: ${msg.content}` : msg.content,
        agentName: msg.from,
        timestamp: msg.timestampMs,
    };
}

/** How the feed names an answer: the pick, and where it was made when known, or that the
 *  question's agent closed it and why. The same live and on a replay. */
export function answerLabel(option: string, index?: number, channel?: string): string {
    if (index === CLOSED_INDEX) {
        return `closed: ${option}`;
    }
    return channel ? `✓ ${option} (${channel})` : `✓ ${option}`;
}

/** Feed row for a person's answer to a question an agent asked, or the agent closing it. */
export function answerFeedItem(answer: AnswerPayload): FeedItem {
    return {
        type: "chat",
        label: answerLabel(answer.option, answer.index, answer.channel),
        agentName: answer.agentId,
        timestamp: answer.timestampMs,
        role: "user",
    };
}

/** Feed row when an agent reports stopped. */
export function stoppedFeedItem(p: { agentName: string }, now = Date.now()): FeedItem {
    return { type: "stopped", label: "stopped", agentName: p.agentName, timestamp: now };
}

/** Feed row for a QA safety flag. */
export function qaFlagFeedItem(p: QaFlagPayload): FeedItem {
    return {
        type: "qa-flag",
        label: `[${p.category}] ${p.excerpt}`,
        agentName: `qa-agent ← ${p.from}`,
        timestamp: p.timestampMs,
    };
}

/** Text of a log entry, preferring `message` then `text` (empty when neither). */
export function logMessage(p: LogPayload): string {
    return p.message ?? p.text ?? "";
}

/** Feed row for a non-empty log entry, or null when there's nothing to show. */
export function logFeedItem(p: LogPayload, now = Date.now()): FeedItem | null {
    const msg = logMessage(p);
    if (!msg) {
        return null;
    }
    return {
        type: "chat",
        label: msg,
        agentName: p.agentName,
        timestamp: now,
        ...(p.turn && { turn: p.turn }),
    };
}

/** Feed row for a completed task. */
export function completedFeedItem(p: { agentName: string }, now = Date.now()): FeedItem {
    return { type: "spawn", label: "task completed", agentName: p.agentName, timestamp: now };
}

/**
 * Feed row for a remote node phoning home (agent count pluralised).
 *
 * A node coming online is news; every report after that is a heartbeat, hidden
 * with the others unless they are asked for. `cameOnline` is the caller's to
 * judge (see `NodePresence`).
 */
export function nodeHeartbeatFeedItem(
    p: NodeHeartbeatPayload,
    cameOnline: boolean,
    now = Date.now(),
): FeedItem {
    const n = p.agents.length;
    const agents = `${n} agent${n !== 1 ? "s" : ""}`;
    return {
        type: cameOnline ? "health" : "heartbeat",
        label: cameOnline ? `node online · ${agents}` : `heartbeat · ${agents}`,
        agentName: p.node,
        timestamp: now,
    };
}

// ── Extensible raw-topic feed rows ─────────────────────────────────────────
// Agent topics that are feed-only (not part of the typed MQTTEvents route) reach
// the browser via the `raw` catch-all. Map `agents/{id}/{suffix}` → a feed row
// here; surfacing another topic is a single entry + test, no ServerEventRouter changes.

const RAW_AGENT_FEED_MAPPERS: Record<
    string,
    (agentName: string, p: Record<string, unknown>, ts: number) => FeedItem | null
> = {
    // HomeAssistantActuatorAgent audit trail: what an agent actually actuated.
    actuations: (agentName, p, ts) => {
        const actions = Array.isArray(p["actions"]) ? (p["actions"] as unknown[]) : [];
        const first = asObj(actions[0]);
        const auto = asStr(p["automation_id"]);
        // Tested for content, not just length: this is raw agent JSON, so an
        // entry may not be an object at all, and every field then coerces to "".
        // Formatting those anyway yields "." — which is truthy, so it would
        // suppress the count fallback below and label the row `actuated · .`.
        const parts = [asStr(first["domain"]), asStr(first["service"]), asStr(first["entity_id"])];
        const what = parts.some(Boolean) ? `${parts[0]}.${parts[1]} ${parts[2]}`.trim() : "";
        const more = actions.length > 1 ? ` (+${actions.length - 1})` : "";
        const detail = what || `${actions.length} action${actions.length !== 1 ? "s" : ""}`;
        return {
            type: "health",
            label: `actuated · ${auto ? `${auto}: ` : ""}${detail}${more}`,
            agentName,
            timestamp: ts,
        };
    },
    // Statistical anomaly (ml/anomaly agents); only surface actual anomalies.
    anomaly: (agentName, p, ts) => {
        if (p["anomaly"] !== true) {
            return null;
        }
        const value = asNum(p["value"]);
        const z = asNum(p["zscore"]);
        const bits = [
            value !== undefined ? `value ${value}` : "",
            z !== undefined ? `z ${z.toFixed(1)}` : "",
        ].filter(Boolean);
        return {
            type: "alert-warning",
            label: `anomaly${bits.length ? `: ${bits.join(" · ")}` : ""}`,
            agentName,
            timestamp: ts,
        };
    },
};

const RAW_AGENT_TOPIC = /^agents\/(.+)\/([^/]+)$/;

/**
 * Map an unrouted `agents/{id}/{suffix}` MQTT message to a feed row, or null when
 * the suffix isn't one we surface. Feed-only display path (rides the `raw`
 * catch-all), extended via `RAW_AGENT_FEED_MAPPERS`. `resolveName` supplies a
 * friendly name from the live store, falling back to the id-derived name.
 */
export function rawFeedItem(
    topic: string,
    payload: unknown,
    resolveName?: (agentId: string) => string | undefined,
    now = Date.now(),
): FeedItem | null {
    const m = RAW_AGENT_TOPIC.exec(topic);
    if (!m) {
        return null;
    }
    const mapper = RAW_AGENT_FEED_MAPPERS[m[2]!];
    if (!mapper) {
        return null;
    }
    const agentId = m[1]!;
    const agentName = resolveName?.(agentId) ?? (nameFromWid(agentId) || agentId.slice(0, 8) || "system");
    return mapper(agentName, asObj(payload), now);
}

/** A chat frame from the socket, as a message. */
export function socketMessage(...frame: Parameters<ChatHandler>): ChatMessage {
    const [
        content,
        from,
        timestampMs,
        to,
        source,
        surface,
        surfaceLabel,
        brain,
        threadId,
        addressChoice,
        turnId,
    ] = frame;
    return {
        id: uid("ws"), // WID, not `ws-${ms}`: same-ms ids collide and dedupe-drop
        from,
        to,
        threadId,
        content,
        timestampMs,
        ...(source ? { source } : {}),
        ...(surface ? { surface } : {}),
        ...(surfaceLabel ? { surfaceLabel } : {}),
        ...(brain ? { brain } : {}),
        ...(addressChoice ? { addressChoice } : {}),
        ...(turnId ? { turnId } : {}),
    };
}
