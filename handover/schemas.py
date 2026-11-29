"""Agent output contracts. Keep these flat and keyword-free: they become strict JSON schemas."""
from typing import Literal

from pydantic import BaseModel


class Evidence(BaseModel):
    ref: str  # "#123", "abc1234", "PROJ-12" or a file path, exactly as it appears in the evidence
    note: str  # what this reference shows


class Area(BaseModel):
    name: str
    paths: list[str]
    what_it_does: str


class OwnershipNarrative(BaseModel):
    areas: list[Area]
    summary: str


class Decision(BaseModel):
    title: str
    plain: str  # one sentence a non-engineer understands: what this means for the team
    what_changed: str
    why: str
    confidence: Literal["confirmed", "inferred", "unknown"]
    evidence: list[Evidence]
    question_for_leaver: str  # empty when confidence is confirmed


class Decisions(BaseModel):
    decisions: list[Decision]
    summary: str


class Risk(BaseModel):
    title: str
    severity: Literal["high", "medium", "low"]
    area: str
    why: str
    evidence: list[Evidence]
    mitigation: str


class Risks(BaseModel):
    risks: list[Risk]
    summary: str


class Section(BaseModel):
    heading: str
    markdown: str


class Handover(BaseModel):
    title: str
    sections: list[Section]


class Claim(BaseModel):
    text: str
    problem: str


class ExitQuestion(BaseModel):
    question: str
    why_it_matters: str
    evidence: list[Evidence]


class Review(BaseModel):
    verdict: str
    completeness: int  # 0-100
    grounding: int  # 0-100
    unsupported_claims: list[Claim]
    gaps: list[str]
    revision_notes: list[str]
    exit_questions: list[ExitQuestion]


class Day(BaseModel):
    day: int
    focus: str
    read: list[str]
    do: list[str]
    ask: list[str]


class QuizItem(BaseModel):
    question: str
    answer: str
    evidence: list[Evidence]


class Coach(BaseModel):
    days: list[Day]
    quiz: list[QuizItem]


class QuizVerdict(BaseModel):
    index: int  # 0-based question number
    verdict: Literal["correct", "partial", "missed"]
    feedback: str  # one or two sentences: what was right, what was missing, where to read
    evidence: list[Evidence]


class QuizGrade(BaseModel):
    verdicts: list[QuizVerdict]
    summary: str  # one sentence for the newcomer


class Skill(BaseModel):
    name: str  # "Azure Pipelines", "FastAPI", "PostgreSQL"
    level: Literal["must", "nice"]
    because: str  # at most eight words: what in this repository needs it
    evidence: list[Evidence]


class HRBrief(BaseModel):
    role_title: str
    seniority: Literal["junior", "mid", "senior", "lead"]
    summary: str  # two or three sentences for HR: what this person carried, why the gap matters
    skills: list[Skill]
    responsibilities: list[str]  # four to six lines, each under fifteen words
    interview_questions: list[str]  # four or five, from the decisions and risks
    ramp_up_weeks: str  # like "4 to 6 weeks": until the new hire works alone
    ramp_up_why: str  # one sentence
    evidence: list[Evidence]


class CounterOffer(BaseModel):
    recommendation: Literal["counter", "band exception", "no counter", "find out first"]  # must equal the rule result
    reasoning: list[str]  # three or four points, one sentence each, HR can repeat in a meeting
    if_they_go: list[str]  # three things HR should do if they leave: what to hire and by when, what to secure before the last day
    if_countering: list[str]  # non-pay items that answer the stated reasons; empty when not countering
    evidence: list[Evidence]
