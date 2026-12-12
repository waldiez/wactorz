/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * The lines one program changes in another: a longest-common-subsequence diff,
 * line by line, which is all two versions of a short program need.
 *
 * The lines both share at the start and at the end are set aside first, so a
 * repair that changes a few lines in the middle compares only those. What is
 * left is compared in a table of one cell per pair of lines; past
 * `MAX_DIFF_CELLS` there is no answer rather than a page that stops answering.
 */

/** One line of a diff: kept as it was, added by the newer program, or removed from the older. */
export interface DiffLine {
    kind: "same" | "added" | "removed";
    text: string;
}

/** The most pairs of lines compared, past the shared start and end. */
export const MAX_DIFF_CELLS = 4_000_000;

/** The lines of `text`, without the empty one a closing newline leaves. */
function linesOf(text: string): string[] {
    const lines = text.split("\n");
    if (lines.length > 0 && lines[lines.length - 1] === "") {
        lines.pop();
    }
    return lines;
}

/** How `after` changes `before`, in order; null when the two are too long to compare. */
export function lineDiff(before: string, after: string): DiffLine[] | null {
    const a = linesOf(before);
    const b = linesOf(after);
    let start = 0;
    while (start < a.length && start < b.length && a[start] === b[start]) {
        start++;
    }
    let endA = a.length;
    let endB = b.length;
    while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) {
        endA--;
        endB--;
    }
    const midA = a.slice(start, endA);
    const midB = b.slice(start, endB);
    if ((midA.length + 1) * (midB.length + 1) > MAX_DIFF_CELLS) {
        return null;
    }
    const same = (text: string): DiffLine => ({ kind: "same", text });
    return [...a.slice(0, start).map(same), ...middle(midA, midB), ...a.slice(endA).map(same)];
}

/** `lcs[i * (b.length + 1) + j]`: how long the longest common run of `a[i..]` and `b[j..]` is. */
function lcsTable(a: string[], b: string[]): Uint32Array {
    const width = b.length + 1;
    const lcs = new Uint32Array((a.length + 1) * width);
    for (let i = a.length - 1; i >= 0; i--) {
        for (let j = b.length - 1; j >= 0; j--) {
            lcs[i * width + j] =
                a[i] === b[j]
                    ? lcs[(i + 1) * width + j + 1]! + 1
                    : Math.max(lcs[(i + 1) * width + j]!, lcs[i * width + j + 1]!);
        }
    }
    return lcs;
}

/** The diff of two runs of lines that share neither their first line nor their last. */
function middle(a: string[], b: string[]): DiffLine[] {
    const width = b.length + 1;
    const lcs = lcsTable(a, b);
    const out: DiffLine[] = [];
    let i = 0;
    let j = 0;
    while (i < a.length && j < b.length) {
        if (a[i] === b[j]) {
            out.push({ kind: "same", text: a[i]! });
            i++;
            j++;
        } else if (lcs[(i + 1) * width + j]! >= lcs[i * width + j + 1]!) {
            out.push({ kind: "removed", text: a[i]! });
            i++;
        } else {
            out.push({ kind: "added", text: b[j]! });
            j++;
        }
    }
    for (; i < a.length; i++) {
        out.push({ kind: "removed", text: a[i]! });
    }
    for (; j < b.length; j++) {
        out.push({ kind: "added", text: b[j]! });
    }
    return out;
}
