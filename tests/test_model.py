from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from github_admin.model import (
    Cmp,
    Query,
    Repo,
    default_reverse,
    filter_repos,
    human_age,
    human_size,
    parse_duration_days,
    parse_query,
    parse_ts,
    sort_repos,
)

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def repo(name: str = "alpha", **kwargs) -> Repo:
    data = {
        "name": name,
        "full_name": f"zopyx/{name}",
        "description": "A test repository",
        "private": False,
        "archived": False,
        "fork": False,
        "language": "Python",
        "stargazers_count": 0,
        "forks_count": 0,
        "open_issues_count": 0,
        "size": 2048,
        "pushed_at": "2026-11-29T10:00:00Z",
        "created_at": "2020-01-01T00:00:00Z",
        "default_branch": "main",
        "html_url": f"https://github.com/zopyx/{name}",
        "clone_url": f"https://github.com/zopyx/{name}.git",
        "topics": ["plone"],
    }
    data.update(kwargs)
    return Repo.from_api(data)


def test_parse_ts_and_naive_values() -> None:
    assert parse_ts("2026-11-30T13:09:01Z") == datetime(2026, 11, 30, 13, 9, 1, tzinfo=UTC)
    assert parse_ts(None) is None
    assert parse_ts("not a date") is None


def test_human_age() -> None:
    assert human_age(None, NOW) == "never"
    assert human_age(NOW, NOW) == "today"
    assert human_age(NOW - timedelta(days=3), NOW) == "3d"
    assert human_age(NOW - timedelta(weeks=2), NOW) == "2w"
    assert human_age(NOW - timedelta(days=200), NOW) == "6mo"
    assert human_age(NOW - timedelta(days=800), NOW) == "2.2y"


def test_human_size() -> None:
    assert human_size(512) == "512 KB"
    assert human_size(1536) == "1.5 MB"
    assert human_size(2048) == "2.0 MB"
    assert human_size(200 * 1024) == "200 MB"
    assert human_size(2 * 1024 * 1024) == "2.0 GB"


def test_parse_query_text_and_negation() -> None:
    q = parse_query("plone -legacy")
    assert q.terms == ("plone",)
    assert q.neg_terms == ("legacy",)
    assert q.matches(repo("zopyx.plone.persistentlogger"))
    assert not q.matches(repo("plone-legacy-thing"))


def test_parse_query_facets() -> None:
    q = parse_query("lang:py vis:private archived:yes fork:no")
    assert q.language == "py"
    assert q.visibility == "private"
    assert q.archived is True
    assert q.fork is False
    assert q.matches(repo(private=True, archived=True))
    assert not q.matches(repo(private=True))
    assert not q.matches(repo(private=True, archived=True, fork=True))


def test_parse_query_tri_state_any() -> None:
    q = parse_query("archived:any fork:any")
    assert q.archived is None
    assert q.fork is None
    assert q.matches(repo(archived=True, fork=True))


def test_parse_query_comparators() -> None:
    q = parse_query("stars:>10 issues:0 age:<30d size:>1mb")
    assert q.stars == Cmp(">", 10)
    assert q.issues == Cmp(">=", 0)
    assert q.age is not None and q.age.value == pytest.approx(30.0)
    assert q.size is not None and q.size.value == pytest.approx(1.0)

    fresh = repo(stargazers_count=11, open_issues_count=0)
    assert q.matches(fresh, NOW)
    stale = repo(
        stargazers_count=11,
        open_issues_count=0,
        pushed_at="2026-01-01T00:00:00Z",
    )
    assert not q.matches(stale, NOW)
    small = repo(stargazers_count=11, open_issues_count=0, size=100)
    assert not q.matches(small, NOW)


def test_parse_query_rejects_bad_input() -> None:
    for bad in ("vis:secret", "archived:maybe", "stars:>abc", "size:12lightyears", "age:"):
        with pytest.raises(ValueError):
            parse_query(bad)


def test_quoted_terms() -> None:
    q = parse_query('"foo bar"')
    assert q.terms == ("foo bar",)
    assert q.matches(repo(description="foo bar baz"))
    assert not q.matches(repo(description="foo baz"))


def test_language_substring_and_visibility() -> None:
    py = repo(language="Python")
    assert Query(language="py").matches(py)
    assert not Query(language="rust").matches(py)
    assert Query(visibility="public").matches(py)
    assert not Query(visibility="private").matches(py)


def test_default_query_matches_everything() -> None:
    assert Query().matches(repo())
    assert Query().matches(repo(archived=True, fork=True, private=True))


def test_activity_prefers_newest_of_commit_and_push() -> None:
    r = repo(pushed_at="2026-11-29T10:00:00Z")
    assert r.activity == parse_ts("2026-11-29T10:00:00Z")
    r = r.with_commit(parse_ts("2026-11-30T10:00:00Z"))
    assert r.activity == parse_ts("2026-11-30T10:00:00Z")


def test_sort_repos_dates_with_missing_values_last() -> None:
    old = repo("old", pushed_at="2020-01-01T00:00:00Z")
    new = repo("new", pushed_at="2026-01-01T00:00:00Z")
    never = repo("never", pushed_at=None)
    ordered = sort_repos([old, never, new], "pushed", reverse=True)
    assert [r.name for r in ordered] == ["new", "old", "never"]
    assert sort_repos([old, never, new], "name", reverse=False)[0].name == "never"


def test_sort_repos_by_stars_and_name() -> None:
    a = repo("b", stargazers_count=1)
    b = repo("a", stargazers_count=9)
    assert [r.name for r in sort_repos([a, b], "stars", True)] == ["a", "b"]
    assert [r.name for r in sort_repos([a, b], "stars", False)] == ["b", "a"]
    assert [r.name for r in sort_repos([a, b], "name", False)] == ["a", "b"]


def test_default_reverse() -> None:
    assert default_reverse("stars") is True
    assert default_reverse("pushed") is True
    assert default_reverse("name") is False


def test_filter_repos() -> None:
    repos = [repo("one", language="Python"), repo("two", language="Rust")]
    assert [r.name for r in filter_repos(repos, Query(language="rust"))] == ["two"]


def test_duration_parsing() -> None:
    assert parse_duration_days("30d") == 30
    assert parse_duration_days("2w") == 14
    assert parse_duration_days("6mo") == pytest.approx(182.64)
    assert parse_duration_days("1y") == pytest.approx(365.25)
    assert parse_duration_days("90") == 90
    with pytest.raises(ValueError):
        parse_duration_days("soon")
