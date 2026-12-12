/**
 * SPDX-License-Identifier: Apache-2.0
 */
import { describe, expect, it } from "vitest";
import shell from "../styles/dashboard-shell.css?raw";
import responsive from "../styles/responsive.css?raw";
import toast from "../styles/toast.css?raw";

/** The rules inside the `@media` block that opens with `query`, or "" when there is none. */
function mediaBlock(css: string, query: string): string {
    const at = css.indexOf(`@media ${query} {`);
    if (at < 0) {
        return "";
    }
    let depth = 0;
    for (let i = css.indexOf("{", at); i < css.length; i++) {
        depth += css[i] === "{" ? 1 : css[i] === "}" ? -1 : 0;
        if (depth === 0) {
            return css.slice(at, i + 1);
        }
    }
    return "";
}

/** The declarations of the first rule for exactly `selector` in `css`. */
function rule(css: string, selector: string): string {
    const at = css.indexOf(`${selector} {`);
    return at < 0 ? "" : css.slice(at, css.indexOf("}", at));
}

describe("the header when its words do not fit", () => {
    it("hides the words from sight only, so they still name the buttons", () => {
        const label = rule(shell, ".af-header-compact .af-view-label");
        expect(label).toContain("clip-path: inset(50%)");
        expect(label).toContain("position: absolute");
        expect(label).not.toMatch(/display:\s*none|visibility:\s*hidden/);
    });

    it("hides a view moved into More, and More until a view is", () => {
        expect(shell).toMatch(
            /\.af-header \.af-view-nav \.af-view-btn\.af-view-moved,?[^{]*\{\s*display: none/,
        );
        expect(shell).toContain(".af-header .af-view-nav .af-view-btn.af-view-more[hidden]");
    });

    it("keeps More off a phone, where the bottom bar has its own", () => {
        const phone = mediaBlock(responsive, "(max-width: 639px)");
        expect(rule(phone, ".af-header .af-view-nav .af-view-btn.af-view-more")).toContain("display: none");
    });

    it("animates no size of a header button, which would keep the fit measuring", () => {
        const transition = rule(shell, ".af-view-btn").match(/transition:([^;]*);/)?.[1] ?? "";
        expect(transition).not.toMatch(/\ball\b|padding|gap|width|margin/);
    });

    it("is decided by measuring, not by a window width", () => {
        expect(shell).not.toMatch(/@media[^{]*max-width:\s*1\d{3}px[^{]*\{[^}]*af-view-label/);
    });
});

describe("the phone bar's More sheet", () => {
    it("scrolls inside itself when it is kept shorter than its entries", () => {
        expect(rule(shell, ".af-bottom-sheet")).toContain("overflow-y: auto");
    });
});

describe("a notice on a phone", () => {
    it("takes the window's width: the phone rule comes after the 330 px it overrides", () => {
        const base = toast.indexOf(".wz-toast {");
        const phone = toast.indexOf("@media (max-width: 639px)");
        expect(base).toBeGreaterThanOrEqual(0);
        expect(rule(toast, ".wz-toast")).toContain("width: 330px");
        expect(rule(mediaBlock(toast, "(max-width: 639px)"), ".wz-toast")).toContain("width: auto");
        expect(phone).toBeGreaterThan(base);
    });
});
