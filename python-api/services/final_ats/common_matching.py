"""Open-vocabulary requirements and evidence matching for any role.

Short enumerations retain the existing technology matching. Long requirements
are kept as meaningful phrases rather than fragmented into arbitrary tokens.
Contextual credit requires shared factual words and demonstrated work.
"""
from __future__ import annotations

import re

from . import service as core, v3, v31

PREFIX = re.compile(
    r"^(?:(?:strong|good|excellent|proven|working|practical|hands[- ]on|demonstrated)\s+)*"
    r"(?:experience|expertise|knowledge|proficiency|understanding|familiarity)\s+(?:of|in|with)\s+",
    re.I,
)
ACTION = re.compile(
    r"\b(?:built|developed|implemented|managed|led|coordinated|created|designed|"
    r"maintained|configured|performed|prepared|delivered|conducted|supported|"
    r"processed|reconciled|resolved|analy[sz]ed|negotiated|audited|reviewed|"
    r"scheduled|trained|operated|validated|controlled|inspected|produced|"
    r"supervised|planned|monitored|handled|assessed|administered|organized|"
    r"organised|evaluated|documented|optimized|optimised|automated|"
    r"oversaw|established|executed|reported|recruited|sourced|interviewed)\b",
    re.I,
)
CAPABILITY_START = re.compile(
    r"^(?:ability to|responsible for|experience (?:in|with)|knowledge of|"
    r"proficiency in|strong understanding of|demonstrated ability to)\s+", re.I
)
TASK_START = re.compile(r"^(?:coordinate|maintain|perform|prepare|monitor|conduct|manage|develop|build|"
                        r"design|implement|operate|review|resolve|deliver|administer|process|support|"
                        r"create|analy[sz]e|reconcile|supervise|negotiate|validate|document)\b", re.I)
STOP = frozenset("""
a an the and or of for to with in on at by from into as is are be
strong good excellent relevant hands experience knowledge proficiency using
ability skills skill responsible various appropriate effective work working
developed develop development building build implemented implement
managed manage management performed perform conducted conduct provided
support supported professional required preferred minimum proven
""".split())
TRAIT = re.compile(
    r"^(?:(?:excellent|strong|good)\s+)?(?:interpersonal skills|team player|self[- ]motivated|"
    r"detail[- ]oriented|attention to detail|work under pressure|willingness to learn|"
    r"positive attitude|motivated|creative|curious|proactive|adaptable)(?:\b|$)", re.I
)
NEGATED_WORK = re.compile(r"\b(?:did not|didn't|not responsible for|not involved in|"
                          r"no practical|no hands[- ]on|without practical|without hands[- ]on)\b", re.I)
BAD_FRAGMENT = re.compile(r"^(?:and|or|with|of|in|for|to|such as|including|as well as)\s+", re.I)


def _strip_bullet(line):
    return re.sub(r"^\s*(?:[•·*#\-–—\uf0b7]+|\d+[.)])\s*", "", line).strip()


def _stem(word):
    # Conservative normalization of common plurals and work-action inflections.
    for suffix in ("ations", "ation", "ments", "ment", "ings", "ing", "ed", "es", "s"):
        if len(word) - len(suffix) >= 4 and word.endswith(suffix):
            return word[:-len(suffix)]
    return word


def tokens(text):
    return {_stem(word) for word in re.findall(r"[a-z][a-z0-9]+", text.casefold())
            if len(word) >= 3 and word not in STOP}


def prepare_jd(text):
    """Return structured text and independently reviewed soft attributes.

    A complete long clause is preserved through an encoded placeholder so
    the older list parser cannot split it on conjunctions. Short technology
    lists and their explicit alternatives keep the original parser behavior.
    """
    lines, placeholders, review = [], {}, []
    structured = False
    for original in text.splitlines():
        line = _strip_bullet(original)
        header = v3.HEAD.match(line)
        if header:
            structured = header[1].lower() not in ("responsibilities", "detailed jd", "job description", "duties")
            if not structured:
                lines.append(original)
                continue
            body = line[header.end():].strip()
            if not body:
                lines.append(original)
                continue
            # Preserve the heading, process its inline content separately.
            lines.append(header[1] + ":")
            line = body
        elif not structured or not line or v3.META.match(line):
            lines.append(original)
            continue
        if TRAIT.search(line):
            review.append(line)
            continue
        if re.search(r"\b\d+(?:\.\d+)?\+?\s*(?:years?|yrs?)\b", line, re.I):
            lines.append(line)
            continue
        known = list(dict.fromkeys(v3.known(line)))
        normalized = PREFIX.sub("", line).strip(" .")
        # Long free-form requirements and explicit ability statements carry
        # context. Where several identifiable products are named, retain the
        # products separately via the existing list parser.
        task_clause = len(line.split()) >= 5 and bool(TASK_START.match(line))
        if task_clause:
            # Preserve duties even when a generic taxonomy keyword such as
            # leadership occurs incidentally in the sentence.
            marker = "requirementphrase" + str(len(placeholders))
            placeholders[marker] = line.rstrip(".")
            lines.append(marker)
            continue
        is_clause = len(line.split()) >= 7 and (
            bool(PREFIX.match(line) or CAPABILITY_START.match(line)) or not known
        )
        if is_clause and not known and tokens(normalized):
            marker = "requirementphrase" + str(len(placeholders))
            placeholders[marker] = normalized
            lines.append(marker)
        elif is_clause and known and PREFIX.match(line):
            # A proficiency sentence can include unseen platform names.
            # Preserve the complete phrase when it describes one capability,
            # but keep explicit technology lists as alternatives/conjunctions.
            if len(known) == 1 and not re.search(r"[,;]", normalized):
                marker = "requirementphrase" + str(len(placeholders))
                placeholders[marker] = normalized
                lines.append(marker)
            else:
                lines.append(line)
        else:
            lines.append(normalized if PREFIX.match(line) and normalized else line)
    return "\n".join(lines), placeholders, review


def restore_groups(groups, placeholders):
    result = {}
    for bucket, items in groups.items():
        unique = []
        for group in items:
            terms = tuple(dict.fromkeys(placeholders.get(term.casefold(), term) for term in group))
            terms = tuple(term for term in terms if term and not BAD_FRAGMENT.match(term))
            if terms and frozenset(terms) not in {frozenset(item) for item in unique}:
                unique.append(terms)
        result[bucket] = unique
    return result


def contextual_credit(group, clauses, baseline):
    """Find a supporting work passage for an unfamiliar multi-word task.

    Known tools and product identifiers retain strict evidence matching.
    Similarity alone cannot establish a skill or satisfy a mandatory tool.
    """
    best = dict(baseline)
    for term in group:
        if term.casefold() in v3.ALIASES or term in v3.ALIASES.values():
            continue
        # Avoid fuzzy substitution for unknown product versions, codes and
        # acronyms. Unknown names can still receive exact-match credit.
        if re.search(r"\d|[+#]|\b[A-Z]{2,}\b", term):
            continue
        anchors = tokens(term)
        if len(anchors) < 2:
            continue
        candidates = []
        for section, line in clauses:
            if section not in ("experience", "projects") or not ACTION.search(line):
                continue
            if NEGATED_WORK.search(line):
                continue
            if v31.TRAINING_ONLY.search(line) and not v31.WORK_ACTION.search(line):
                continue
            shared = anchors & tokens(line)
            if len(shared) < 2 or len(shared) / len(anchors) < .50:
                continue
            candidates.append((len(shared) / len(anchors), line))
        if not candidates:
            continue
        candidates.sort(key=lambda item: item[0], reverse=True)
        query = v3._vectors(term)
        for overlap, passage in candidates[:4]:
            similarity = float((v3._vectors(passage) @ query.T).max())
            if similarity < .66:
                continue
            credit = min(.85, .55 + .15 * overlap + .15 * similarity)
            if credit > best["credit"]:
                best.update(credit=round(credit, 4), source="contextual_work")
    return best
