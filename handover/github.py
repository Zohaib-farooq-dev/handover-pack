"""Read-only GitHub REST client. Only api.github.com, only public repos, only fixed paths."""
import asyncio
import re
from datetime import datetime, timezone

import httpx

from . import config

REPO_RE = re.compile(r"^(?:https?://github\.com/)?([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
LOGIN_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")


class GitHubError(RuntimeError):
    pass


def parse_repo(text: str) -> tuple[str, str]:
    match = REPO_RE.match(text.strip())
    if not match or any(part.strip(".") == "" for part in match.groups()):
        raise GitHubError("Enter a repository as owner/name or a github.com URL.")
    return match.group(1), match.group(2)


def check_login(login: str) -> str:
    login = login.strip().lstrip("@")
    if not LOGIN_RE.match(login):
        raise GitHubError("That does not look like a GitHub username.")
    return login


class GitHub:
    def __init__(self) -> None:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "handover-pack",
        }
        if config.GITHUB_TOKEN:
            headers["Authorization"] = f"Bearer {config.GITHUB_TOKEN}"
        self.http = httpx.AsyncClient(base_url="https://api.github.com", headers=headers, timeout=20)
        self.sem = asyncio.Semaphore(8)
        self.calls = 0
        self.retries = 0

    async def close(self) -> None:
        await self.http.aclose()

    async def get(self, url: str, **params):
        """One GET with up to two retries on timeouts, connection errors and GitHub 5xx. A slow network must not end a run."""
        async with self.sem:
            for attempt in range(3):
                try:
                    r = await self.http.get(url, params=params)
                    self.calls += 1
                    if r.status_code < 500:
                        break
                    reason = f"GitHub returned {r.status_code}"
                except httpx.HTTPError as e:
                    reason = {"ReadTimeout": "GitHub did not answer within 20 seconds", "ConnectTimeout": "could not connect to GitHub"}.get(e.__class__.__name__, f"network error ({e.__class__.__name__})")
                if attempt == 2:
                    raise GitHubError(f"{reason} after 3 attempts. The network is slow or GitHub is busy; nothing is wrong with the repository. Run again.")
                self.retries += 1
                await asyncio.sleep(1.5 * (attempt + 1))
        if r.status_code in (403, 429) and r.headers.get("x-ratelimit-remaining") == "0":
            reset = r.headers.get("x-ratelimit-reset")
            when = datetime.fromtimestamp(int(reset), tz=timezone.utc).strftime("%H:%M UTC") if reset else "soon"
            raise GitHubError(f"GitHub rate limit reached; it resets at {when}. Add GITHUB_TOKEN for 5,000 requests/hour.")
        if r.status_code == 404:
            if url.startswith("/repos/") and url.count("/") == 3:
                raise GitHubError(f"There is no public repository called {url[7:]} on GitHub. Check the spelling. Private repositories cannot be read here.")
            if url.startswith("/users/"):
                raise GitHubError(f"There is no GitHub user called {url[7:]}.")
            raise GitHubError(f"GitHub says not found: {url}")
        if r.status_code == 401:
            raise GitHubError("GitHub rejected this service's token (expired or revoked). Tell the person running the service.")
        if r.status_code == 409:  # GitHub's answer for commits on a repository with no commits yet
            raise GitHubError("This repository is empty; there is no history to read.")
        if r.status_code >= 400:
            raise GitHubError(f"GitHub returned {r.status_code} for {url}: {r.text[:200]}")
        return r.json()

    async def repo(self, owner: str, name: str) -> dict:
        data = await self.get(f"/repos/{owner}/{name}")
        if data.get("private"):
            raise GitHubError("Private repositories are not supported; this tool reads public history only.")
        return {
            "owner": data["owner"]["login"],
            "name": data["name"],
            "full_name": data["full_name"],
            "default_branch": data["default_branch"],
            "url": data["html_url"],
            "description": data.get("description") or "",
        }

    async def quota(self) -> dict:
        """Calls left this hour and when the window resets. This call itself is free. Also reports token expiry when GitHub says."""
        async with self.sem:
            for attempt in range(3):
                try:
                    r = await self.http.get("/rate_limit")
                    break
                except httpx.HTTPError as e:
                    if attempt == 2:
                        raise GitHubError(f"GitHub did not answer ({e.__class__.__name__}) after 3 attempts. The network is slow or GitHub is busy; run again in a moment.")
                    await asyncio.sleep(1.5 * (attempt + 1))
        if r.status_code == 401:
            raise GitHubError("GitHub rejected this service's token (expired or revoked). Tell the person running the service.")
        core = r.json().get("resources", {}).get("core", {})
        reset = int(core.get("reset", 0))
        minutes = max(0, int((reset - datetime.now(timezone.utc).timestamp()) // 60) + 1)
        return {"remaining": int(core.get("remaining", 0)), "limit": int(core.get("limit", 0)), "reset_in_minutes": minutes,
                "reset_at": datetime.fromtimestamp(reset, tz=timezone.utc).isoformat() if reset else None,
                "token_expires": r.headers.get("github-authentication-token-expiration")}

    async def display_name(self, login: str) -> str:
        """The person's name as set on GitHub, or the login when they have none. Never fails a run."""
        try:
            data = await self.get(f"/users/{login}")
        except GitHubError:
            return login
        return (data.get("name") or login).strip()

    async def languages(self, owner: str, name: str) -> dict[str, int]:
        """Bytes per language. Never fails a request."""
        try:
            return dict(await self.get(f"/repos/{owner}/{name}/languages"))
        except GitHubError:
            return {}

    async def contributors(self, owner: str, name: str, limit: int = 60) -> list[dict]:
        data = await self.get(f"/repos/{owner}/{name}/contributors", per_page=limit)
        return [{"login": c["login"], "contributions": c["contributions"], "avatar": c.get("avatar_url", "")} for c in data if c.get("type") == "User"]

    async def merged_pr_numbers(self, owner: str, name: str, login: str, limit: int) -> list[int]:
        numbers: list[int] = []
        page = 1
        while len(numbers) < limit:
            data = await self.get(
                "/search/issues",
                q=f"repo:{owner}/{name} is:pr is:merged author:{login}",
                sort="updated",
                order="desc",
                per_page=min(100, limit - len(numbers)),
                page=page,
            )
            items = data.get("items", [])
            numbers += [it["number"] for it in items]
            if len(items) < 100 or len(numbers) >= limit:
                break
            page += 1
        return numbers[:limit]

    async def pr(self, owner: str, name: str, number: int) -> dict:
        return await self.get(f"/repos/{owner}/{name}/pulls/{number}")

    async def pr_files(self, owner: str, name: str, number: int) -> list[dict]:
        return await self.get(f"/repos/{owner}/{name}/pulls/{number}/files", per_page=100)

    async def commits(self, owner: str, name: str, sha: str, author: str | None = None, path: str | None = None, limit: int = 100) -> list[dict]:
        params: dict = {"sha": sha, "per_page": min(limit, 100)}
        if author:
            params["author"] = author
        if path:
            params["path"] = path
        return await self.get(f"/repos/{owner}/{name}/commits", **params)

    async def commit(self, owner: str, name: str, sha: str) -> dict:
        return await self.get(f"/repos/{owner}/{name}/commits/{sha}")

    async def issue(self, owner: str, name: str, number: int) -> dict:
        """Issue or pull request by number. PRs come back from this endpoint too; a PR another change refers to
        is evidence as much as an issue is, so it is kept and marked kind=pr."""
        data = await self.get(f"/repos/{owner}/{name}/issues/{number}")
        data["kind"] = "pr" if "pull_request" in data else "issue"
        return data

    async def open_work(self, owner: str, name: str, login: str) -> list[dict]:
        """Open issues assigned to the leaver plus their open PRs. Best effort: never fails a run."""
        found: dict[int, dict] = {}
        for q in (f"repo:{owner}/{name} is:open assignee:{login}", f"repo:{owner}/{name} is:open is:pr author:{login}"):
            try:
                data = await self.get("/search/issues", q=q, per_page=30)
            except GitHubError:
                continue
            for it in data.get("items", []):
                found[it["number"]] = {"ref": f"#{it['number']}", "title": it["title"], "url": it["html_url"], "kind": "pr" if "pull_request" in it else "issue"}
        return [found[n] for n in sorted(found)]
