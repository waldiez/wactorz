/**
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * Colours in code. Every colour is a token in `styles/base.css`, so code names one
 * with `token("danger")` rather than writing its value, and a theme changes it
 * there. A colour handed in from outside (an extension's series) may still be a
 * plain value; `faded` takes either.
 */

/** The value of the colour token `--af-<name>`, for a style or an SVG's style. */
export function token(name: string): string {
    return `var(--af-${name})`;
}

/**
 * `colour` at `alpha` of its strength (0 to 1), over transparent: a `color-mix()`,
 * which works for a token as for a plain value, where appending a hex alpha
 * works for a plain six-digit value only.
 */
export function faded(colour: string, alpha: number): string {
    const percent = Math.round(Math.min(Math.max(alpha, 0), 1) * 100);
    return `color-mix(in srgb, ${colour} ${percent}%, transparent)`;
}
