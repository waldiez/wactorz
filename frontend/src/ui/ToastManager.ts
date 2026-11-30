/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * ToastManager — rich in-app notification toasts.
 *
 * Always shown inside the app window (unlike OS notifications which only fire
 * in the background).  Spring-animated, glassmorphic, warm-palette cards that
 * stack in the bottom-right corner and auto-dismiss after a configurable delay.
 */

import { faded, token } from "./colour";
import { button, el, testId } from "./dom";

export type ToastType = "chat" | "spawn" | "alert-error" | "alert-warning" | "welcome" | "system";

export interface ToastAction {
    label: string;
    primary?: boolean;
    onClick: () => void;
}

export interface ToastOptions {
    type?: ToastType;
    title: string;
    message: string;
    durationMs?: number;
    actions?: ToastAction[];
    /** Stays up until dismissed or closed by `key`, with no countdown. */
    sticky?: boolean;
    /** A name `close()` dismisses the toast by. */
    key?: string;
}

interface ThemeEntry {
    strip: string;
    avatar: string;
    /** The initials' colour on the avatar: dark on the warm gradients, white on the cool ones. */
    initials: string;
    /** Whether the initials take a drop shadow, which lifts white text and smudges dark. */
    initialsShadow: boolean;
    badge: string;
    badgeBg: string;
    progress: string;
    label: string;
}

/** A toast type's colours, from its tokens (`--af-toast-<name>-*` in `styles/base.css`). */
function themeOf(
    name: string,
    label: string,
    progress: "start" | "end",
    ink: "dark" | "light",
    stops = ["start", "end"],
): ThemeEntry {
    const part = (p: string): string => token(`toast-${name}-${p}`);
    return {
        strip: `linear-gradient(90deg,${stops.map(part).join(",")})`,
        avatar: `linear-gradient(135deg,${part("avatar-start")},${part("avatar-end")})`,
        initials: part("initials"),
        initialsShadow: ink === "light",
        badge: part("badge"),
        badgeBg: part("badge-bg"),
        progress: part(progress),
        label,
    };
}

const THEME: Record<ToastType, ThemeEntry> = {
    chat: themeOf("chat", "reply", "end", "dark"),
    spawn: themeOf("spawn", "spawned", "start", "dark"),
    "alert-error": themeOf("error", "error", "start", "light"),
    "alert-warning": themeOf("warning", "warning", "start", "dark"),
    welcome: themeOf("welcome", "welcome", "start", "light", ["start", "mid", "end"]),
    system: themeOf("system", "system", "start", "light"),
};

/** Two-letter avatar initials: first letters of the first two words, else the first two chars. */
export function initials(name: string): string {
    const parts = name.trim().split(/[\s\-_]+/);
    if (parts.length >= 2) {
        const a = parts[0] ? (parts[0][0] ?? "") : "";
        const b = parts[1] ? (parts[1][0] ?? "") : "";
        return (a + b).toUpperCase();
    }
    return name.slice(0, 2).toUpperCase();
}

function timeLabel(): string {
    const d = new Date();
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

/** A toast's avatar: the title's initials on the type's gradient, or the agent's own face. */
function toastAvatar(title: string, theme: ThemeEntry, face: HTMLElement | null): HTMLElement {
    // The initials repeat the title beside them, so they are not read twice.
    const avatar = el("div", "wz-toast__avatar");
    avatar.appendChild(el("span", "wz-toast__initials", initials(title)));
    avatar.style.background = theme.avatar;
    avatar.style.color = theme.initials;
    if (!theme.initialsShadow) {
        avatar.style.textShadow = "none";
    }
    avatar.setAttribute("aria-hidden", "true");
    if (face) {
        // The agent's avatar in place of its initials, where notifications show avatars.
        avatar.classList.add("wz-toast__avatar--face");
        avatar.appendChild(face);
    }
    return avatar;
}

/** A toast's contents. The title and message come from agents, so they are set
 *  as text; the theme's colours and label are the dashboard's own. */
function toastParts(opts: ToastOptions, theme: ThemeEntry, face: HTMLElement | null): HTMLElement[] {
    const strip = el("div", "wz-toast__strip");
    strip.style.background = theme.strip;

    const avatar = toastAvatar(opts.title, theme, face);
    const content = el("div", "wz-toast__content");
    content.append(
        toastHeader(opts, theme),
        testId(el("div", "wz-toast__message", opts.message), "toast-message"),
    );
    const body = el("div", "wz-toast__body");
    body.append(avatar, content);

    const parts: HTMLElement[] = [strip, body];
    if (opts.actions?.length) {
        parts.push(el("div", "wz-toast__actions"));
    }
    parts.push(toastProgress(theme));
    return parts;
}

/** Who the toast is from, what kind it is, and when. */
function toastHeader(opts: ToastOptions, theme: ThemeEntry): HTMLElement {
    const badge = testId(el("span", "wz-toast__badge", theme.label), "toast-kind");
    badge.style.color = theme.badge;
    badge.style.background = theme.badgeBg;

    const header = el("div", "wz-toast__header");
    header.append(
        testId(el("span", "wz-toast__name", opts.title), "toast-title"),
        badge,
        el("span", "wz-toast__time", timeLabel()),
    );
    return header;
}

/** The bar that runs down until the toast goes. Seen, not read out: it says nothing words do not. */
function toastProgress(theme: ThemeEntry): HTMLElement {
    const bar = el("div", "wz-toast__progress-bar");
    bar.style.background = theme.progress;
    const progress = el("div", "wz-toast__progress");
    progress.setAttribute("aria-hidden", "true");
    progress.appendChild(bar);
    return progress;
}

export class ToastManager {
    private container!: HTMLElement;
    private active: HTMLElement[] = [];
    private readonly MAX = 4;
    /** The avatar of the agent a chat toast is from, by the name in its title. */
    private _faceOf: ((name: string) => HTMLElement) | null = null;

    /** The avatar for a toast of `type` titled `title`: an agent's, when the toast is from one. */
    private _face(type: ToastType, title: string): HTMLElement | null {
        return type === "chat" && this._faceOf ? this._faceOf(title) : null;
    }

    /** Show, on a toast from an agent, the avatar `faceOf` gives for the agent's name. */
    facesFrom(faceOf: (name: string) => HTMLElement): void {
        this._faceOf = faceOf;
    }

    constructor() {
        if (typeof document === "undefined") {
            return;
        }
        this.createContainer();
    }

    private createContainer(): void {
        this.container = el("div", "wz-toasts");
        // Announce new toasts to screen readers as they're added (not the whole
        // stack), so audible-only cues (TTS replies, alerts) have a text equivalent.
        this.container.setAttribute("aria-live", "polite");
        this.container.setAttribute("aria-atomic", "false");
        document.body.appendChild(this.container);
    }

    /** Display a toast (evicting the oldest at capacity); auto-dismisses after `durationMs`.
     *  One with a `key` replaces the toast already shown with it, so a question
     *  shown again stays one toast. */
    show(opts: ToastOptions): void {
        const type: ToastType = opts.type ?? "system";
        const theme = THEME[type];
        const duration = opts.durationMs ?? (opts.actions?.length ? 8000 : 5000);
        if (opts.key) {
            this.close(opts.key);
        }

        // Evict oldest if at cap
        if (this.active.length >= this.MAX) {
            this.dismiss(this.active[0]!);
        }

        const toastEl = el("div", "wz-toast");
        if (opts.key) {
            toastEl.dataset["key"] = opts.key;
        }

        testId(toastEl, "toast").append(...toastParts(opts, theme, this._face(type, opts.title)));
        if (opts.actions?.length) {
            // A question with answers to press: grouped under who is asking, so
            // its buttons are not read out as stray "Yes" and "No".
            toastEl.setAttribute("role", "group");
            toastEl.setAttribute("aria-label", opts.title);
        }

        // Action buttons
        if (opts.actions?.length) {
            this._renderActions(toastEl, opts.actions, theme);
        }

        // Click anywhere to dismiss
        toastEl.addEventListener("click", () => this.dismiss(toastEl));

        this.container.appendChild(toastEl);
        this.active.push(toastEl);

        this._animateAndSchedule(toastEl, opts.sticky ? null : duration);
    }

    /** Dismiss every toast shown with `key`. */
    close(key: string): void {
        for (const toastEl of this.active.filter(t => t.dataset["key"] === key)) {
            this.dismiss(toastEl);
        }
    }

    /** Build and wire the action buttons into the toast's actions container. */
    private _renderActions(toastEl: HTMLElement, actions: ToastAction[], theme: ThemeEntry): void {
        const actionsEl = toastEl.querySelector(".wz-toast__actions")!;
        for (const action of actions) {
            const btn = button(
                "wz-toast__btn" + (action.primary ? " wz-toast__btn--primary" : ""),
                action.label,
            );
            btn.style.cssText = action.primary
                ? `border-color:${faded(theme.badge, 0.33)};background:${theme.badgeBg};color:${theme.badge}`
                : "";
            btn.addEventListener("click", e => {
                e.stopPropagation();
                action.onClick();
                this.dismiss(toastEl);
            });
            actionsEl.appendChild(btn);
        }
    }

    /** Trigger the enter animation, then run the countdown and schedule auto-dismiss unless `duration` is null. */
    private _animateAndSchedule(toastEl: HTMLElement, duration: number | null): void {
        // Animate in (next frame so transition fires)
        requestAnimationFrame(() => {
            requestAnimationFrame(() => toastEl.classList.add("wz-toast--in"));
        });
        if (duration === null) {
            toastEl.querySelector(".wz-toast__progress")?.remove();
            return;
        }

        // Progress bar countdown
        const bar = toastEl.querySelector<HTMLElement>(".wz-toast__progress-bar")!;
        bar.style.transition = `transform ${duration}ms linear`;
        requestAnimationFrame(() => {
            requestAnimationFrame(() => {
                bar.style.transform = "scaleX(0)";
            });
        });

        // Auto-dismiss
        const timer = window.setTimeout(() => this.dismiss(toastEl), duration);
        toastEl.dataset["timer"] = String(timer);
    }

    private dismiss(toastEl: HTMLElement): void {
        if (!toastEl.isConnected) {
            return;
        }
        clearTimeout(Number(toastEl.dataset["timer"]));
        // Gone as far as anyone reading or pressing is concerned, while it fades:
        // a notice closed is neither read out nor focused, nor its buttons pressed.
        toastEl.setAttribute("aria-hidden", "true");
        toastEl.inert = true;
        toastEl.classList.remove("wz-toast--in");
        toastEl.classList.add("wz-toast--out");
        this.active = this.active.filter(t => t !== toastEl);
        toastEl.addEventListener("transitionend", () => toastEl.remove(), { once: true });
        // Safety net if transitionend never fires
        window.setTimeout(() => toastEl.isConnected && toastEl.remove(), 600);
    }
}

/** Shared ToastManager singleton. */
export const toast = new ToastManager();
