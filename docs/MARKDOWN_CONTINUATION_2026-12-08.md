# Markdown navigation and source mapping

## Footnotes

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

## Bare URLs and linked images

Bare HTTP/HTTPS links retain balanced parentheses in their path or query, such
as `https://example.org/wiki/Function_(mathematics)`. Only excess trailing closing
parentheses and the existing sentence punctuation are excluded from the target;
the displayed prose remains unchanged. Trimming scans the candidate once and
uses indices, so a long suffix of closing parentheses does not cause repeated
copies. The parenthesis rule follows the
[GFM autolink extension](https://github.github.com/gfm/#autolinks-extension-).
This is a scoped URL repair, not a claim of complete GFM extension conformance.

An image placeholder wrapped in an authored link now retains that link, including
inside a table. This makes README badge/documentation links navigable while
standalone images remain inert placeholders. External destinations still use the
normal confirmation, and local destinations retain rooted file checks. Explicit
Markdown link destinations and code spans keep their existing parser semantics.
Fifteen targeted cases cover balanced/nested/excess parentheses, punctuation,
long suffixes, linked and standalone images, tables, explicit links and code.

## Task-list scaling and cancellation

The release task-list plugin searches backward from every checkbox to find its
parent list. On a long flat checklist that repeats work for every preceding item.
MDBM now uses the parser's token levels to keep the currently open parents during
one traversal. Checkbox state and list attributes match the release plugin for
ordinary, nested, ordered, quoted and footnote lists, with explicit cooperative
cancellation during postprocessing. Tabs, newlines, vertical tabs and form feeds
after a valid task marker also retain their checkbox; the prior plugin recognized
these separators but could erase the marker when constructing its checkbox.
Unsafe source controls still pass through the ordinary display sanitizer.

The [baseline](verification/tasklist-baseline-2026-12-08.json) and
[candidate](verification/tasklist-candidate-2026-12-08.json) record three samples
per size and exact source SHA-256 values, using
[`tests/measure_markdown_tasklists.py`](../tests/measure_markdown_tasklists.py).

| Checklist items | Baseline median parse | Candidate median parse |
| --- | ---: | ---: |
| 500 | 39.314 ms | 28.522 ms |
| 1,000 | 152.364 ms | 49.108 ms |
| 2,000 | 438.907 ms | 95.896 ms |
| 5,000 | 2,588.648 ms | 258.952 ms |
| 10,000 | 10,203.717 ms | 629.421 ms |

For 10,000 items, cancellation armed immediately before task postprocessing took
a median 9,628.726 ms in the baseline and 0.010 ms in the candidate. This measures
the parser's response to an already set cancellation predicate, not physical
input latency or initial block/inline parsing. The measurements ran on a shared
host. Twenty-three focused cases include a seeded nested-list differential oracle;
all 96 static golden cases retain their previous digests.

## Token allocation budget

The 500,000-token limit now applies while the Markdown parser emits block and
inline tokens, including nested image labels and temporary delimiter tokens.
Previously only the final top-level token list was checked, after parsing had
already allocated it; a single paragraph could contain arbitrarily many inline
children relative to that limit. Generated task checkboxes and the footnote
section's additional tokens are charged before construction, and the final
token tree receives a second completeness check.

Exhausting this budget publishes one visible preview diagnostic while leaving
the source document and its undo history editable. It does not publish a sliced,
potentially unbalanced token stream. The counter and cancellation predicate
belong to one parser instance, so concurrent documents and subsequent parses
remain independent. Long delimiter runs also check cancellation during token
emission, even when they are handled within one inline rule invocation.

Before its first token, the block parser builds five per-line index lists.
A newline-only source can therefore allocate a large index without approaching
the token budget. A separate 500,000-source-line preflight now stops that path
before normalization and those lists are constructed, and reports a source-line
budget diagnostic. Nested block parsing also checks its cumulative indexed lines.
The preflight counts normalized source newlines, including the final logical
line, rather than treating Unicode paragraph/line separators as source newlines.

These are allocation-count limits, not a hard process-memory quota. Source
normalization, token contents and syntax-highlighting structures have separate
costs; their bytes are not equivalent to the token or line counts. The source-size
and preview-row limits continue to apply. Regression cases exercise
both parser modes, inline-only expansion, nested labels, tables, footnote and
checkbox generation, cancellation, concurrent parser isolation, and continued
editing after a budget diagnostic. Source-line cases verify that oversized
normalized LF, CRLF and CR input never constructs a block-parser index.

The [expansion-budget baseline](verification/markdown-budget-baseline-2026-12-08.json)
and [candidate](verification/markdown-budget-candidate-2026-12-08.json) use three
fresh processes per workload, record the runtime digest and exact dependency
versions, and are reproducible with
[`tests/measure_markdown_budgets.py`](../tests/measure_markdown_budgets.py).

| Workload | Baseline median | Candidate median | Baseline / candidate peak process RSS |
| --- | ---: | ---: | ---: |
| 150,000 inline emphasis runs | 5,268.734 ms | 1,995.736 ms, token diagnostic | 268.83 / 218.82 MiB |
| 700,000 delimiter characters | 2,354.143 ms | 1,670.029 ms, token diagnostic | 329.06 / 236.61 MiB |
| 1,000,000 newline characters | 425.025 ms | 2.719 ms, source-line diagnostic | 155.30 / 33.10 MiB |
| 10,000 ordinary checklist items | 515.168 ms | 537.185 ms, complete preview | 62.38 / 62.29 MiB |

The first three candidate cases deliberately stop an oversized preview rather
than finishing the same output as the baseline. RSS includes the interpreter,
dependencies and input source; it is not an estimate of bytes per token. The
ordinary checklist still completes, with approximately 4.3% added time in this
shared-host sample. The count limits trade that bookkeeping for bounded parser
expansion and do not eliminate all large-document costs.
