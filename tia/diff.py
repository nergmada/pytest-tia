"""Turn a git diff into changed line numbers per file.

We diff against a ref (default HEAD, which includes both staged and
unstaged work) using ``--unified=0`` so each hunk header pins down the
exact line range that changed, and we read the **old side** (``-a,b``)
so the numbers live in the same coordinate system the impact map was
recorded in (the map was recorded at that ref).

Per file we separate two kinds of change:

* ``mod`` — existing old lines that were modified or deleted. Blank Python
  lines in pure deletions are omitted when they have no syntactic effect.
* ``ins`` — anchor lines straddling a pure insertion (no old lines).

Renames are turned off (``--no-renames``): a renamed file shows up as the
old path deleted plus a new path added. Otherwise a 100%-similar rename has
no hunks at all and the moved code looks unchanged. A deleted file is keyed
by its old path, with every old line marked ``mod``.

They are handled differently downstream: a module-level *modification*
(e.g. changing a constant) is a real impact, but a module-level
*insertion* (a brand-new function or test) is not.
"""

import subprocess
import tokenize
from collections import defaultdict
from io import StringIO

from tia.resolve import git_show


def _blank_python_lines(ref: str, path: str, cwd: str) -> set[int]:
    source = git_show(ref, path, cwd)
    if source is None:
        return set()
    try:
        # NL is a non-significant newline. Blank lines inside a multiline
        # string or ending an explicit continuation do not produce this token.
        return {line.start[0] for line in tokenize.generate_tokens(StringIO(source).readline)
                if line.type == tokenize.NL and not line.line.strip()}
    except (SyntaxError, tokenize.TokenError):
        return set()


def changed_lines(ref: str = "HEAD", cwd: str = ".") -> dict[str, dict[str, set[int]]]:
    out = subprocess.run(
        ["git", "diff", "--unified=0", "--no-color", "--no-renames", "--relative", ref],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    result: dict[str, dict[str, set[int]]] = defaultdict(
        lambda: {"mod": set(), "ins": set()}
    )
    blank_lines: dict[str, set[int]] = {}
    current: str | None = None
    old_path: str | None = None
    deleted_file = False
    for line in out.stdout.splitlines():
        if line.startswith("--- "):
            path = line[4:].strip()
            old_path = None if path == "/dev/null" else (
                path[2:] if path.startswith("a/") else path
            )
        elif line.startswith("+++ "):
            path = line[4:].strip()
            deleted_file = path == "/dev/null"
            if deleted_file:
                current = old_path  # deleted: keep the old path
            else:
                current = path[2:] if path.startswith("b/") else path
        elif line.startswith("@@") and current:
            try:
                minus, plus = line.split()[1:3]
            except ValueError:
                continue
            minus = minus.lstrip("-")
            if "," in minus:
                start_s, count_s = minus.split(",")
                start, count = int(start_s), int(count_s)
            else:
                start, count = int(minus), 1
            if count == 0:
                result[current]["ins"].update({start, start + 1})
            else:
                modified = set(range(start, start + count))
                if plus.endswith(",0") and not deleted_file and current.endswith(".py"):
                    if current not in blank_lines:
                        blank_lines[current] = _blank_python_lines(ref, current, cwd)
                    modified -= blank_lines[current]
                if modified:
                    result[current]["mod"].update(modified)
    return dict(result)
