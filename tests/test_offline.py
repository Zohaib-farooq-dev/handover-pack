"""Runs the whole graph with a fake GitHub and a fake LLM. No network, no keys.

    .venv/Scripts/python -m pytest tests -q      (or)      .venv/Scripts/python tests/test_offline.py
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import BaseModel

from handover import agents
from handover import analysis, llm
from handover.analysis import known_refs, normalize_commit, replacement_difficulty, normalize_pr, ref_is_known, score_items, unknown_tokens_in_markdown, verify_evidence
from handover.github import GitHubError, check_login, parse_repo
from handover.tickets import extract_refs

PR = {
    "number": 12, "title": "Retry storm fix (PROJ-7)", "body": "Fixes #3. Raise retries to 5 because upstream flakes.",
    "html_url": "https://github.com/o/r/pull/12", "merged_at": "2026-10-01T00:00:00Z", "user": {"login": "ahmed"}, "head": {"ref": "fix/PROJ-7-retry"},
}
FILES = [{"filename": "src/billing/retry.py", "additions": 5, "deletions": 1, "status": "modified", "patch": "@@ -1 +1 @@\n-RETRIES = 3\n+RETRIES = 5"}]


def test_strict_schema():
    from handover.schemas import Handover, Risks
    h = llm.strict_schema(Handover)
    assert "title" in h["properties"] and "title" in h["required"] and h["additionalProperties"] is False
    risk = llm.strict_schema(Risks)["$defs"]["Risk"]
    assert "title" in risk["properties"] and risk["required"] == list(risk["properties"]) and "title" not in risk  # the keyword, not the field
    assert "default" not in str(h)


def test_pure_helpers():
    assert parse_repo("https://github.com/encode/httpx/") == ("encode", "httpx")
    assert parse_repo("encode/httpx.git") == ("encode", "httpx")
    for bad in ("", "../x", "http://evil.com/a/b", "a b/c"):
        try:
            parse_repo(bad)
            assert False, bad
        except GitHubError:
            pass
    assert check_login("@davidism") == "davidism"
    assert extract_refs("Fixes #3 and PROJ-7, not v1.2#44 or http://x/#1") == ({3}, {"PROJ-7"})

    item = normalize_pr(PR, FILES)
    assert item["ref"] == "#12" and item["issue_refs"] == [3] and item["ticket_keys"] == ["PROJ-7"]
    commit = normalize_commit({"sha": "3fa9c2e1ab00", "commit": {"message": "fix\n\nsee PROJ-9", "author": {"date": "2026-01-01T00:00:00Z", "name": "A"}}, "author": {"login": "ahmed"}, "files": FILES, "html_url": ""})
    assert commit["ref"] == "3fa9c2e1ab" and commit["ticket_keys"] == ["PROJ-9"] and commit["title"] == "fix"

    known = known_refs([item, commit], {"PROJ-7": {}})
    assert ref_is_known("#12", known) and ref_is_known("3fa9c2e", known) and ref_is_known("PROJ-7", known)
    assert ref_is_known("src/billing/retry.py", known) and ref_is_known("retry.py", known)
    assert not ref_is_known("#99", known) and not ref_is_known("deadbeef1", known) and not ref_is_known("PROJ-8", known)
    good, bad = verify_evidence([{"ref": "#12", "note": ""}, {"ref": "#99", "note": ""}], known)
    assert [e["ref"] for e in good] == ["#12"] and bad == ["#99"]
    assert unknown_tokens_in_markdown("See [#12] and [#99] and [PROJ-7] and [nope.txt] and [...] and [x]", known) == ["#99", "nope.txt"]
    ranked = score_items([item, commit], {"src/billing/retry.py"})
    assert ranked[0]["score"] >= ranked[1]["score"]
    files = {"src/a.py": {"others": []}, "src/b.py": {"others": ["sara"]}, "src/c.py": {"others": ["sara"]}, "docs/x.md": {"others": []}, "tox.ini": {"others": []}}
    r = replacement_difficulty(files, list(files), ["src/a.py"], ["tox.ini"])
    assert r["level"] == "high" and r["core"] == ["src/a.py", "src/b.py", "src/c.py"] and r["uncovered"] == ["src/a.py", "docs/x.md", "tox.ini"]
    assert r["helpers"] == [{"login": "sara", "files": 2}] and r["fragile"] == ["src/a.py"]
    assert replacement_difficulty({}, [], [], [])["level"] == "low"


class FakeGitHub:
    calls = 0
    retries = 0

    async def get(self, url, **params): raise GitHubError(f"GitHub says not found: {url}")
    async def close(self): ...
    async def repo(self, o, n): return {"owner": o, "name": n, "full_name": f"{o}/{n}", "default_branch": "main", "url": f"https://github.com/{o}/{n}", "description": "demo"}
    async def merged_pr_numbers(self, o, n, login, limit): return [12, 13, 14]
    async def pr(self, o, n, num): return {**PR, "number": num}
    async def pr_files(self, o, n, num): return FILES
    async def commits(self, o, n, sha, author=None, path=None, limit=100):
        return [{"sha": "3fa9c2e1ab00", "author": {"login": "ahmed"}, "commit": {"author": {"name": "A", "date": "2026-01-01T00:00:00Z"}, "message": "fix"}}]
    async def issue(self, o, n, num): return {"title": "Retry storm", "body": "prod incident", "state": "closed", "labels": [], "html_url": "u", "kind": "issue"}
    async def display_name(self, login): return "Ahmed Raza"
    async def open_work(self, o, n, login): return [{"ref": "#20", "title": "Migrate billing", "url": "u", "kind": "issue"}]


class FakeJira:
    enabled = False
    async def issue(self, key): return None
    async def close(self): ...


def fake_payload(model_cls: type[BaseModel]) -> BaseModel:
    ev = [{"ref": "#12", "note": "diff"}, {"ref": "#404", "note": "made up"}]
    data = {
        "OwnershipNarrative": {"areas": [{"name": "src/billing", "paths": ["src/billing/retry.py"], "what_it_does": "billing retries"}], "summary": "owns billing"},
        "Decisions": {"decisions": [{"title": "Retries raised to 5", "plain": "Payments retry more before giving up.", "what_changed": "RETRIES 3->5", "why": "upstream flakes", "confidence": "confirmed", "evidence": ev, "question_for_leaver": ""}], "summary": "s"},
        "Risks": {"risks": [{"title": "Nobody else knows retry.py", "severity": "high", "area": "src/billing", "why": "sole owner", "evidence": ev, "mitigation": "pair"}], "summary": "s"},
        "Handover": {"title": "Handover", "sections": [{"heading": "Overview", "markdown": "Retries live in [src/billing/retry.py] see [#12] and [#404]"}]},
        "Review": {"verdict": "ok", "completeness": 140, "grounding": 80, "unsupported_claims": [], "gaps": [], "revision_notes": ["mention #20"], "exit_questions": [{"question": "Why 5?", "why_it_matters": "x", "evidence": ev[:1]}]},
        "Coach": {"days": [{"day": 1, "focus": "read", "read": ["[src/billing/retry.py]"], "do": [], "ask": []}], "quiz": [{"question": "q", "answer": "a", "evidence": ev}]},
        "QuizGrade": {"verdicts": [{"index": 0, "verdict": "partial", "feedback": "Mention the retry count.", "evidence": ev[:1]}], "summary": "Nearly there."},
        "HRBrief": {"role_title": "Backend engineer", "seniority": "senior", "summary": "Carried billing alone.", "skills": [{"name": "Python", "level": "must", "because": "retry.py", "evidence": ev}],
                    "responsibilities": ["billing retries"], "interview_questions": ["How would you make retries safe?"], "ramp_up_weeks": "4 weeks", "ramp_up_why": "the retry path has no tests", "evidence": ev},
        "CounterOffer": {"recommendation": "counter", "reasoning": ["sole owner of retry.py"], "if_they_go": ["start hiring a senior Python engineer this week"], "if_countering": [], "evidence": ev[:1]},
    }
    return model_cls.model_validate(data[model_cls.__name__])


async def fake_structured(system, user, model_cls, usage, label="", model="", effort=""):
    assert "Never invent" in system and user
    return fake_payload(model_cls)


async def fake_with_tools(system, user, tools, impls, submit_model, usage, on_tool=None, max_rounds=8, label=""):
    assert "EVIDENCE" in user
    result = await impls["get_ticket"]("#3")
    assert result["title"] == "Retry storm"
    if on_tool:
        on_tool("get_ticket", {"ref": "#3"})
    return fake_payload(submit_model)


class FlakyGitHub(FakeGitHub):
    """One PR and one file history fail the way a slow network does. The run must still finish."""
    async def pr(self, o, n, num):
        if num == 13:
            raise GitHubError("GitHub did not answer within 20 seconds after 3 attempts.")
        return await super().pr(o, n, num)
    async def commits(self, o, n, sha, author=None, path=None, limit=100):
        if path:
            raise GitHubError("GitHub did not answer within 20 seconds after 3 attempts.")
        return await super().commits(o, n, sha, author, path, limit)


def test_graph_survives_flaky_github():
    agents.structured = fake_structured
    agents.with_tools = fake_with_tools
    ctx = agents.Ctx(FlakyGitHub(), FakeJira())
    state = {"repo": asyncio.run(FakeGitHub().repo("o", "r")), "leaver": {"login": "ahmed"}, "max_items": 10, "revisions": 0, "errors": [], "usage": []}
    events, final = [], {}

    async def run():
        async for mode, chunk in agents.GRAPH.astream(state, config={"configurable": {"ctx": ctx}}, stream_mode=["custom", "updates"]):
            if mode == "custom":
                events.append(chunk)
            else:
                for delta in chunk.values():
                    final.update({k: v for k, v in delta.items() if k not in ("errors", "usage")})

    asyncio.run(run())
    assert not [e for e in events if e["type"] == "failed"], [e for e in events if e["type"] == "failed"]
    warns = [e["msg"] for e in events if e["type"] == "warn"]
    assert any("Skipped PR #13" in w for w in warns) and any("ownership share is unknown" in w for w in warns), warns
    assert final["ownership"]["counts"]["items"] == 2 and final["ownership"]["sole_owned"] == [] and final["handover"]


def test_pack_roles_and_answers():
    from handover import packs
    record = {"id": "abc", "repo": {"full_name": "o/r"}, "leaver": {"login": "ahmed"}, "version": 1,
              "keys": {"lead": "L", "leaver": "V", "newcomer": "N"}, "answers": {"questions": {}, "decisions": {}, "submitted_at": None}, "quiz": None,
              "pack": {"ownership": {"narrative": {}, "replacement": {"level": "high"}}, "risks": {"risks": []}, "handover": {"sections": []}, "coach": {"quiz": []},
                       "review": {"exit_questions": [{"question": "Why 5?"}], "completeness": 80},
                       "decisions": {"decisions": [{"title": "A", "confidence": "inferred", "why": "guess"}, {"title": "B", "confidence": "confirmed", "why": "said"}], "counts": {"confirmed": 1, "inferred": 1, "unknown": 0}}}}
    assert packs.role_for(record, "V") == "leaver" and packs.role_for(record, "nope") is None
    leaver = packs.view(record, "leaver")
    assert "pack" not in leaver and [d["title"] for d in leaver["decisions"]] == ["A"]  # only what they are asked, never the management view
    newcomer = packs.view(record, "newcomer")
    assert "risks" not in newcomer["pack"] and "replacement" not in newcomer["pack"]["ownership"] and "review" not in newcomer["pack"]
    assert packs.fold_answers(record, {"0": "Because upstream flakes."}, {"0": "We measured it."}) == 1
    assert record["pack"]["decisions"]["decisions"][0]["confidence"] == "confirmed" and record["pack"]["decisions"]["counts"]["confirmed"] == 2
    assert len(packs.answer_notes(record)) == 2
    # the hr role: its own view; nothing of it reaches the lead; the leaver sees HR's questions only once the brief exists
    record["keys"]["hr"] = "H"
    assert packs.view(record, "leaver")["hr_questions"] == packs.HR_QUESTIONS  # always there: fixed questions, read by HR only
    record["pack"]["hr"] = {"role_title": "Backend engineer", "summary": "s"}
    assert packs.fold_hr_answers(record, {"0": "Pay.", "9": "ignored", "1": " "}) == 1 and record["answers"]["hr"] == {"0": "Pay."}
    record["emails"] = {"lead": "lead@x", "director": ["pd@x"], "hr": "hr@x"}
    for role in ("lead", "director"):
        v = packs.view(record, role)
        assert "hr" not in v["pack"] and "links" not in v and "emails" not in v and not any(k.startswith("hr") for k in v["activity"]["answers"]) and v["me_known"]
    assert packs.notify_list(record) == [("lead", "lead@x"), ("director", "pd@x")]
    hr = packs.view(record, "hr")
    assert hr["brief"]["role_title"] == "Backend engineer" and hr["answers"] == {"0": "Pay."} and "pack" not in hr
    # the newcomer gets the reference answers only after the quiz is graded
    record["pack"]["coach"] = {"days": [], "quiz": [{"question": "q", "answer": "secret", "evidence": []}]}
    assert "answer" not in packs.view(record, "newcomer")["pack"]["coach"]["quiz"][0]
    record["quiz"] = {"answers": ["x"], "grade": {}, "at": "t"}
    assert packs.view(record, "newcomer")["pack"]["coach"]["quiz"][0]["answer"] == "secret"
    # the counter-offer rule
    from handover import analysis
    calls = [analysis.retention_call(500, 1000, 800, "high")["call"], analysis.retention_call(500, 600, 800, "high")["call"], analysis.retention_call(500, 700, 600, "high")["call"],
             analysis.retention_call(500, 0, 0, "high")["call"], analysis.retention_call(500, 600, 800, "low")["call"]]
    assert calls == ["no counter", "counter", "band exception", "find out first", "no counter"], calls
    assert "GitHub Actions" in analysis.stack_facts([".github/workflows/ci.yml", "app/x.py"], {"Python": 900, "Shell": 100}) and "Python: 90%" in analysis.stack_facts([], {"Python": 900, "Shell": 100})


def test_hr_agents_offline():
    agents.structured = fake_structured
    record = {"repo": {"full_name": "o/r", "owner": "o", "name": "r"}, "leaver": {"login": "ahmed", "name": "Ahmed"}, "answers": {"hr": {"0": "A better manager."}},
              "internal": {"items": [{"ref": "#12", "sha": None, "title": "t", "date": "2026-01-01", "kind": "pr", "files": [{"path": "src/billing/retry.py"}]}], "tickets": {}},
              "pack": {"handover": {"sections": [{"heading": "Overview", "markdown": "text"}]}, "ownership": {"replacement": {"level": "high", "sole_owned": 1, "core": ["src/billing/retry.py"], "fragile": [], "helpers": []}},
                       "decisions": {"decisions": []}, "risks": {"risks": []}}}
    brief = asyncio.run(agents.hr_brief(record, {"Python": 100}, llm.Usage()))
    assert brief["role_title"] == "Backend engineer" and [e["ref"] for e in brief["skills"][0]["evidence"]] == ["#12"] and brief["skills"][0]["unverified_refs"] == ["#404"]
    rule = {"call": "no counter", "ratio": 2.0, "why": "2x", "limit": 1.5}
    out = asyncio.run(agents.counter_offer(record, rule, llm.Usage()))
    assert out["recommendation"] == "no counter"  # the rule decides, whatever the model said
    from handover import config, queue
    config.UPSTASH_TOKEN = "t"
    assert queue.token_ok("abc", queue.pack_token("abc")) and not queue.token_ok("abc", queue.pack_token("abd")) and not queue.token_ok("abc", "")
    config.QSTASH_TOKEN = ""
    assert asyncio.run(queue.publish("https://x/api/pack/abc/hr", "abc")) is False  # not configured: quiet no-op


def test_limit_text():
    import app
    assert app.limit_text(5, "4:00 pm PKT", False).startswith("Five handovers have already run this hour. The next one can start at 4:00 pm PKT")
    assert app.limit_text(10, "tomorrow at 12:00 am PKT", True).startswith("Today's handovers have all run. The next one can start tomorrow")


def test_mail_quiet_when_unconfigured():
    from handover import config, mail
    config.BREVO_API_KEY, config.MAIL_FROM = "", ""
    assert asyncio.run(mail.send("a@b.c", "s", "t")) is False


def test_grader_offline():
    agents.structured = fake_structured
    repo = asyncio.run(FakeGitHub().repo("o", "r"))
    out = asyncio.run(agents.grade_quiz(repo, {"login": "ahmed", "name": "Ahmed"}, [{"question": "q", "answer": "a", "evidence": []}, {"question": "q2", "answer": "b", "evidence": []}], ["x", ""], [{"heading": "Overview", "markdown": "text"}], agents.Usage()))
    assert [v["verdict"] for v in out["verdicts"]] == ["partial", "missed"]  # second question had no verdict from the model: reported, not dropped


def test_graph_offline(monkeypatch=None):
    agents.structured = fake_structured
    agents.with_tools = fake_with_tools
    ctx = agents.Ctx(FakeGitHub(), FakeJira())
    state = {"repo": asyncio.run(FakeGitHub().repo("o", "r")), "leaver": {"login": "ahmed"}, "max_items": 10, "revisions": 0, "errors": [], "usage": []}
    events, final = [], {}

    async def run():
        async for mode, chunk in agents.GRAPH.astream(state, config={"configurable": {"ctx": ctx}}, stream_mode=["custom", "updates"]):
            if mode == "custom":
                events.append(chunk)
            else:
                for delta in chunk.values():
                    final.update({k: v for k, v in delta.items() if k not in ("errors", "usage")})

    asyncio.run(run())
    started = [e["agent"] for e in events if e["type"] == "start"]
    assert started[:4] == ["ownership", "archaeologist", "risk", "handover"] and sorted(started[4:6]) == ["coach", "review"] and started[6:] == ["handover"], started
    assert not [e for e in events if e["type"] == "failed"], [e for e in events if e["type"] == "failed"]
    assert final["ownership"]["counts"]["items"] == 3
    assert "#20" not in final["handover"]["unverified_tokens"]  # the leaver's open work is citable
    d = final["decisions"]["decisions"][0]
    assert [e["ref"] for e in d["evidence"]] == ["#12"] and d["unverified_refs"] == ["#404"]
    assert final["handover"]["unverified_tokens"] == ["#404"] and final["handover"]["revised"] is True
    assert final["review"]["completeness"] == 100 and final["revisions"] == 1
    assert final["coach"]["quiz"][0]["unverified_refs"] == ["#404"]
    json.dumps(final)  # everything we stream must be serialisable


if __name__ == "__main__":
    test_strict_schema()
    test_pure_helpers()
    test_graph_offline()
    test_graph_survives_flaky_github()
    test_grader_offline()
    test_pack_roles_and_answers()
    print("ok")
