/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * What one version of a program changes in another, line by line, as the Code
 * view shows it.
 */
import { describe, expect, it } from "vitest";
import { lineDiff, MAX_DIFF_CELLS } from "../ui/code/lineDiff";

const render = (before: string, after: string): string[] =>
    (lineDiff(before, after) ?? []).map(
        line => `${{ same: " ", added: "+", removed: "-" }[line.kind]}${line.text}`,
    );

describe("lineDiff", () => {
    it("marks the lines a repair changed and keeps the rest in order", () => {
        const before = "async def process(agent):\n    x = read()\n    boom()\n    return x\n";
        const after = "async def process(agent):\n    x = read()\n    safe()\n    return x\n";

        expect(render(before, after)).toEqual([
            " async def process(agent):",
            "     x = read()",
            "-    boom()",
            "+    safe()",
            "     return x",
        ]);
    });

    it("says two equal programs change nothing", () => {
        expect(render("a\nb\n", "a\nb\n")).toEqual([" a", " b"]);
    });

    it("handles a program that grew or shrank at either end", () => {
        expect(render("b\n", "a\nb\nc\n")).toEqual(["+a", " b", "+c"]);
        expect(render("a\nb\nc\n", "b\n")).toEqual(["-a", " b", "-c"]);
        expect(render("", "a\n")).toEqual(["+a"]);
    });

    it("finds what two rewrites share in the middle", () => {
        expect(render("a\nx\nb\ny\nc\n", "a\nb\nz\nc\n")).toEqual([" a", "-x", " b", "-y", "+z", " c"]);
    });

    it("gives no answer for programs too long to compare", () => {
        const side = Math.ceil(Math.sqrt(MAX_DIFF_CELLS)) + 2;
        const before = Array.from({ length: side }, (_, i) => `a${i}`).join("\n");
        const after = Array.from({ length: side }, (_, i) => `b${i}`).join("\n");

        expect(lineDiff(before, after)).toBeNull();
    });
});
