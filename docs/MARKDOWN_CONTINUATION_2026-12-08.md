# Footnote navigation and source mapping

Generated footnotes now receive destinations that cannot replace an authored
heading ID. A document may contain headings named `Footnotes`, `fn-1` and
`fn-1-1`; those headings retain their normal links while generated notes take
available suffixed names. Only semantic footnote references are redirected.
An ordinary authored link to `#fn-1` continues to navigate to that heading.

Preview blocks can hold alias destinations. This allows a footnote that starts
with a heading to expose both the heading and note links on the same visible
row. Tables, code fences and thematic breaks can also be the first note block.
The preview row budget applies to aliases just as it does to ordinary anchors,
so a hidden/truncated note is never advertised as a visible destination.

The release Markdown parser's token ranges now determine note source locations.
The former raw-text definition scan could be fooled by matching syntax in a
fenced code block or by Unicode line separators that are not source newlines.
The raw scan remains only in the documented bootstrap fallback, where distinct
note labels receive distinct generated targets even if their slug forms match.
Undefined fallback note references remain literal text.

The regression suite reproduces five failures from the prior implementation:
heading collisions in both parser modes, fenced-code source confusion, Unicode
line-separator source confusion and missing targets for heading-first notes.
Further cases cover tables, code/rule-first notes, links in table cells, fallback
label collisions and truncated targets. The 96 composed-cell golden cases are
unchanged by this navigation repair.

The semantic styles `footnote-ref`, `footnote-heading` and `footnote-marker`
inherit existing link, heading and accent styles. This keeps default appearance
compatible while allowing authors to style note navigation independently.
