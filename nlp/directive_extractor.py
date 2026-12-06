"""
nlp/directive_extractor.py

Finds decisions that a developer states as a DIRECTIVE to a coding agent:

    "typing mode default keep it to lenient"        -> "Typing mode default: lenient"
    "i dont want unnecessary spaces like for (...)" -> "Avoid unnecessary spaces"
    "also wipe any personal info from the codebase" -> "Wipe any personal info from the codebase"
    "i want it to auto sync anywhere i open the site" -> "Auto sync anywhere i open the site"

The option-set rules in decision_extractor.py need an explicit choice between
named options ("Postgres or Mongo? -> let's use Postgres"). Agent chats rarely
look like that: the developer simply tells the agent what to do. This module
covers that style with a small set of start-anchored patterns.

It is deliberately conservative:
    - developer sentences only, never questions, at most 45 words;
    - a whitelist of decision verbs (keep/use/remove/add/...). Task requests such as
      "fix", "show me", "gimme", "explain" are not decisions;
    - the object must contain a real word, not just "it"/"this"/"that".
"""

import re
from uuid import UUID

from nlp.models import Alternative, CandidateDecision, Evidence, Sentence
from nlp.rationale_extractor import find_rationale
from nlp.text_utils import GENERIC_WORDS, same_option, tokens


MAX_WORDS = 45
TITLE_MAX_WORDS = 10
DIRECTIVE_CONFIDENCE = 0.55

# Conversational openers stripped before matching: "ok its nice, but", "also", "and uh".
_LEADING_FILLER = re.compile(
    r"^(?:(?:ok(?:ay)?|so|and|also|but|plus|btw|yeah|yes|ahh+|hmm+|uh|um|pls|please|"
    r"in fact|actually|its nice|it's nice|looks good|great|nice)\b[\s,.!-]*)+",
    re.IGNORECASE,
)
# Optional topic lead-in: "as for auto indent, ..." / "for the dashboard, ..."
_TOPIC_LEAD = re.compile(r"^(?:as for|for|regarding|about)\s+(?P<topic>[^,]{2,40}),\s*", re.IGNORECASE)

# Where a title should stop: examples, code, explanations, a second clause.
_TITLE_END = re.compile(
    r"\s*(?:\(|:|;|,|\s[-–—]\s|-(?=[^\w\s])|\.\s|\.$|!|\?|\s(?:like|such as|e\.g\.?|i\.e\.?|because|since|so that|which|"
    r"if|when|while|otherwise|but)\s).*$",
    re.IGNORECASE,
)

_VAGUE_OBJECTS = {"it", "this", "that", "them", "these", "those", "everything", "something", "stuff"}

# (pattern, kind). Patterns run on the sentence after filler/topic stripping.
#   kind "want"  -> title is the wanted thing
#   kind "avoid" -> title "Avoid X", X becomes a rejected alternative
#   kind "set"   -> "<topic>: X" when there is a topic, else "Keep X"
#   kind "verb"  -> imperative; title is "<Verb> X"
_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^(?:i|we)\s+(?:do\s*n[o']?t|dont|don't)\s+(?:want|need|like)\s+(?P<x>.+)$", re.I), "avoid"),
    (re.compile(r"^(?:i|we)\s+(?:want|need|prefer|wanna|would like|'d like|d like)\s+"
                r"(?:(?:it|you|this|the site|the app)\s+to\s+|to\s+)?(?P<x>.+)$", re.I), "want"),
    (re.compile(r"^(?:i|we|users?)\s+should\s+(?:have|be able to|get)\s+(?P<x>.+)$", re.I), "want"),
    (re.compile(r"^(?:it|this|that|the \w+)\s+should\s+(?:just\s+)?(?:be|use|have|default to)\s+(?P<x>.+)$", re.I), "set"),
    (re.compile(r"^(?P<topic>[\w\s-]{3,40}?)\s+(?:keep|set|make)\s+(?:it|this)\s+(?:to|as|at)\s+(?P<x>.+)$", re.I), "set"),
    (re.compile(r"^(?:keep|set|make)\s+(?:it|this)\s+(?:to|as|at)\s+(?P<x>.+)$", re.I), "set"),
    (re.compile(r"^let'?s\s+(?:go with|use|switch to|stick with|keep)\s+(?P<x>.+)$", re.I), "verb:Use"),
    (re.compile(r"^(?:go|stick)\s+(?:with\s+)?(?P<x>(?:broad|narrow|simple|minimal)\b.+|.+)$", re.I), "verb:Go"),
    (re.compile(r"^(?P<verb>use|switch to|keep|remove|delete|drop|wipe|add|include|support|enable|disable|"
                r"store|replace|avoid|deploy|move|rename|default to|make)\s+(?P<x>.+)$", re.I), "verb"),
]


def _strip_lead(text: str) -> tuple[str, str | None]:
    text = _LEADING_FILLER.sub("", text.strip()).strip()
    topic = None
    m = _TOPIC_LEAD.match(text)
    if m:
        topic = m.group("topic").strip()
        text = text[m.end():].strip()
        text = _LEADING_FILLER.sub("", text).strip()
    return text, topic


# "make it exactly like ...": an action on a pronoun says nothing on its own.
_PRONOUN_ACTION = re.compile(r"^(?:make|do|keep|have|get|put|fix)\s+(?:it|this|that|them)\b", re.IGNORECASE)
_OPTION_LEAD = re.compile(r"^(?:the|an?)\s+(?:option|ability|way)\s+to\s+", re.IGNORECASE)


def _cut(phrase: str) -> str:
    phrase = _OPTION_LEAD.sub("", phrase.strip())
    # "just like leetcode" is the content itself, so keep the "like" in that case.
    lead = re.match(r"^(?:just\s+)?like\s+", phrase, re.IGNORECASE)
    prefix = ""
    if lead:
        prefix, phrase = "like ", phrase[lead.end():]
    phrase = prefix + _TITLE_END.sub("", phrase).strip(" ,.-")
    words = phrase.split()
    return " ".join(words[:TITLE_MAX_WORDS])


def _has_content(phrase: str) -> bool:
    words = {w.lower() for w in phrase.split()}
    if not words or words <= _VAGUE_OBJECTS:
        return False
    return bool(tokens(phrase) - GENERIC_WORDS - _VAGUE_OBJECTS)


def _capitalize(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def match_directive(sentence: Sentence) -> tuple[str, str | None] | None:
    """Return (title, rejected_option_or_None) if the sentence is a developer directive."""
    if sentence.speaker != "developer" or sentence.is_question or "?" in sentence.text:
        return None
    if len(sentence.text.split()) > MAX_WORDS:
        return None

    body, topic = _strip_lead(sentence.text)
    for pattern, kind in _PATTERNS:
        m = pattern.match(body)
        if not m:
            continue
        obj = _cut(m.group("x"))
        # "make it exactly ...", "remove it": the object is a pronoun, not a decision.
        if not _has_content(obj) or obj.split()[0].lower() in _VAGUE_OBJECTS or _PRONOUN_ACTION.match(obj):
            return None
        group_topic = m.groupdict().get("topic")
        topic_text = _cut(group_topic or topic or "")
        if kind == "avoid":
            return f"Avoid {obj}", obj
        if kind == "set":
            return (f"{_capitalize(topic_text)}: {obj}" if topic_text else f"Keep {obj}"), None
        if kind == "want":
            return _capitalize(obj), None
        verb = kind.split(":", 1)[1] if ":" in kind else m.group("verb")
        return f"{_capitalize(verb.lower())} {obj}", None
    return None


def find_directive_decisions(
    sentences: list[Sentence],
    *,
    classify,
    project_id: UUID | None = None,
    interaction_id: UUID | None = None,
) -> list[CandidateDecision]:
    """Build one CandidateDecision per distinct developer directive."""
    candidates: list[CandidateDecision] = []
    for sentence in sentences:
        matched = match_directive(sentence)
        if matched is None:
            continue
        title, rejected = matched
        if any(same_option(title, c.title) for c in candidates):
            continue

        rationale = find_rationale(sentence, sentences)
        evidence = [Evidence.from_sentence(sentence, "decision"), *rationale.evidence]
        alternatives = [Alternative(title, "selected", Evidence.from_sentence(sentence, "decision"))]
        if rejected:
            alternatives.append(Alternative(rejected, "rejected", Evidence.from_sentence(sentence, "alternative")))

        candidates.append(
            CandidateDecision(
                title=title[:250],
                description=f'Developer directive: "{sentence.text[:300]}"',
                decision_type=classify(f"{sentence.text} {rationale.reason_text or ''}"),
                chosen_option=title,
                confidence=DIRECTIVE_CONFIDENCE,
                reason_text=rationale.reason_text,
                reason_source_type=rationale.source_type,
                reason_confidence=rationale.confidence,
                alternatives=alternatives,
                evidence=evidence,
                status="proposed",
                project_id=project_id,
                interaction_id=interaction_id,
            )
        )
    return candidates
