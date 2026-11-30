from __future__ import annotations

import json

import httpx
import pytest

from github_admin import api
from github_admin.api import API_ROOT, GitHubClient, GitHubError, Traffic
from github_admin.model import parse_ts

API_REPO = {
    "name": "surveyjs-datavalidation",
    "full_name": "zopyx/surveyjs-datavalidation",
    "description": "validation",
    "private": False,
    "archived": False,
    "fork": False,
    "language": "Python",
    "stargazers_count": 3,
    "forks_count": 1,
    "open_issues_count": 2,
    "size": 16,
    "pushed_at": "2026-11-30T13:09:01Z",
    "updated_at": "2026-11-30T13:09:01Z",
    "created_at": "2025-04-06T10:00:00Z",
    "default_branch": "main",
    "html_url": "https://github.com/zopyx/surveyjs-datavalidation",
    "clone_url": "https://github.com/zopyx/surveyjs-datavalidation.git",
    "ssh_url": "git@github.com:zopyx/surveyjs-datavalidation.git",
    "topics": ["surveyjs"],
}


def make_client(handler) -> GitHubClient:
    client = GitHubClient(token="test-token")
    client._http.close()
    client._http = httpx.Client(
        transport=httpx.MockTransport(handler),
        base_url=API_ROOT,
        headers={"Authorization": "Bearer test-token"},
    )
    return client


def test_list_repos_follows_pagination() -> None:
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/user":
            return httpx.Response(200, json={"login": "zopyx"})
        if request.url.path == "/users/zopyx":
            return httpx.Response(200, json={"type": "User"})
        seen.append(dict(request.url.params))
        if request.url.params.get("page") == "2":
            second = {**API_REPO, "name": "second", "full_name": "zopyx/second"}
            return httpx.Response(200, json=[second])
        return httpx.Response(
            200,
            json=[API_REPO],
            headers={"Link": f'<{API_ROOT}/user/1/repos?per_page=100&page=2>; rel="next"'},
        )

    client = make_client(handler)
    repos = client.list_repos("zopyx")
    assert [r.name for r in repos] == ["surveyjs-datavalidation", "second"]
    assert len(seen) == 2
    assert seen[0]["affiliation"] == "owner"
    assert seen[1]["page"] == "2"


def test_last_commits_batches_graphql_calls() -> None:
    queries: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        queries.append(body["query"])
        data = {}
        for index in range(50):
            data[f"r{index}"] = {
                "pushedAt": "2026-11-30T13:09:01Z",
                "defaultBranchRef": {"target": {"committedDate": "2026-11-30T12:00:00Z"}},
            }
        return httpx.Response(200, json={"data": data})

    client = make_client(handler)
    from github_admin.model import Repo

    repos = [
        Repo.from_api({**API_REPO, "name": f"r{i}", "full_name": f"zopyx/r{i}"}) for i in range(60)
    ]
    commits = client.last_commits(repos)
    assert len(queries) == 2
    assert len(commits) == 60
    assert commits["zopyx/r0"] == parse_ts("2026-11-30T12:00:00Z")
    assert commits["zopyx/r59"] == parse_ts("2026-11-30T12:00:00Z")


def test_org_owner_uses_org_endpoint() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path == "/user":
            return httpx.Response(200, json={"login": "zopyx"})
        if request.url.path == "/users/plone":
            return httpx.Response(200, json={"type": "Organization"})
        if request.url.path == "/orgs/plone/repos":
            return httpx.Response(200, json=[])
        return httpx.Response(404, json={"message": "Not Found"})

    client = make_client(handler)
    assert client.list_repos("plone") == []
    assert "/orgs/plone/repos" in paths


def test_traffic() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/views"):
            return httpx.Response(200, json={"count": 7, "uniques": 3})
        return httpx.Response(200, json={"count": 10, "uniques": 9})

    client = make_client(handler)
    traffic = client.traffic("zopyx/repo")
    assert traffic == Traffic(views=7, view_uniques=3, clones=10, clone_uniques=9)
    assert "7 views" in str(traffic)


def test_delete_then_get_returns_none() -> None:
    state = {"deleted": False}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE":
            state["deleted"] = True
            return httpx.Response(204)
        if state["deleted"]:
            return httpx.Response(404, json={"message": "Not Found"})
        return httpx.Response(200, json=API_REPO)

    client = make_client(handler)
    assert client.get_repo("zopyx/surveyjs-datavalidation") is not None
    client.delete_repo("zopyx/surveyjs-datavalidation")
    assert client.get_repo("zopyx/surveyjs-datavalidation") is None


def test_set_archived_patches_repo() -> None:
    seen: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/user":
            return httpx.Response(200, json={"login": "zopyx"})
        if request.url.path == "/users/zopyx":
            return httpx.Response(200, json={"type": "User"})
        seen.append((request.method, json.loads(request.content or b"{}")))
        return httpx.Response(200, json={**API_REPO, "archived": True})

    client = make_client(handler)
    client.set_archived("zopyx/surveyjs-datavalidation", True)
    assert seen == [("PATCH", {"archived": True})]


def test_error_messages() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={"message": "API rate limit exceeded"},
            headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1796066937"},
        )

    client = make_client(handler)
    with pytest.raises(GitHubError) as excinfo:
        client.list_repos("zopyx")
    assert "rate limit exceeded" in str(excinfo.value)
    assert excinfo.value.status == 403


def test_cache_roundtrip(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(api, "cache_path", lambda owner: tmp_path / f"repos-{owner}.json")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[])

    client = make_client(handler)
    from github_admin.model import Repo

    repos = [Repo.from_api(API_REPO)]
    assert client.load_cache("zopyx") == ([], False)
    client.save_cache("zopyx", repos)
    loaded, fresh = client.load_cache("zopyx", ttl=600)
    assert fresh is True
    assert loaded[0].full_name == "zopyx/surveyjs-datavalidation"
    assert loaded[0].topics == ("surveyjs",)
    assert loaded[0].last_commit is None

    loaded, fresh = client.load_cache("zopyx", ttl=-1)
    assert fresh is False


def test_fetch_all_attaches_commit_dates() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/user":
            return httpx.Response(200, json={"login": "zopyx"})
        if request.url.path == "/graphql":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "r0": {
                            "pushedAt": API_REPO["pushed_at"],
                            "defaultBranchRef": {
                                "target": {"committedDate": "2026-02-26T13:28:05Z"}
                            },
                        }
                    }
                },
            )
        return httpx.Response(200, json=[API_REPO])

    client = make_client(handler)
    repos = client.fetch_all("zopyx")
    assert repos[0].last_commit == parse_ts("2026-02-26T13:28:05Z")
