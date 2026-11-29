"""What each role may see of a stored pack, and how the leaver's answers fold into it. Pure functions, no I/O."""
from typing import Literal

Role = Literal["lead", "director", "leaver", "newcomer", "hr"]
ROLES: tuple[Role, ...] = ("lead", "director", "leaver", "newcomer", "hr")
ROLE_NAMES = {"lead": "Team lead", "director": "Project director", "leaver": "Leaving engineer", "newcomer": "Incoming engineer", "hr": "HR"}
HR_ONLY = ("hr", "counter")  # pack keys the lead never receives
HR_QUESTIONS = [  # fixed, open, optional; the leaver sees who reads them
    "What is the main reason you are leaving?",
    "Was there anything that would have made you stay? What would it have taken?",
    "If you are comfortable sharing: how does the new role compare, in title, pay, remote work or anything else that mattered?",
]


def role_for(record: dict, key: str) -> Role | None:
    for role in ROLES:
        if key and record["keys"].get(role) == key:
            return role
    return None


def unconfirmed(record: dict) -> list[dict]:
    """Decisions the leaver is asked to confirm, each with its index in the pack."""
    decisions = (record["pack"].get("decisions") or {}).get("decisions", [])
    return [{"index": i, **d} for i, d in enumerate(decisions) if d["confidence"] != "confirmed" or d.get("leaver_answer")]


def view(record: dict, role: Role) -> dict:
    """The lead and the director see everything but HR's part. The leaver sees only what they are asked. The newcomer sees the handover,
    not the management view. HR sees only its own part. No view carries links or emails."""
    pack = record["pack"]
    base = {"role": role, "id": record["id"], "repo": record["repo"], "leaver": record["leaver"], "version": record["version"]}
    if role in ("lead", "director"):
        shown = {k: v for k, v in pack.items() if k not in HR_ONLY}
        answers = {k: v for k, v in record["answers"].items() if not k.startswith("hr")}
        return {**base, "pack": shown, "activity": {"answers": answers, "quiz": record.get("quiz")}, "me_known": bool((record.get("emails") or {}).get("lead")), "model": record.get("model")}
    if role == "leaver":
        questions = (pack.get("review") or {}).get("exit_questions", [])
        return {**base, "questions": questions, "decisions": unconfirmed(record), "answers": record["answers"], "refs": pack.get("refs", {}), "hr_questions": HR_QUESTIONS}
    if role == "hr":
        return {**base, "brief": pack.get("hr"), "counter": pack.get("counter"), "questions": HR_QUESTIONS, "answers": record["answers"].get("hr") or {},
                "hr_answered_at": record["answers"].get("hr_submitted_at"), "replacement": (pack.get("ownership") or {}).get("replacement")}
    allowed = {"handover", "decisions", "coach", "refs", "mode"}
    own = pack.get("ownership") or {}
    shown = {k: v for k, v in pack.items() if k in allowed}
    if shown.get("coach") and not record.get("quiz"):  # reference answers stay on the server until the quiz is graded
        shown["coach"] = {**shown["coach"], "quiz": [{k: v for k, v in q.items() if k != "answer"} for q in shown["coach"].get("quiz", [])]}
    shown["ownership"] = {k: v for k, v in own.items() if k in ("narrative", "areas", "files", "counts", "config_paths", "cochange", "fix_prone", "sole_owned")}
    return {**base, "pack": shown, "quiz": record.get("quiz")}


def fold_answers(record: dict, questions: dict[str, str], decisions: dict[str, str]) -> int:
    """Attach the leaver's answers to the pack. Answered decisions become confirmed: the reason now comes from the person.
    Returns how many decisions were confirmed."""
    pack = record["pack"]
    qs = (pack.get("review") or {}).get("exit_questions", [])
    for idx, text in questions.items():
        i = int(idx)
        if 0 <= i < len(qs) and text.strip():
            qs[i]["leaver_answer"] = text.strip()
            record["answers"]["questions"][str(i)] = text.strip()
    ds = (pack.get("decisions") or {}).get("decisions", [])
    confirmed = 0
    for idx, text in decisions.items():
        i = int(idx)
        if 0 <= i < len(ds) and text.strip():
            d = ds[i]
            d["leaver_answer"] = text.strip()
            if d["confidence"] != "confirmed":
                d["confidence"] = "confirmed"
                confirmed += 1
            record["answers"]["decisions"][str(i)] = text.strip()
    if pack.get("decisions"):
        pack["decisions"]["counts"] = {k: sum(1 for d in ds if d["confidence"] == k) for k in ("confirmed", "inferred", "unknown")}
    return confirmed


def notify_list(record: dict) -> list[tuple[str, str]]:
    """Who hears when something comes back: the lead and every director the pack was shared with, each with their own role."""
    emails = record.get("emails") or {}
    out = [("lead", emails["lead"])] if emails.get("lead") else []
    return out + [("director", e) for e in emails.get("director", [])]


def fold_hr_answers(record: dict, answers: dict[str, str]) -> int:
    """The leaver's answers to HR's questions. Stored apart from the pack; only the hr view returns them."""
    kept = record["answers"].setdefault("hr", {})
    n = 0
    for idx, text in answers.items():
        if idx.isdigit() and int(idx) < len(HR_QUESTIONS) and text.strip():
            kept[idx] = text.strip()
            n += 1
    return n


def answer_notes(record: dict) -> list[str]:
    """The leaver's answers as notes for the Handover Writer."""
    pack = record["pack"]
    notes = []
    for q in (pack.get("review") or {}).get("exit_questions", []):
        if q.get("leaver_answer"):
            notes.append(f"Question: {q['question']} Leaver's answer: {q['leaver_answer']}")
    for d in (pack.get("decisions") or {}).get("decisions", []):
        if d.get("leaver_answer"):
            notes.append(f"Decision '{d['title']}': the leaver confirms: {d['leaver_answer']}")
    return notes
