"""GitHub API access: repo listing, batch last-commit lookup, traffic, deletion.

All blocking — call from a worker thread, never from the UI thread.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from .model import Repo, parse_ts, utcnow

API_ROOT = "https://api.github.com"
GRAPHQL_ROOT = "https://api.github.com/graphql"
API_VERSION = "2022-11-28"
DEFAULT_TTL = 600


class GitHubError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass(slots=True)
class Traffic:
    """14-day traffic window (GitHub only keeps 14 days)."""

    views: int = 0
    view_uniques: int = 0
    clones: int = 0
    clone_uniques: int = 0

    def __str__(self) -> str:
        return (
            f"{self.views} views ({self.view_uniques} unique), "
            f"{self.clones} clones ({self.clone_uniques} unique)"
        )


def resolve_token() -> str:
    """Token from GITHUB_TOKEN / GH_TOKEN, else the gh CLI keyring."""
    for name in ("GITHUB_TOKEN", "GH_TOKEN"):
        token = os.environ.get(name, "").strip()
        if token:
            return token
    gh = shutil.which("gh")
    if gh:
        try:
            result = subprocess.run(
                [gh, "auth", "token"], capture_output=True, text=True, timeout=15
            )
            if result.returncode == 0 and result.stdout.strip():
                return result.stdout.strip()
        except OSError, subprocess.SubprocessError:
            pass
    raise GitHubError("No GitHub token found. Set GITHUB_TOKEN or run `gh auth login`.")


def cache_path(owner: str) -> Path:
    from platformdirs import user_cache_dir

    return Path(user_cache_dir("github-admin")) / f"repos-{owner}.json"


class GitHubClient:
    def __init__(self, token: str | None = None, timeout: float = 30.0):
        self._token = token or resolve_token()
        self._http = httpx.Client(
            base_url=API_ROOT,
            timeout=timeout,
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": API_VERSION,
                "User-Agent": "github-admin/0.1",
            },
        )
        self._rest_calls = 0

    # ---------------------------------------------------------------- plumbing
    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> GitHubClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self._http.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise GitHubError(f"network error: {exc}") from exc
        self._rest_calls += 1
        if response.status_code >= 400:
            raise GitHubError(self._error_message(response), status=response.status_code)
        return response

    @staticmethod
    def _error_message(response: httpx.Response) -> str:
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        detail = payload.get("message") or response.reason_phrase
        remaining = response.headers.get("x-ratelimit-remaining")
        if response.status_code in (403, 429) and remaining == "0":
            reset = response.headers.get("x-ratelimit-reset")
            when = ""
            if reset:
                when = time.strftime("%H:%M", time.localtime(int(reset)))
            detail = f"rate limit exceeded (resets {when})"
        return f"HTTP {response.status_code}: {detail}"

    # ------------------------------------------------------------------- reads
    def _repos_endpoint(self, owner: str) -> tuple[str, dict]:
        """Pick the endpoint that really returns *all* repos.

        /users/{owner}/repos only lists public repositories, even for the
        authenticated account, so private repos need /user/repos.
        """
        login = self._request("GET", "/user").json().get("login", "")
        if owner.lower() == str(login).lower():
            return "/user/repos", {"affiliation": "owner", "visibility": "all"}
        kind = self._request("GET", f"/users/{owner}").json().get("type")
        if kind == "Organization":
            return f"/orgs/{owner}/repos", {"type": "all"}
        return f"/users/{owner}/repos", {}

    def list_repos(self, owner: str, progress=None) -> list[Repo]:
        """All repositories of a user or org (public and private), newest push first."""
        url, extra = self._repos_endpoint(owner)
        params = {
            "per_page": 100,
            "sort": "pushed",
            "direction": "desc",
            **extra,
        }
        repos: list[Repo] = []
        page = 1
        while url:
            response = self._request("GET", url, params=params if page == 1 else None)
            batch = response.json()
            if not isinstance(batch, list):
                raise GitHubError(f"unexpected payload for {owner!r}")
            repos.extend(Repo.from_api(item) for item in batch)
            if progress:
                progress(len(repos))
            url = response.links.get("next", {}).get("url")
            # response.links gives absolute URLs; rebase them onto the client root
            if url:
                url = url.replace(API_ROOT, "")
            page += 1
        return repos

    def last_commits(
        self, repos: Sequence[Repo], batch_size: int = 50
    ) -> dict[str, datetime | None]:
        """Last commit date on each default branch, via batched GraphQL.

        One request per `batch_size` repos instead of one REST call per repo.
        """
        result: dict[str, datetime | None] = {}
        for start in range(0, len(repos), batch_size):
            chunk = list(repos[start : start + batch_size])
            parts = []
            for index, repo in enumerate(chunk):
                owner, _, name = repo.full_name.partition("/")
                parts.append(
                    f"r{index}: repository(owner:{json.dumps(owner)}, name:{json.dumps(name)})"
                    " { pushedAt defaultBranchRef { target { ... on Commit { committedDate } } } }"
                )
            query = "query { " + " ".join(parts) + " }"
            response = self._request("POST", GRAPHQL_ROOT, json={"query": query})
            payload = response.json()
            data = payload.get("data") or {}
            for index, repo in enumerate(chunk):
                node = data.get(f"r{index}")
                committed = None
                if isinstance(node, dict):
                    target = (node.get("defaultBranchRef") or {}).get("target") or {}
                    committed = parse_ts(target.get("committedDate"))
                result[repo.full_name] = committed
        return result

    def traffic(self, full_name: str) -> Traffic:
        views = self._request("GET", f"/repos/{full_name}/traffic/views").json()
        clones = self._request("GET", f"/repos/{full_name}/traffic/clones").json()
        return Traffic(
            views=int(views.get("count") or 0),
            view_uniques=int(views.get("uniques") or 0),
            clones=int(clones.get("count") or 0),
            clone_uniques=int(clones.get("uniques") or 0),
        )

    def get_repo(self, full_name: str) -> Repo | None:
        """Fetch one repo; None when it is gone (404)."""
        try:
            return Repo.from_api(self._request("GET", f"/repos/{full_name}").json())
        except GitHubError as exc:
            if exc.status == 404:
                return None
            raise

    # ------------------------------------------------------------------ writes
    def set_archived(self, full_name: str, archived: bool) -> None:
        """Archive or unarchive one repository (PATCH /repos/{full_name})."""
        self._request("PATCH", f"/repos/{full_name}", json={"archived": archived})

    def delete_repo(self, full_name: str) -> None:
        """DELETE /repos/{full_name} — irreversible. Caller must confirm first."""
        self._request("DELETE", f"/repos/{full_name}")

    # ------------------------------------------------------------------- cache
    def load_cache(self, owner: str, ttl: float = DEFAULT_TTL) -> tuple[list[Repo], bool]:
        """Return (repos, is_fresh). Empty list when no cache exists."""
        path = cache_path(owner)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            return [], False
        if raw.get("owner") != owner:
            return [], False
        try:
            repos = [Repo.from_cache(item) for item in raw.get("repos", [])]
        except KeyError, TypeError, ValueError:
            return [], False
        age = time.time() - float(raw.get("fetched_at") or 0)
        return repos, age < ttl

    def save_cache(self, owner: str, repos: Iterable[Repo]) -> None:
        path = cache_path(owner)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "owner": owner,
                "fetched_at": time.time(),
                "fetched_at_iso": utcnow().isoformat(),
                "repos": [repo.to_cache() for repo in repos],
            }
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            pass  # cache is best effort, never fatal

    def fetch_all(self, owner: str, progress=None) -> list[Repo]:
        """Repos + last commits, ready to cache."""
        repos = self.list_repos(owner, progress=progress)
        commits = self.last_commits(repos)
        return [repo.with_commit(commits.get(repo.full_name)) for repo in repos]
