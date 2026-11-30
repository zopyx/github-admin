"""Repository model, filter query language and sorting.

Pure functions / data classes only — no network, no UI — so everything here is
unit-testable without a terminal.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

# --------------------------------------------------------------------------- #
# time helpers
# --------------------------------------------------------------------------- #


def utcnow() -> datetime:
    return datetime.now(UTC)


def parse_ts(value: object) -> datetime | None:
    """Parse GitHub ISO-8601 timestamps ('2026-11-30T13:09:01Z')."""
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def human_age(when: datetime | None, now: datetime | None = None) -> str:
    """Compact age label: 'today', '3d', '5w', '7mo', '2.1y'."""
    if when is None:
        return "never"
    now = now or utcnow()
    seconds = max(0.0, (now - when).total_seconds())
    days = seconds / 86400
    if days < 1:
        return "today"
    if days < 7:
        return f"{int(days)}d"
    if days < 31:
        return f"{int(days / 7)}w"
    if days < 365:
        return f"{int(days / 30.44)}mo"
    return f"{days / 365.25:.1f}y"


def human_size(size_kb: int) -> str:
    """Human readable repo size from GitHub's KB value."""
    kb = max(0, int(size_kb))
    if kb < 1024:
        return f"{kb} KB"
    mb = kb / 1024
    if mb < 1024:
        return f"{mb:.1f} MB" if mb < 100 else f"{mb:.0f} MB"
    return f"{mb / 1024:.1f} GB"


DURATION_UNITS = {"d": 1.0, "w": 7.0, "m": 30.44, "mo": 30.44, "y": 365.25}
SIZE_UNITS = {"kb": 1 / 1024, "mb": 1.0, "gb": 1024.0, "k": 1 / 1024, "m": 1.0, "g": 1024.0}


def parse_duration_days(spec: str) -> float:
    """'90d', '6w', '3mo', '2y', '30' -> days."""
    spec = spec.strip().lower()
    for suffix in ("mo", "d", "w", "y", "m"):
        if spec.endswith(suffix):
            number, unit = spec[: -len(suffix)], suffix
            break
    else:
        number, unit = spec, "d"
    try:
        return float(number) * DURATION_UNITS[unit]
    except (KeyError, ValueError) as exc:
        raise ValueError(f"invalid duration {spec!r} (try 30d, 6w, 2mo, 1y)") from exc


def parse_size_mb(spec: str) -> float:
    """'500kb', '10m', '1.5gb' -> megabytes (bare number = MB)."""
    spec = spec.strip().lower()
    for suffix in ("kb", "mb", "gb", "k", "m", "g"):
        if spec.endswith(suffix):
            number, unit = spec[: -len(suffix)], suffix
            break
    else:
        number, unit = spec, "mb"
    try:
        return float(number) * SIZE_UNITS[unit]
    except (KeyError, ValueError) as exc:
        raise ValueError(f"invalid size {spec!r} (try 512kb, 10mb, 1.5gb)") from exc


# --------------------------------------------------------------------------- #
# repo
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class Repo:
    name: str
    full_name: str
    description: str | None = None
    private: bool = False
    archived: bool = False
    fork: bool = False
    disabled: bool = False
    language: str | None = None
    stars: int = 0
    forks: int = 0
    issues: int = 0
    size_kb: int = 0
    pushed_at: datetime | None = None
    updated_at: datetime | None = None
    created_at: datetime | None = None
    last_commit: datetime | None = None
    default_branch: str | None = None
    html_url: str = ""
    clone_url: str = ""
    ssh_url: str = ""
    topics: tuple[str, ...] = ()

    @classmethod
    def from_api(cls, data: dict) -> Repo:
        return cls(
            name=data["name"],
            full_name=data.get("full_name") or data["name"],
            description=data.get("description"),
            private=bool(data.get("private")),
            archived=bool(data.get("archived")),
            fork=bool(data.get("fork")),
            disabled=bool(data.get("disabled")),
            language=data.get("language"),
            stars=int(data.get("stargazers_count") or 0),
            forks=int(data.get("forks_count") or 0),
            issues=int(data.get("open_issues_count") or 0),
            size_kb=int(data.get("size") or 0),
            pushed_at=parse_ts(data.get("pushed_at")),
            updated_at=parse_ts(data.get("updated_at")),
            created_at=parse_ts(data.get("created_at")),
            default_branch=data.get("default_branch"),
            html_url=data.get("html_url") or "",
            clone_url=data.get("clone_url") or "",
            ssh_url=data.get("ssh_url") or "",
            topics=tuple(data.get("topics") or ()),
        )

    def to_cache(self) -> dict:
        return {
            "name": self.name,
            "full_name": self.full_name,
            "description": self.description,
            "private": self.private,
            "archived": self.archived,
            "fork": self.fork,
            "disabled": self.disabled,
            "language": self.language,
            "stars": self.stars,
            "forks": self.forks,
            "issues": self.issues,
            "size_kb": self.size_kb,
            "pushed_at": iso(self.pushed_at),
            "updated_at": iso(self.updated_at),
            "created_at": iso(self.created_at),
            "last_commit": iso(self.last_commit),
            "default_branch": self.default_branch,
            "html_url": self.html_url,
            "clone_url": self.clone_url,
            "ssh_url": self.ssh_url,
            "topics": list(self.topics),
        }

    @classmethod
    def from_cache(cls, data: dict) -> Repo:
        return cls(
            name=data["name"],
            full_name=data.get("full_name") or data["name"],
            description=data.get("description"),
            private=bool(data.get("private")),
            archived=bool(data.get("archived")),
            fork=bool(data.get("fork")),
            disabled=bool(data.get("disabled")),
            language=data.get("language"),
            stars=int(data.get("stars") or 0),
            forks=int(data.get("forks") or 0),
            issues=int(data.get("issues") or 0),
            size_kb=int(data.get("size_kb") or 0),
            pushed_at=parse_ts(data.get("pushed_at")),
            updated_at=parse_ts(data.get("updated_at")),
            created_at=parse_ts(data.get("created_at")),
            last_commit=parse_ts(data.get("last_commit")),
            default_branch=data.get("default_branch"),
            html_url=data.get("html_url") or "",
            clone_url=data.get("clone_url") or "",
            ssh_url=data.get("ssh_url") or "",
            topics=tuple(data.get("topics") or ()),
        )

    @property
    def activity(self) -> datetime | None:
        """Last sign of life: newest commit on the default branch, else last push."""
        if self.last_commit and self.pushed_at:
            return max(self.last_commit, self.pushed_at)
        return self.last_commit or self.pushed_at or self.updated_at

    def with_commit(self, committed: datetime | None) -> Repo:
        return replace(self, last_commit=committed)


def iso(value: datetime | None) -> str | None:
    return value.isoformat().replace("+00:00", "Z") if value else None


# --------------------------------------------------------------------------- #
# filter query language
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class Cmp:
    """Numeric comparator, e.g. stars:>=10, age:>1y, size:<2m."""

    op: str
    value: float

    def test(self, number: float) -> bool:
        match self.op:
            case ">":
                return number > self.value
            case ">=":
                return number >= self.value
            case "<":
                return number < self.value
            case "<=":
                return number <= self.value
            case "=" | "==":
                return number == self.value
        return False

    @classmethod
    def parse(cls, spec: str, *, kind: str) -> Cmp:
        spec = spec.strip()
        for op in (">=", "<=", "==", ">", "<", "="):
            if spec.startswith(op):
                raw = spec[len(op) :]
                break
        else:
            op, raw = ">=", spec
        if not raw:
            raise ValueError(f"{kind}: needs a value")
        if kind == "age":
            value = parse_duration_days(raw)
        elif kind == "size":
            value = parse_size_mb(raw)
        else:
            try:
                value = float(raw)
            except ValueError as exc:
                raise ValueError(f"{kind}: {raw!r} is not a number") from exc
        return cls(">=" if op == "==" else op, value)


@dataclass(frozen=True, slots=True)
class Query:
    terms: tuple[str, ...] = ()
    neg_terms: tuple[str, ...] = ()
    language: str | None = None
    visibility: str = "all"  # all | public | private
    archived: bool | None = None  # None = both
    fork: bool | None = None
    stars: Cmp | None = None
    issues: Cmp | None = None
    age: Cmp | None = None  # days since last activity
    size: Cmp | None = None  # MB

    def matches(self, repo: Repo, now: datetime | None = None) -> bool:
        now = now or utcnow()
        haystack = " ".join(
            filter(
                None,
                [
                    repo.name,
                    repo.full_name,
                    repo.description or "",
                    repo.language or "",
                    " ".join(repo.topics),
                ],
            )
        ).lower()
        if any(term not in haystack for term in self.terms):
            return False
        if any(term in haystack for term in self.neg_terms):
            return False
        if self.language and self.language not in (repo.language or "").lower():
            return False
        if self.visibility == "private" and not repo.private:
            return False
        if self.visibility == "public" and repo.private:
            return False
        if self.archived is not None and repo.archived != self.archived:
            return False
        if self.fork is not None and repo.fork != self.fork:
            return False
        if self.stars and not self.stars.test(repo.stars):
            return False
        if self.issues and not self.issues.test(repo.issues):
            return False
        activity = repo.activity
        age_days = 99999.0 if activity is None else (now - activity).total_seconds() / 86400
        if self.age and not self.age.test(age_days):
            return False
        return not (self.size and not self.size.test(repo.size_kb / 1024))


BOOL_WORDS = {
    "yes": True,
    "true": True,
    "1": True,
    "on": True,
    "only": True,
    "no": False,
    "false": False,
    "0": False,
    "off": False,
}
ANY_WORDS = {"any", "all", "both"}


def parse_query(text: str) -> Query:
    """Parse the filter bar into a Query.

    Grammar (all whitespace separated, quoted strings allowed):
      foo bar          substring match on name/description/topics/language
      -foo             exclude substring
      lang:python      language substring (py matches Python)
      vis:private      all | public | private
      archived:yes     yes | no | any
      fork:no          yes | no | any
      stars:>=10       any comparator, bare number means >=
      issues:>0
      age:>6mo         age of last activity (d/w/mo/y)
      size:<10mb
    """
    try:
        tokens = shlex.split(text)
    except ValueError as exc:
        raise ValueError(f"bad quoting: {exc}") from exc

    terms: list[str] = []
    neg: list[str] = []
    language = None
    visibility = "all"
    archived = None
    fork = None
    stars = issues = age = size = None

    for token in tokens:
        negative = token.startswith("-") and not token.startswith("--")
        if negative:
            token = token[1:]
        if not token:
            continue
        key, sep, value = token.partition(":")
        key = key.lower()
        if sep and key in {
            "lang",
            "language",
            "vis",
            "visibility",
            "archived",
            "archive",
            "fork",
            "forked",
            "is",
            "stars",
            "star",
            "issues",
            "age",
            "size",
            "pushed",
        }:
            value = value.strip()
            if not value:
                raise ValueError(f"{key}: needs a value")
            lowered = value.lower()
            if key in {"lang", "language"}:
                language = lowered
            elif key in {"vis", "visibility"}:
                if lowered not in {"all", "public", "private"}:
                    raise ValueError("vis: must be all, public or private")
                visibility = lowered
            elif key in {"archived", "archive"}:
                archived = _tri_state(lowered, key)
            elif key in {"fork", "forked"}:
                fork = _tri_state(lowered, key)
            elif key in {"stars", "star"}:
                stars = Cmp.parse(value, kind="stars")
            elif key == "issues":
                issues = Cmp.parse(value, kind="issues")
            elif key in {"age", "pushed"}:
                age = Cmp.parse(value, kind="age")
            elif key == "size":
                size = Cmp.parse(value, kind="size")
            continue
        if negative:
            neg.append(token.lower())
        else:
            terms.append(token.lower())

    return Query(
        terms=tuple(terms),
        neg_terms=tuple(neg),
        language=language,
        visibility=visibility,
        archived=archived,
        fork=fork,
        stars=stars,
        issues=issues,
        age=age,
        size=size,
    )


def _tri_state(value: str, key: str) -> bool | None:
    if value in ANY_WORDS:
        return None
    if value in BOOL_WORDS:
        return BOOL_WORDS[value]
    raise ValueError(f"{key}: must be yes, no or any")


# --------------------------------------------------------------------------- #
# sorting
# --------------------------------------------------------------------------- #

SORT_KEYS = ("name", "vis", "lang", "stars", "committed", "pushed", "issues", "size", "description")


def sort_value(repo: Repo, key: str) -> Any:
    match key:
        case "name":
            return repo.name.lower()
        case "vis":
            return repo.private
        case "lang":
            return (repo.language or "~").lower()
        case "stars":
            return repo.stars
        case "committed":
            return _ts(repo.last_commit or repo.pushed_at)
        case "pushed":
            return _ts(repo.pushed_at)
        case "issues":
            return repo.issues
        case "size":
            return repo.size_kb
        case "description":
            return (repo.description or "~").lower()
    raise KeyError(key)


def _ts(value: datetime | None) -> float:
    return value.timestamp() if value else float("-inf")


def sort_repos(repos: list[Repo], key: str, reverse: bool) -> list[Repo]:
    return sorted(repos, key=lambda r: sort_value(r, key), reverse=reverse)


def default_reverse(key: str) -> bool:
    """Text sorts ascending by default, numbers/dates descending."""
    return key not in {"name", "lang", "description", "vis"}


def filter_repos(repos: list[Repo], query: Query, now: datetime | None = None) -> list[Repo]:
    now = now or utcnow()
    return [repo for repo in repos if query.matches(repo, now)]
