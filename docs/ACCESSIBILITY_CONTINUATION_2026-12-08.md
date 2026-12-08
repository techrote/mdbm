# Accessibility continuation

## High-contrast content repair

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

## Aggregate decorative cadence

A valid density track could alternate a white full-block pattern over the outer
decoration at 30 FPS while bypassing the per-property style/visibility gate.
The final compositor now compares visible decorative cells against an anchor
fixed for each half-second interval. Changes exceeding one eighth of the
viewport retain the anchor's decoration until the next interval. Comparing with
the anchor also catches cumulative wipes whose individual frame changes are
small. Sparse animation remains at its normal cadence.

The guard runs after host composition. It does not change document content,
cursor, selection, menus, dialogs, newly revealed host regions or hit geometry.
It retains one bounded canvas-sized tuple of immutable cell references and
releases it when motion is off or reduced. Resizing or explicitly changing the
scene/appearance establishes a fresh anchor; focus, dirty-state and cue events
do not reset the interval. Theme glyphs are validated as single-cell graphemes,
so holding a decorative cell cannot split a protected text grapheme.

The reproducible measurement script is
[`tests/measure_decorative_motion.py`](../tests/measure_decorative_motion.py).
The [baseline](verification/decorative-motion-baseline-2026-12-08.json) and
[candidate](verification/decorative-motion-candidate-2026-12-08.json) contain exact
runtime SHA-256 identities, every measured frame time and visible-cell change
count. They cover all 28 shipped themes plus the dense probe, at 80×24 and
120×40, with a save cue halfway through two seconds of simulated 30 FPS time.
The dense probe produced 40 large decorative transitions in the baseline and
four in the candidate at both sizes. No candidate case exceeded four large
transitions over that interval. Only the probe, Diagnostic Aurora and Maintenance
Ecosystem changed their recorded decorative sequences; other shipped themes'
sequences were preserved for this sample. All 96 existing static golden cases
remain unchanged.

Focused regressions cover dense changes, gradual wipes, sparse motion, protected
host text including wide graphemes, appearance/geometry changes, cue/focus changes,
anchor release and actual workspace editing under a dense animated theme.
The measurement records compositor time only, on a shared execution host, and
does not establish native terminal performance. The one-eighth cell-area rule
is a conservative implementation choice, not the W3C physical visual-angle or
luminance threshold. Native display/font/palette and whole-scene accessibility
qualification remain required.
