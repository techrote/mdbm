# High-contrast content repair

High contrast previously replaced the paper color with black but retained dark
accent colors from light themes. A resolved-color audit found 21 content-role
pairs below 4.5:1 across Botanical Ledger, Desert Cartography and Polar Blueprint.
Headings, links, code and quotations could therefore become harder to read when
the preference was enabled.

The host now gives every built-in content role an explicit black background,
removes dimming, and keeps a foreground only when it reaches 7:1 after the
selected reference-palette quantization. Otherwise it uses white. This applies
to literal colors, inherited styles and syntax tokens. Switching high contrast
off restores the theme's original resolved styles.

The [recorded audit](verification/high-contrast-2026-12-08.json) covers 1,653
role/palette combinations across the embedded safe theme and 28 shipped themes,
at truecolor, 256-color and 16-color depth. The minimum computed ratio is
7.138189910574885:1. The record includes the runtime SHA-256 that was measured.
Six focused regressions also cover literal/inherited overrides, monochrome
emphasis, reversible preference switching and reference calculation values.

The [before/after compositor comparison](screenshots/accessibility/high-contrast-comparison.png)
shows the three affected light themes with identical source, geometry and
focus. It is generated from actual application cells. The four changed golden
cases are the high-contrast 120×40/200×60 restrained theme and 200×60 neon/glitch
themes where syntax spans gained an explicit black background or stronger
foreground; the other 92 golden cases retain their previous digests.

The ratio is the [W3C sRGB contrast calculation](https://www.w3.org/WAI/WCAG22/Understanding/contrast-enhanced.html).
This is a bounded content-color repair and regression record. It does not
establish full WCAG conformance, physical terminal palette/font behavior,
screen-reader accessibility or whole-scene animation/flash acceptance. The
native accessibility gates in the acceptance plan remain applicable.
