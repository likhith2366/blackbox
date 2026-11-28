"""Deterministic checks on a commit diff, reported as part of the commit evidence (like a linter's warning).

The model reads diffs, but a small model does not reliably follow control flow: it can see an early `return`
and the `release` calls around it and still not notice that the new path skips the release. This module does that
one mechanical step and states it in plain words. It does not decide the cause; the investigator still has to
connect the warning to the runtime evidence, and the causal gate still applies.

Check implemented: **resource held on a new exit path**. In a changed Python function (the diff must carry the
whole function, which local git's `--function-context` provides), a resource is taken with one of

    x = <obj>.acquire()/get_connection()/getconn()/checkout()/borrow()/connect()   -> released by <obj>.release(x) /
                                                                                       putconn(x) / checkin(x) / x.close()
    x = open(...)                                                                   -> x.close()
    <lock>.acquire()                                                                -> <lock>.release()

and an ADDED `return` after it exits a block that neither releases the resource before returning nor is covered
by a `finally:` that releases it. `with` statements are context-managed and never flagged. The check names no
service, file or incident; it only looks at the shape of the code.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_ACQ = re.compile(r"^\s*(?P<var>[A-Za-z_]\w*)\s*=\s*(?P<obj>[A-Za-z_][\w.]*)\."
                  r"(?P<how>acquire|get_connection|getconn|checkout|borrow|connect)\(")
_OPEN = re.compile(r"^\s*(?P<var>[A-Za-z_]\w*)\s*=\s*open\(")
_LOCK = re.compile(r"^\s*(?P<obj>[A-Za-z_][\w.]*)\.acquire\(\s*\)\s*$")
_RETURN = re.compile(r"^\s*return\b")
_DEF = re.compile(r"^(\s*)(?:async\s+)?def\s+(\w+)\s*\(")


@dataclass
class Line:
    text: str
    added: bool
    no: int          # line number in the new file


@dataclass
class Finding:
    path: str
    function: str
    exit_line: str
    exit_no: int
    acquire: str
    release: str
    released_elsewhere: list[str]

    def text(self) -> str:
        s = (f"possible resource leak in {self.path}, function {self.function}: the added line "
             f"`{self.exit_line}` (line {self.exit_no}) returns after `{self.acquire}` without `{self.release}` on "
             f"that path, and no `finally:` releases it")
        if self.released_elsewhere:
            s += (f". Other exits of {self.function} release it first ("
                  + "; ".join(self.released_elsewhere[:3]) + ")")
        return s + ". A resource that is not released stays held after the request ends."


def _indent(s: str) -> int:
    return len(s) - len(s.lstrip(" "))


def new_side(diff: str) -> dict[str, list[Line]]:
    """Per file: the new-side lines of all hunks (context and added), with their new line numbers."""
    files: dict[str, list[Line]] = {}
    path, no = None, 0
    for raw in diff.splitlines():
        if raw.startswith("diff --git "):
            path = raw.split(" b/", 1)[-1]
            files[path] = []
        elif raw.startswith("@@") and path:
            m = re.search(r"\+(\d+)", raw)
            no = int(m.group(1)) if m else 0
        elif path and raw.startswith("+") and not raw.startswith("+++"):
            files[path].append(Line(raw[1:], True, no))
            no += 1
        elif path and raw.startswith(" "):
            files[path].append(Line(raw[1:], False, no))
            no += 1
    return files


def _functions(lines: list[Line]) -> list[tuple[str, list[Line]]]:
    out, cur, name, ind = [], [], None, -1
    for ln in lines:
        m = _DEF.match(ln.text)
        if m:
            if name:
                out.append((name, cur))
            name, ind, cur = m.group(2), len(m.group(1)), [ln]
        elif name is not None:
            if ln.text.strip() and _indent(ln.text) <= ind and not ln.text.lstrip().startswith(("#", ")", "@")):
                out.append((name, cur))
                name, cur = None, []
            else:
                cur.append(ln)
    if name:
        out.append((name, cur))
    return out


def _release_re(var: str | None, obj: str) -> re.Pattern:
    if var is None:                                   # a lock: obj.release()
        return re.compile(rf"\b{re.escape(obj)}\.release\(\s*\)")
    return re.compile(rf"\.(release|putconn|checkin|put|give_back)\(\s*{re.escape(var)}\b|\b{re.escape(var)}\.close\(")


def _path(fn: list[Line], a: int, i: int) -> tuple[list[Line], str]:
    """Statements that run on the way from fn[a] to fn[i] (the exit's own block and every enclosing block up to
    the acquire; sibling branches and nested bodies are skipped), and the header of the exit's own block."""
    cur, on, header = _indent(fn[i].text), [], ""
    for j in range(i - 1, a, -1):
        t = fn[j].text
        if not t.strip():
            continue
        if _indent(t) < cur:
            if not header:
                header = t.strip()
            cur = _indent(t)
            continue                                    # a block header: not a statement of the path
        if _indent(t) == cur:
            on.append(fn[j])
    return on, header


def _in_handler_of_acquire(fn: list[Line], a: int, i: int) -> bool:
    """fn[i] is inside an `except` block of the `try:` whose body contains the acquire at fn[a]."""
    ind = _indent(fn[i].text)
    for h in range(i - 1, a, -1):                       # the innermost enclosing headers of the exit
        t = fn[h].text
        if not t.strip() or _indent(t) >= ind:
            continue
        ind = _indent(t)
        if t.strip().startswith("except") and ind < _indent(fn[a].text):
            for k in range(a - 1, -1, -1):              # the try: at the same indent that opens before the acquire
                tk = fn[k].text
                if tk.strip() and _indent(tk) < ind:
                    return False
                if tk.strip() == "try:" and _indent(tk) == ind:
                    return True
            return False
    return False


def _finally_releases(fn: list[Line], i: int, rel: re.Pattern) -> bool:
    """fn[i] lies inside a `try:` whose own `finally:` releases."""
    ind = _indent(fn[i].text)
    for j in range(i - 1, -1, -1):                       # enclosing try: blocks, innermost first
        t = fn[j].text
        if not t.strip() or _indent(t) >= ind:
            continue
        ind = _indent(t)                                 # every shallower line opens an enclosing block
        if t.strip() != "try:":
            continue
        for k in range(i + 1, len(fn)):                  # this try's finally (same indent, before the block ends)
            tk = fn[k].text
            if not tk.strip():
                continue
            if _indent(tk) < ind or (_indent(tk) == ind and not tk.strip().startswith(("except", "else", "finally"))):
                break
            if _indent(tk) == ind and tk.strip() == "finally:":
                for m in range(k + 1, len(fn)):
                    if fn[m].text.strip() and _indent(fn[m].text) <= ind:
                        break
                    if rel.search(fn[m].text):
                        return True
                break
    return False


def resource_leaks(diff: str) -> list[Finding]:
    found = []
    for path, lines in new_side(diff).items():
        if not path.endswith(".py"):
            continue
        for fname, fn in _functions(lines):
            for a, ln in enumerate(fn):
                m = _ACQ.match(ln.text) or _OPEN.match(ln.text) or _LOCK.match(ln.text)
                if not m:
                    continue
                var = m.groupdict().get("var")
                obj = m.groupdict().get("obj") or "open"
                rel = _release_re(var if not _LOCK.match(ln.text) else None, obj)
                how = m.groupdict().get("how")
                release = (f"{obj}.release()" if _LOCK.match(ln.text)
                           else (f"{var}.close()" if obj == "open" or how == "connect" else f"{obj}.release({var})"))
                elsewhere, flagged = [], []
                for i in range(a + 1, len(fn)):
                    if not _RETURN.match(fn[i].text):
                        continue
                    on, _ = _path(fn, a, i)
                    if _in_handler_of_acquire(fn, a, i):
                        continue                       # the handler of a failed acquire: nothing is held
                    v = re.escape(var) if var else None
                    if v and re.search(rf"^\s*return\s+[(\[]?\s*(?:[\w.\"']+\s*,\s*)*{v}\s*(?:,|[)\]]|$)", fn[i].text):
                        continue                       # the resource is handed to the caller, not dropped
                    released = [x for x in on if rel.search(x.text)]
                    if released:
                        elsewhere.append(f"`{fn[i].text.strip()}` at line {fn[i].no} after `{released[0].text.strip()}`")
                    elif fn[i].added and not _finally_releases(fn, i, rel):
                        flagged.append(i)
                for i in flagged:
                    found.append(Finding(path, fname, fn[i].text.strip(), fn[i].no, ln.text.strip(), release, elsewhere))
    return found


def report(diff: str) -> str:
    """Text block placed in the commit record, or '' when nothing was found."""
    leaks = resource_leaks(diff)
    if not leaks:
        return ""
    return ("AUTOMATED CODE CHECK (static analysis of this diff, not a test result):\n"
            + "\n".join(f"- {f.text()}" for f in leaks) + "\n")
