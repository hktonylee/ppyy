# Composable text patches for ppyy

One installer task can apply several edits to one file. Each edit can also
run on a string in a unit test. Export `ppyy.patch` alongside `ppyy.files`.

```python
import re
import ppyy as pp
from ppyy import patch as p

editor = p.replace_line(re.compile(r"^export EDITOR="), "export EDITOR=nvim")
plugins = p.insert_line_after("# plugins", "source ~/.plugins.zsh")
pp.files.patch_if_exists(".zshrc", p.compose(editor, plugins))
```

## Contract

Use `Patcher = Callable[[str], str]` and `Matcher = Union[str, Pattern[str]]`.
All six factories take `(marker: Matcher, text: str)` and return a pure
patcher. Strings match literally, including regex metacharacters. Compiled
text patterns use `search` with their flags. Always insert replacement text
literally, including backslashes. No implicit regex compilation or group
expansion. Reject empty literal markers and zero-width matches.

| Factory | First match in file order | Edit |
| --- | --- | --- |
| `insert_line_before`, `insert_line_after` | Search each line without its terminator | Insert a block beside the entire line |
| `replace_line` | Same line search | Replace the entire line, preserving its terminator |
| `insert_before`, `insert_after` | Search full string | Insert directly beside matched span |
| `replace_substr` | Search full string | Replace matched span only |

For line edits, accept multiline snippets, strip trailing line endings only,
and preserve indentation and spaces. Use matched line's newline, defaulting
to LF. Separate an unterminated last line from an appended block. Terminate
inserted blocks. Inline edits never add newlines.

`compose(*patchers)` passes each result to the next in order. Nested groups
behave like a flat sequence. Empty composition returns input unchanged.

## Repeat runs and failure

Insertions skip an identical adjacent block or substring. An unrelated copy
elsewhere does not count. Missing insertion marker raises `ValueError`.
For replacements, compare the entire selected span or line body with the
replacement. Skip only on equality. For example, replacing `re.compile(r"\d+")`
with `"1"` in `"123"` yields `"1"`.
If marker disappeared, accept an existing replacement as evidence of completion
(whole line block for line edits, substring otherwise). If neither exists,
raise `ValueError`. This fallback cannot distinguish an unrelated copy.
Require nonempty replacement text so absence can be checked.

First-match replacements can expose another match. Regexes can also match
their own output. Before writing a changed result, apply the complete
patcher again in memory. If it raises or changes the result, fail without
writing and identify the unstable patch. For example, replacing `x` with
`y` in `x x` would change another occurrence on rerun. Use a more specific
marker. Only check stability at the file boundary so later edits can see
earlier ones. Custom callables must be deterministic and side-effect free.

## Installer integration

Add an optional positional `patcher` after `dst`. Keep existing keyword
calls with `marker`, exactly one of `src` or `text`, and optional `before`
working unchanged, including legacy snippet detection anywhere in file.
Reject mixing these modes. Preserve `inject` and existing task metadata,
prerequisites and once behavior. No installer migration required.

For new calls, missing target means pending during preview and no action
at execution. Otherwise preview compares transformed text with current
content. A patcher's
`ValueError` means pending so picker can still open. Propagate other
exceptions from custom patchers during preview and execution. Execution
rereads after prerequisites, reports patch errors with destination and
marker where available, and writes at most once after all checks succeed.
Preserve line endings during I/O. No rollback guarantee for filesystem
write failures.

## Approach and verification

Callable factories keep nesting and custom edits simple. A class hierarchy
with separate check and apply methods would duplicate matching logic and
could report incorrect completion when one edit depends on another.

Test all six operations with literal and compiled markers, flags, repeated
matches, missing markers, unchanged reruns, literal backslashes, empty and
zero-width markers, CRLF and missing final newline. Exercise nested and
empty compositions, preview, prerequisites, disappearing files, unstable
results, later failures with zero writes, and one write on success. Retain
legacy installer and picker tests.
