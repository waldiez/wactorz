/**
 * SPDX-License-Identifier: Apache-2.0
 */

/**
 * Keeps every control of the header in the window (WCAG reflow), whatever tabs
 * it holds: the ones a person chose to show, and the ones extensions add.
 *
 * The header is measured rather than given a breakpoint, because how wide its
 * words are depends on which tabs there are. In steps, each only when the one
 * before is not enough:
 *
 * 1. the view buttons show their words;
 * 2. they show their icons alone, the header marked compact, their words kept
 *    as their names and titles (see `dashboard-shell.css`);
 * 3. the last of them move, one at a time, into the More menu at the end of the
 *    row, until the rest fit. The current view and the Inbox never move, so
 *    what is open, and what waits on the person, always show.
 */

/** The class that makes the header compact. */
export const COMPACT = "af-header-compact";

/** Whether `header` is wider than the room it has. */
function overflows(header: HTMLElement): boolean {
    return header.scrollWidth > header.clientWidth;
}

/** The class of a view button moved into the More menu. */
export const MOVED = "af-view-moved";

/** The views that never move into More: the one open, and the Inbox, whose count
 *  says what waits on the person (the phone's bottom bar keeps it for the same reason). */
function pinned(view: HTMLElement): boolean {
    return view.classList.contains("active") || view.dataset["view"] === "inbox";
}

/** Move the last view buttons of `header`, the pinned never, into More until the rest fit. */
function moveIntoMore(header: HTMLElement, views: HTMLElement[], more: HTMLElement): void {
    more.hidden = false;
    // Drawn only where the header shows its views: below the phone breakpoint
    // the bottom bar has them, and moving a button would gain nothing.
    if (!more.getClientRects().length) {
        more.hidden = true;
        return;
    }
    for (const view of [...views].reverse()) {
        if (!overflows(header)) {
            return;
        }
        if (!pinned(view)) {
            view.classList.add(MOVED);
        }
    }
}

/** Lay `header` out in the first step at which it fits: words, icons alone, then More. */
export function fitHeader(header: HTMLElement): void {
    const views = [...header.querySelectorAll<HTMLElement>(".af-view-nav [data-view]")];
    const more = header.querySelector<HTMLElement>(".af-view-more");
    header.classList.remove(COMPACT);
    views.forEach(view => view.classList.remove(MOVED));
    if (more) {
        more.hidden = true;
    }
    if (!overflows(header)) {
        return;
    }
    header.classList.add(COMPACT);
    if (more && overflows(header)) {
        moveIntoMore(header, views, more);
    }
}

/** Fits the header the dashboard shows now, again whenever it or what it holds changes size. */
export class HeaderFit {
    private _observer: ResizeObserver | null = null;
    private _header: HTMLElement | null = null;
    private _frame = 0;
    /**
     * Fit on the next frame, once however many changes come in this one. Not
     * at once: fitting resizes what is observed, and a resize inside the
     * observer's own callback is reported by the browser as an error.
     */
    private readonly _onResize = (): void => {
        if (!this._frame) {
            this._frame = requestAnimationFrame(() => {
                this._frame = 0;
                this.refit();
            });
        }
    };

    /** Fit `header`, the one now on the page, and follow it rather than any before it. */
    watch(header: HTMLElement): void {
        this.stop();
        this._header = header;
        fitHeader(header);
        if (typeof ResizeObserver === "function") {
            this._observer = new ResizeObserver(this._onResize);
            // The header follows the window; each of its parts, what it holds:
            // the health line growing, a count appearing, a tab added.
            for (const part of [header, ...header.children]) {
                this._observer.observe(part);
            }
        } else {
            window.addEventListener("resize", this._onResize);
        }
    }

    /** Fit the header now: after a change that does not resize it, such as another view opened. */
    refit(): void {
        if (this._header) {
            fitHeader(this._header);
        }
    }

    /** Stop following the header. */
    stop(): void {
        this._observer?.disconnect();
        this._observer = null;
        cancelAnimationFrame(this._frame);
        this._frame = 0;
        window.removeEventListener("resize", this._onResize);
        this._header = null;
    }
}
