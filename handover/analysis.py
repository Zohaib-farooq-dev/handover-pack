"""Deterministic analysis of change history. No LLM here; everything is reproducible and testable."""
import math
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from itertools import combinations

from . import config
from .tickets import extract_refs

FIX_RE = re.compile(r"\b(fix|bug|hotfix|patch|revert|regress|crash|broken)", re.I)
CONFIG_RE = re.compile(
    r"(^|/)(Dockerfile|docker-compose[^/]*\.ya?ml|Makefile|\.github/|\.gitlab-ci|k8s/|helm/|terraform/|infra/|deploy|"
    r"\.env|settings|config|requirements[^/]*\.txt|pyproject\.toml|package\.json|setup\.(py|cfg)|alembic/|migrations?/|"
    r"\.ya?ml$|\.toml$|\.ini$)",
    re.I,
)
SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")


def _date(text: str | None) -> str:
    return (text or "")[:10]


def normalize_pr(pr: dict, files: list[dict]) -> dict:
    issues, keys = extract_refs(pr.get("title"), pr.get("body"), (pr.get("head") or {}).get("ref"))
    return {
        "kind": "pr",
        "ref": f"#{pr['number']}",
        "title": pr.get("title") or "",
        "body": (pr.get("body") or "")[:4000],
        "url": pr.get("html_url", ""),
        "date": _date(pr.get("merged_at") or pr.get("updated_at")),
        "author": (pr.get("user") or {}).get("login", ""),
        "branch": (pr.get("head") or {}).get("ref", ""),
        "files": [_file(f) for f in files],
        "issue_refs": sorted(issues),
        "ticket_keys": sorted(keys),
    }


def normalize_commit(commit: dict) -> dict:
    message = (commit.get("commit") or {}).get("message") or ""
    title, _, body = message.partition("\n")
    issues, keys = extract_refs(message)
    author = commit.get("author") or {}
    return {
        "kind": "commit",
        "ref": commit["sha"][:10],
        "sha": commit["sha"],
        "title": title.strip(),
        "body": body.strip()[:4000],
        "url": commit.get("html_url", ""),
        "date": _date(((commit.get("commit") or {}).get("author") or {}).get("date")),
        "author": author.get("login", "") or ((commit.get("commit") or {}).get("author") or {}).get("name", ""),
        "branch": "",
        "files": [_file(f) for f in commit.get("files", [])],
        "issue_refs": sorted(issues),
        "ticket_keys": sorted(keys),
    }


def _file(f: dict) -> dict:
    return {
        "path": f.get("filename", ""),
        "additions": f.get("additions", 0),
        "deletions": f.get("deletions", 0),
        "status": f.get("status", ""),
        "patch": f.get("patch") or "",
    }


def is_fix(item: dict) -> bool:
    return bool(FIX_RE.search(item["title"]) or FIX_RE.search(item.get("branch", "")))


def score_items(items: list[dict], hot_paths: set[str]) -> list[dict]:
    """Rank by size, recency and whether the change touches hot (fragile or sole-owned) files."""
    today = datetime.now(timezone.utc).date()
    for item in items:
        lines = sum(f["additions"] + f["deletions"] for f in item["files"])
        try:
            age_days = (today - datetime.strptime(item["date"], "%Y-%m-%d").date()).days
        except ValueError:
            age_days = 365
        recency = max(0.0, 1.0 - age_days / 730)
        hot = sum(1 for f in item["files"] if f["path"] in hot_paths)
        item["score"] = round(math.log1p(lines) + 2 * recency + min(hot, 3), 2)
    return sorted(items, key=lambda i: i["score"], reverse=True)


def ownership_stats(items: list[dict]) -> dict:
    files: dict[str, dict] = defaultdict(lambda: {"touches": 0, "additions": 0, "deletions": 0, "refs": [], "fixes": 0})
    pair_counts: Counter = Counter()
    for item in items:
        paths = sorted({f["path"] for f in item["files"]})
        for f in item["files"]:
            entry = files[f["path"]]
            entry["touches"] += 1
            entry["additions"] += f["additions"]
            entry["deletions"] += f["deletions"]
            entry["refs"].append(item["ref"])
            if is_fix(item):
                entry["fixes"] += 1
        if len(paths) <= 40:
            pair_counts.update(combinations(paths, 2))
    cochange = [
        {"a": a, "b": b, "count": n}
        for (a, b), n in pair_counts.most_common(60)
        if n >= 3
    ][:15]
    fix_prone = sorted((p for p, e in files.items() if e["fixes"] >= 2), key=lambda p: -files[p]["fixes"])[:15]
    config_paths = sorted(p for p in files if CONFIG_RE.search(p))[:20]
    return {"files": dict(files), "cochange": cochange, "fix_prone": fix_prone, "config_paths": config_paths}


def area_of(path: str) -> str:
    parts = path.split("/")
    if len(parts) == 1:
        return "(repo root)"
    skip = {"src", "lib", "app", "apps", "packages", "pkg", "internal", "cmd"}
    head = parts[0]
    if head in skip and len(parts) > 2:
        return "/".join(parts[:2])
    return head


def group_areas(files: dict[str, dict], top_n_paths: int = 8) -> list[dict]:
    areas: dict[str, dict] = defaultdict(lambda: {"paths": [], "touches": 0, "sole_owned": 0})
    for path, entry in files.items():
        area = areas[area_of(path)]
        area["paths"].append(path)
        area["touches"] += entry["touches"]
        area["sole_owned"] += 1 if entry.get("sole_owner") else 0
    result = []
    for name, a in areas.items():
        paths = sorted(a["paths"], key=lambda p: -files[p]["touches"])
        result.append({"name": name, "touches": a["touches"], "files": len(paths), "sole_owned": a["sole_owned"], "top_paths": paths[:top_n_paths]})
    return sorted(result, key=lambda a: -a["touches"])


PERIPHERAL_RE = re.compile(r"(^|/)(tests?|docs?|examples?|samples?|benchmarks?)/", re.I)
CODE_RE = re.compile(r"\.(py|js|mjs|cjs|ts|tsx|jsx|vue|svelte|go|rs|java|kt|cs|rb|php|c|cc|cpp|h|hpp|swift|scala|sql|sh|ps1)$", re.I)


def replacement_difficulty(files: dict[str, dict], sole: list[str], fix_prone: list[str], config_paths: list[str]) -> dict:
    """How hard the leaver is to replace, from history alone: how much of what only they edit is source code (not config, tests or docs),
    how fragile it is, and whether anyone else has touched it recently. No LLM, so a manager can check every number."""
    core = [p for p in sole if CODE_RE.search(p) and not PERIPHERAL_RE.search(p) and p not in config_paths]
    fragile = [p for p in sole if p in fix_prone]
    uncovered = [p for p in sole if not files[p].get("others")]
    helpers: Counter = Counter(o for p in sole for o in files[p].get("others", []))
    if len(core) >= 3 or len(uncovered) >= 5 or len(fragile) >= 2:
        level = "high"
    elif sole:
        level = "medium"
    else:
        level = "low"
    return {
        "level": level,
        "sole_owned": len(sole),
        "core": core[:10],
        "fragile": fragile[:10],
        "uncovered": uncovered[:10],
        "helpers": [{"login": login, "files": n} for login, n in helpers.most_common(5)],
    }


TOOL_HINTS = [  # what a path says about the tooling a replacement must know
    (re.compile(r"(^|/)\.github/workflows/", re.I), "GitHub Actions"), (re.compile(r"azure-pipelines\.ya?ml$", re.I), "Azure Pipelines"),
    (re.compile(r"(^|/)Jenkinsfile$"), "Jenkins"), (re.compile(r"\.gitlab-ci\.ya?ml$", re.I), "GitLab CI"), (re.compile(r"(^|/)Dockerfile", re.I), "Docker"),
    (re.compile(r"docker-compose", re.I), "Docker Compose"), (re.compile(r"(^|/)(k8s|kubernetes|helm|charts)/", re.I), "Kubernetes"), (re.compile(r"\.tf$"), "Terraform"),
    (re.compile(r"(^|/)(migrations?|alembic)/|\.sql$", re.I), "SQL and schema migrations"), (re.compile(r"(^|/)tests?/", re.I), "automated tests"),
    (re.compile(r"(^|/)(requirements[^/]*\.txt|pyproject\.toml|setup\.py)$"), "Python packaging"), (re.compile(r"(^|/)package\.json$"), "Node.js tooling"),
    (re.compile(r"(^|/)go\.mod$"), "Go modules"), (re.compile(r"(^|/)pom\.xml$|build\.gradle"), "JVM build tooling"), (re.compile(r"\.(yml|yaml)$", re.I), "YAML configuration"),
]


def stack_facts(paths: list[str], languages: dict[str, int]) -> str:
    """Tooling and languages from paths and GitHub's language bytes. Deterministic, so the HR brief cannot invent a stack."""
    seen: dict[str, list[str]] = {}
    for p in paths:
        for rx, tool in TOOL_HINTS:
            if rx.search(p):
                seen.setdefault(tool, [])
                if p not in seen[tool] and len(seen[tool]) < 3:
                    seen[tool].append(p)
    total = sum(languages.values()) or 1
    lang_lines = "\n".join(f"- {k}: {v * 100 // total}%" for k, v in sorted(languages.items(), key=lambda kv: -kv[1])[:6]) or "- unknown"
    tool_lines = "\n".join(f"- {t}: {', '.join(ps)}" for t, ps in seen.items()) or "- none detected from paths"
    return f"LANGUAGES (share of the repository):\n{lang_lines}\n\nTOOLING SEEN IN THE LEAVER'S CHANGES (tool: files):\n{tool_lines}"


def retention_call(current: float, offer: float, band_max: float, difficulty: str) -> dict:
    """The counter-offer rule, readable by HR: how the offer compares with current pay and the band, and how hard the leaver is to replace.
    The analyst agent explains the call; it cannot change it."""
    ratio = round(offer / current, 2) if current and offer else None
    limit = config.COUNTER_MAX_RAISE
    if difficulty != "high":
        call, why = "no counter", f"Replacement difficulty is {difficulty}: the handover covers the gap, so hire and transfer knowledge rather than bid."
    elif ratio is None:
        call, why = "find out first", "They are hard to replace, but no offer figure is known yet. Ask what the new role pays before deciding."
    elif ratio >= limit:
        call, why = "no counter", f"The offer is {ratio}x current pay, at or above the {limit}x limit: matching it breaks the band and the team's pay fairness."
    elif band_max and offer <= band_max:
        call, why = "counter", f"The offer is {ratio}x current pay and fits inside the band; they are hard to replace."
    elif band_max:
        call, why = "band exception", f"The offer is {ratio}x current pay, above the band maximum but under the {limit}x limit: a counter needs a band exception."
    else:
        call, why = "counter", f"The offer is {ratio}x current pay and they are hard to replace; no band ceiling was given."
    return {"call": call, "ratio": ratio, "why": why, "limit": limit}


def known_refs(items: list[dict], tickets: dict[str, dict], open_work: list[dict] | None = None) -> dict:
    """What a claim may cite: PR numbers, commit SHAs, ticket refs, file paths, and the leaver's open items."""
    return {
        "items": {i["ref"] for i in items} | {w["ref"] for w in open_work or []},
        "shas": {i["sha"] for i in items if i.get("sha")},
        "tickets": set(tickets),
        "paths": {f["path"] for i in items for f in i["files"]},
    }


def ref_is_known(ref: str, known: dict) -> bool:
    ref = ref.strip().strip("[]").removeprefix("PR ").removeprefix("pr ").strip()
    if not ref:
        return False
    if ref in known["items"] or ref in known["tickets"] or ref in known["paths"]:
        return True
    if SHA_RE.match(ref) and any(s.startswith(ref) for s in known["shas"] | known["items"]):
        return True
    return any(p.endswith("/" + ref) for p in known["paths"]) if "/" not in ref else False


def verify_evidence(evidence: list[dict], known: dict) -> tuple[list[dict], list[str]]:
    """Split evidence into verified entries and the refs that do not exist in the fetched history."""
    good, bad = [], []
    for e in evidence:
        (good if ref_is_known(e.get("ref", ""), known) else bad).append(e)
    return good, [e.get("ref", "") for e in bad]


TOKEN_RE = re.compile(r"\[([^\[\]\n]{2,120})\]")


def unknown_tokens_in_markdown(markdown: str, known: dict) -> list[str]:
    """Evidence tokens like [#12], [abc1234], [PROJ-3], [src/x.py] that cannot be resolved."""
    seen, bad = set(), []
    for token in TOKEN_RE.findall(markdown):
        if token in seen or not any(c.isalnum() for c in token) or token.lower().startswith(("http", "x", " ", "ok", "todo")):
            continue
        seen.add(token)
        if not ref_is_known(token, known):
            bad.append(token)
    return bad


def render_item(item: dict, max_files: int = config.MAX_FILES_PER_ITEM, max_patch: int = config.MAX_PATCH_CHARS) -> str:
    lines = [f"=== {item['kind'].upper()} {item['ref']} ({item['date']}) by {item['author']}", f"title: {item['title']}"]
    if item.get("branch"):
        lines.append(f"branch: {item['branch']}")
    if item.get("body"):
        lines.append("description: " + item["body"][:1500].replace("\n", " "))
    refs = item.get("issue_refs", []) + item.get("ticket_keys", [])
    if refs:
        lines.append("references: " + ", ".join(f"#{r}" if isinstance(r, int) else r for r in refs))
    files = sorted(item["files"], key=lambda f: -(f["additions"] + f["deletions"]))
    for f in files[:max_files]:
        lines.append(f"--- {f['path']} (+{f['additions']} -{f['deletions']})")
        if f["patch"]:
            patch = f["patch"]
            lines.append(patch[:max_patch] + (f"\n... [truncated {len(patch) - max_patch} chars; call get_patch for the rest]" if len(patch) > max_patch else ""))
    if len(files) > max_files:
        lines.append(f"... {len(files) - max_files} more files: " + ", ".join(f["path"] for f in files[max_files : max_files + 20]))
    return "\n".join(lines)
