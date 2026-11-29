"""Ticket lookup. GitHub issues work for any public repo; Jira is used when configured."""
import asyncio
import re

import httpx

from . import config
from .github import GitHub

ISSUE_RE = re.compile(r"(?<![A-Za-z0-9/])#(\d{1,6})\b")
JIRA_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,9}-\d{1,6})\b")


def extract_refs(*texts: str | None) -> tuple[set[int], set[str]]:
    issues: set[int] = set()
    keys: set[str] = set()
    for text in texts:
        if not text:
            continue
        issues.update(int(n) for n in ISSUE_RE.findall(text))
        keys.update(JIRA_RE.findall(text))
    return issues, keys


def _adf_text(node) -> str:
    """Flatten Jira's Atlassian Document Format to plain text."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(_adf_text(n) for n in node)
    text = node.get("text", "")
    inner = _adf_text(node.get("content", []))
    return text + inner + ("\n" if node.get("type") in ("paragraph", "heading", "listItem") else "")


class Jira:
    def __init__(self) -> None:
        self.enabled = bool(config.JIRA_BASE_URL and config.JIRA_EMAIL and config.JIRA_API_TOKEN)
        self.http = (
            httpx.AsyncClient(base_url=config.JIRA_BASE_URL, auth=(config.JIRA_EMAIL, config.JIRA_API_TOKEN), timeout=20)
            if self.enabled
            else None
        )
        self.calls = 0

    async def check(self) -> bool:
        """Can we reach Jira with these credentials? Used by the health endpoint only."""
        if not self.http:
            return False
        try:
            return (await self.http.get("/rest/api/3/myself")).status_code == 200
        except httpx.HTTPError:
            return False

    async def issue(self, key: str) -> dict | None:
        if not self.http:
            return None
        self.calls += 1
        try:
            r = await self.http.get(f"/rest/api/3/issue/{key}", params={"fields": "summary,description,status,assignee,issuetype"})
        except httpx.HTTPError:
            return None
        if r.status_code != 200:
            return None
        f = r.json().get("fields", {})
        return {
            "ref": key,
            "source": "jira",
            "title": f.get("summary", ""),
            "body": _adf_text(f.get("description"))[:3000],
            "status": (f.get("status") or {}).get("name", ""),
            "type": (f.get("issuetype") or {}).get("name", ""),
            "url": f"{config.JIRA_BASE_URL}/browse/{key}",
        }

    async def close(self) -> None:
        if self.http:
            await self.http.aclose()


async def fetch_tickets(gh: GitHub, jira: Jira, owner: str, name: str, issue_numbers: set[int], jira_keys: set[str]) -> dict[str, dict]:
    """Returns {ref: ticket}. Missing tickets are simply absent."""
    tickets: dict[str, dict] = {}

    async def gh_issue(n: int) -> None:
        try:
            data = await gh.issue(owner, name, n)
        except Exception:
            return
        if data:
            tickets[f"#{n}"] = {
                "ref": f"#{n}",
                "source": "github",
                "title": data["title"],
                "body": (data.get("body") or "")[:3000],
                "status": data["state"],
                "type": data["kind"],  # pr or issue; labels are not needed downstream
                "url": data["html_url"],
            }

    async def jira_issue(key: str) -> None:
        try:
            data = await jira.issue(key)
        except httpx.HTTPError:
            return
        if data:
            tickets[key] = data

    await asyncio.gather(*[gh_issue(n) for n in sorted(issue_numbers)[:40]], *[jira_issue(k) for k in sorted(jira_keys)[:40]])
    return tickets
