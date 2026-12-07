"""Small, dependency-free subset of Git ignore matching for workspace browsing."""
from __future__ import annotations

import fnmatch
from pathlib import Path

IgnoreRule = tuple[str, str, bool, bool, bool]


def load_ignore_rules(
    root: Path, directory: Path, cache: dict[Path, list[IgnoreRule]] | None = None
) -> list[IgnoreRule]:
    """Load root-to-parent .gitignore rules once per directory during one traversal."""
    rules: list[IgnoreRule] = []
    try:
        relative = directory.relative_to(root)
    except ValueError:
        return rules
    ancestors = [
        root, *(root / Path(*relative.parts[:i]) for i in range(1, len(relative.parts) + 1))
    ]
    for ancestor in ancestors:
        if cache is not None and ancestor in cache:
            rules.extend(cache[ancestor])
            continue
        local_rules: list[IgnoreRule] = []
        ignore_file = ancestor / ".gitignore"
        if ignore_file.is_file() and not ignore_file.is_symlink():
            try:
                if ignore_file.stat().st_size <= 1_000_000:
                    base = ancestor.relative_to(root).as_posix()
                    for raw in ignore_file.read_text(
                        encoding="utf-8", errors="replace"
                    ).splitlines():
                        line = raw.strip()
                        if not line or line.startswith("#"):
                            continue
                        negated = line.startswith("!")
                        if negated:
                            line = line[1:]
                        line = line.replace(r"\#", "#").replace(r"\!", "!")
                        directory_only = line.endswith("/")
                        anchored = line.startswith("/")
                        line = line.strip("/")
                        if line:
                            local_rules.append((base, line, negated, directory_only, anchored))
            except OSError:
                local_rules = []
        if cache is not None:
            cache[ancestor] = local_rules
        rules.extend(local_rules)
    return rules


def _matches_ignore_self(root: Path, candidate: Path, rules: list[IgnoreRule]) -> bool:
    """Match rules against a candidate without evaluating its parent directories."""
    candidate_rel = candidate.relative_to(root).as_posix()
    ignored = False
    for base, pattern, negated, directory_only, anchored in rules:
        if base == ".":
            relative = candidate_rel
        elif candidate_rel == base:
            relative = "."
        elif candidate_rel.startswith(base + "/"):
            relative = candidate_rel[len(base) + 1:]
        else:
            continue

        parts = relative.split("/") if relative != "." else []
        has_slash = "/" in pattern
        directory_prefixes = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]
        if candidate.is_file():
            directory_prefixes = directory_prefixes[:-1]
        if directory_only:
            candidates = directory_prefixes
        elif anchored and not has_slash:
            candidates = directory_prefixes + ([relative] if relative != "." else [])
        elif has_slash:
            candidates = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]
        else:
            candidates = parts
        if any(fnmatch.fnmatchcase(value, pattern) for value in candidates):
            ignored = not negated
    return ignored


def is_ignored(
    root: Path, candidate: Path, rules: list[IgnoreRule],
    cache: dict[Path, list[IgnoreRule]] | None = None,
) -> bool:
    """Evaluate applicable rules and do not re-include children of ignored parents."""
    parent = candidate.parent
    while parent != root and root in parent.parents:
        parent_rules = load_ignore_rules(root, parent.parent, cache)
        if _matches_ignore_self(root, parent, parent_rules):
            return True
        parent = parent.parent
    return _matches_ignore_self(root, candidate, rules)
