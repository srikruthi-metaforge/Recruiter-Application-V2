"""Local JD scoring with inspectable evidence. No candidate-level caches or network calls."""
import json
import logging
import re
from functools import lru_cache
from pathlib import Path

import numpy as np
from rapidfuzz import process, fuzz

from . import service as core
from .semantic import local_model

LOG = logging.getLogger(__name__)
WEIGHTS = dict(required=35, projects=20, experience=15, semantic=10, domain=10,
               preferred=5, education=5)
DATA = json.loads((Path(__file__).parent / 'data/v3_skills.json').read_text(encoding='utf8'))
ALIASES = {}
for terms in core._load_taxonomy().values():
    for name in terms:
        ALIASES.setdefault(name.lower(), name)
for group in core.ALIAS_GROUPS:
    name = next((ALIASES[a] for a in group if a in ALIASES), group[0])
    ALIASES.update(dict.fromkeys(group, name))
for name, synonyms in DATA['aliases'].items():
    ALIASES.update(dict.fromkeys([name.lower(), *[x.lower() for x in synonyms]], name))
# Match longest labels first so "Azure DevOps" is one requirement.
TOKEN = re.compile(r'(?<![\w+])(?:' + '|'.join(map(re.escape, sorted(ALIASES, key=len, reverse=True))) +
                   r')(?![\w+#])', re.I)
FUZZY = [term for term in ALIASES if len(term) >= 7 and term.isalpha()]
PERSONAL = re.compile(r'(?im)^\s*(?:date of birth|dob|marital status|gender|religion|nationality|age|sex|hobbies|interests)\s*[:–-].*$')
HEAD = re.compile(r'^(mandatory(?: skills)?|requirements|required(?: skills)?|must[- ]have(?: skills)?|skills?|primary skills?|preferred(?: skills)?|nice[- ]to[- ]have|good to have|bonus|responsibilities|detailed jd|job description|duties)\s*(?:[:–—-]|$)\s*', re.I)
META = re.compile(r'^(?:position(?:/title)?|job title|title|role|location|open positions?|bill rate|notice period|customer round|qualification|education|domain specific|(?:overall |relevant |total )?exp(?:erience)?)\b[^:–-]{0,25}[:–-]', re.I)
ACTION = re.compile(r'\b(?:built|developed|used|implemented|integrated|designed|managed|configured|delivered|led|created|tested|validated|automated|maintained|deployed|supported|conducted|gathered|prepared|worked|performed|analyzed|coordinated)\b', re.I)


def clean(text):
    text = PERSONAL.sub('', text)
    text = core.EMAIL_RE.sub('', text)
    text = re.sub(r'(?im)^\s*(?:academic credentials|academic details)\s*:?\s*$', 'Education', text)
    text = re.sub(r'(?im)^\s*projects (?:handled|handed)\s*:?\s*$', 'Projects', text)
    text = re.sub(r'\b(\d{2})-(\d{2})-(\d{4})\b', r'\1/\2/\3', text)
    return core._clean_text(text)


def known(text):
    for m in TOKEN.finditer(text):
        term = m[0].lower()
        if term in {'go','can','room','lin','hal','sil'} and not core._contains_term(text, term):
            continue
        if term == 'r' and text[m.end():].startswith('&'):
            continue
        if term == 'c' and m.start() and text[m.start()-1] == '-':
            continue
        yield ALIASES[term]


def atom(item):
    item = item.strip(' .*:•·–-').lower()
    if not item or item in {'functional expertise','hands-on experience','basic knowledge'}:
        return []
    if item in ALIASES:
        return [ALIASES[item]]
    if item.isalpha() and len(item) >= 7:
        hit = process.extractOne(item, FUZZY, scorer=fuzz.ratio, score_cutoff=92)
        if hit:
            return [ALIASES[hit[0]]]
    found = list(known(item))
    if found:
        return found
    # Retain short new product names in structured lists, even outside the taxonomy.
    if len(item.split()) <= 5 and len(item) <= 64 and not re.search(r'\byears?\b|\byrs?\b', item):
        return [item]
    return []


def requirements(jd):
    buckets = {'required': [], 'preferred': []}
    mode = None
    prose = []
    for line in jd.replace('**','').splitlines():
        line = line.strip(' \t#•·*-–')
        if not line or META.match(line):
            continue
        header = HEAD.match(line)
        if header:
            label = header[1].lower()
            mode = ('preferred' if label.startswith(('pref','nice','good','bonus')) else
                    None if label in ('responsibilities','detailed jd','job description','duties') else 'required')
            line = line[header.end():]
        if not line:
            continue
        if not mode:
            # Extract technical details from prose without upgrading them to mandatory.
            if re.search(r'(?i)\b(?:is a plus|nice to have|preferred)\b', line):
                buckets['preferred'].extend((term,) for term in known(line))
                continue
            prose.append(line)
            continue
        if re.search(r'\d+\+?\s*(?:years?|yrs?)\b', line, re.I):
            buckets[mode].extend((name,) for name in known(line))
            continue
        line = re.sub(r'\(([^()]+)\)', r', \1', line)
        for part in re.split(r'\s*(?:[,;]|\s+&\s+|\s+and\s+|\s+-\s+)\s*', line, flags=re.I):
            if not part:
                continue
            choices = re.split(r'\s+or\s+|\s+/\s+', part, flags=re.I)
            terms = [t for choice in choices for t in atom(choice)]
            groups = [tuple(dict.fromkeys(terms))] if len(choices)>1 else [(t,) for t in terms]
            for group in groups:
                if group and group not in buckets[mode]:
                    buckets[mode].append(group)
    if not buckets['required']:
        buckets['required'] = [(x,) for x in dict.fromkeys(known('\n'.join(prose)))]
    required = buckets['required'] = list(dict.fromkeys(buckets['required']))
    buckets['preferred'] = [g for g in buckets['preferred'] if not set(g).intersection(t for r in required for t in r)]
    buckets['preferred'] = list(dict.fromkeys(buckets['preferred']))
    return buckets


@lru_cache(maxsize=1024)
def pattern(name):
    labels = [k for k,v in ALIASES.items() if v == name] or [name]
    return re.compile(r'(?<![\w+])(?:'+'|'.join(map(re.escape,labels))+r')(?![\w+#])',re.I)


def contains(text, name):
    if name.lower() in {'c','can','go','room database','lin','hal','sil'}:
        return core._contains_term(text,name)
    if name.lower() == 'sap' and re.search(r'(?i)bluetooth|\bMAP\b',text):
        return False
    if name.lower()=='r':
        return bool(re.search(r'\bR\b(?!&)',text))
    return bool(pattern(name).search(text))


def evidence(group, clauses):
    best = (0., 'missing')
    for term in group:
        for section, line in clauses:
            if not contains(line,term) or core._NEGATION_RE.search(line):
                continue
            if section in ('experience','projects') or (section in ('summary','header') and ACTION.search(line)):
                return (1., 'work')
            best = max(best, (.4,'training') if section=='certifications' else (.6,'listed'))
    if not best[0]:
        for term in group:
            for alt in DATA['related'].get(term, []):
                if any(contains(line,alt) and not core._NEGATION_RE.search(line) for _,line in clauses):
                    return (.3, 'related')
    return best


def _vectors(text):
    model = local_model()
    if model is None:
        raise RuntimeError('MiniLM unavailable')
    # Batches below the encoder's sampling limit cover every passage.
    tokens = model.tokenizer.encode(text).ids[1:-1]
    if len(tokens) > 32000:
        raise ValueError('Document exceeds local semantic processing budget')
    return np.concatenate([model.embed_tokens(tokens[i:i+3136]) for i in range(0, max(1,len(tokens)),3136)])


def domains(text):
    return core._detect_role_families(text) | {
        k for k,terms in DATA['domains'].items() if any(core._term_regex(t).search(text) for t in terms)
    }


def experience(resume, job, groups, title_domains, support):
    total = resume['years_experience']
    minimum = job['min_years_experience']
    overall = job['min_total_years']
    periods = []
    for role in resume['roles']:
        if not role['interval']:
            continue
        positive = ' '.join(c for c in core._CLAUSE_SPLIT_RE.split(role['text']) if not core._NEGATION_RE.search(c))
        count = sum(any(contains(positive,t) for t in group) for group in groups)
        if count >= min(2,len(groups)) or title_domains & domains(role['title_hint']):
            periods.append(role['interval'])
    merged,_ = core._merge_intervals(periods)
    relevant = round(sum(b-a for a,b in merged)/12,2)
    ratios = []
    if total and overall:
        ratios.append(min(1,total/overall))
    if minimum and total:
        # Undated evidence gets partial duration credit, never invented dated years.
        ratios.append(max(min(1,relevant/minimum), .6*support*min(1,total/minimum)))
    return min(ratios) if ratios else None, relevant


def score(resume_text, jd_text):
    text = clean(resume_text)
    jd = re.sub(r'(?im)^exp\s*[-:]','Experience:',core._clean_text(jd_text))
    job = core._parse_job_text(jd)
    groups = requirements(jd)
    if not groups['required']:
        raise ValueError('No structured or known requirements found')
    resume = core._parse_resume_text(text)
    clauses = [(section,line) for section,body in resume['sections'].items()
               for line in core._CLAUSE_SPLIT_RE.split(body) if line.strip()]
    parts, details = {}, {}
    for bucket,items in groups.items():
        if not items:
            continue
        matches = [evidence(g,clauses) for g in items]
        details[bucket] = [{'requirement':' or '.join(g),'credit':v,'source':src}
                           for g,(v,src) in zip(items,matches)]
        parts[bucket] = sum(v for v,_ in matches)/len(items)
        if bucket=='required':
            parts['projects'] = sum(src=='work' for _,src in matches)/len(items)
    title_domains = domains(' '.join(job['titles']))
    if title_domains:
        parts['domain'] = len(title_domains & domains(text))/len(title_domains)
    exp, relevant = experience(resume,job,groups['required'],title_domains,parts['required'])
    if exp is not None:
        parts['experience'] = exp
    if job['education_requirements']:
        # Accept any listed alternative rather than requiring every degree.
        alternatives = [a for line in job['education_requirements'] for a in re.split(r'/|\bor\b',line)
                        if core._parse_degree_info(a)[0]]
        if alternatives:
            parts['education'] = max(core._education_score(resume['sections'],[a])[0] or 0
                                     for a in alternatives)/100
    # Keep contact, rate and location fields out of semantic relevance.
    duty = job['responsibilities_text']
    semantic_jd = '\n'.join(job['titles'] + [line for line in jd.splitlines() if not META.match(line)])
    similarities = _vectors(text) @ _vectors(semantic_jd).T
    if duty and 'projects' in parts:
        work = '\n'.join(resume['sections'].get(k,'') for k in ('experience','projects')).strip()
        if work:
            # Compare work descriptions independently of the skills list.
            duty_fit = float(np.clip((_vectors(work) @ _vectors(duty).T).max(axis=0).mean(),0,1))
            parts['projects'] *= .65 + .35*duty_fit
    parts['semantic'] = float(np.clip(similarities.max(axis=0).mean(),0,1))
    active = sum(WEIGHTS[k] for k in parts)
    final = round(100*sum(WEIGHTS[k]*v for k,v in parts.items())/active,2)
    return dict(score=final, components={k:round(v*100,2) for k,v in parts.items()},
                evidence=details, total=resume['years_experience'], relevant=relevant,
                minimum=job['min_years_experience'], total_minimum=job['min_total_years'])
