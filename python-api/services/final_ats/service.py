"""Production-grade, domain-agnostic Final-ATS scoring engine.

Key guarantees (applies to ANY JD and ANY resume — zero hardcoded candidate/role hacks):
- Boundary-safe technical matching preserving C++, C#, .NET, ASP.NET, Node.js, CI/CD, etc.
- Bidirectional alias expansion (Go <-> Golang, K8s <-> Kubernetes, Postgres <-> PostgreSQL, etc.).
- Open-vocabulary extraction: preserves unknown/niche technologies explicitly listed in the JD.
- Safe fuzzy matching (single-word tokens >= 6 chars, strict similarity >= 90%).
- Context-aware evidence checks:
  * Clause-scoped negation ("no experience with X", "never used X") -> NO_MATCH.
  * Practical demonstration (Experience/Projects) vs Mentioned-only (Summary/Skills list -> 0.5x).
  * Action/context mismatch (e.g. "X Testing" when JD requires building/developing "X" -> 0.25x).
- Real dated employment interval extraction & overlap merging:
  * Separates Total Professional Experience vs Relevant Experience (tied to JD skills/role).
  * Parses natural-language JD experience ranges ("4 to 7 years", "8-14 yrs", "minimum 5 yrs"),
    supporting multi-role JDs.
- Word-boundary education matcher (excludes certifications like "Scrum Master" from Master's degree)
  and checks field/specialization when specified.
- General JD role/title extraction & role-family alignment against candidate titles.
- Proportional weight redistribution when a JD omits Experience or Education (no free 70% points!).
- Separate Overall Score, ATS Score, Eligibility, Confidence, and Evidence Coverage,
  with configurable hard caps for missing mandatory/primary skills or missing relevant experience.
"""

from __future__ import annotations

from .semantic import local_model
import io
import json
import math
import re
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

FINAL_ATS_DIR = Path(__file__).resolve().parent
TAXONOMY_PATH = FINAL_ATS_DIR / "data" / "skills_taxonomy.json"

ALLOWED_EXTS = {".pdf", ".docx", ".doc", ".txt"}

# Base scoring weights (redistributed proportionally if a category is absent from the JD)
BASE_WEIGHTS = {
    "skill_match": 0.35,
    "semantic_similarity": 0.15,
    "project_evidence": 0.15,
    "domain_relevance": 0.10,
    "experience_match": 0.20,
    "education_match": 0.05,
}

# Supplementary domain-agnostic skills merged with the package data/skills_taxonomy.json
SUPPLEMENTARY_TAXONOMY: dict[str, list[str]] = {
    "automotive": ["ADAS", "Infotainment", "CAN", "CANoe", "CANalyzer", "UDS", "HIL", "SIL", "CAPL", "AUTOSAR", "LIN", "CAN FD"],
    "embedded": ["Qt", "QML", "Ethernet", "Embedded C", "RTOS", "UART", "SPI", "I2C", "FreeRTOS"],
    "android_platform": ["AOSP", "Android Automotive", "HAL", "VHAL", "System UI", "Voice Recognition", "Car Launcher"],
    "mobile_apps": ["MVVM", "Room Database", "Retrofit", "Jetpack Compose", "Dagger", "Hilt", "Coroutines"],
    "sap_utilities": ["SAP IS-U", "ABAP", "FICA", "S/4HANA", "SAP MM", "SAP SD", "SAP FICO", "SAP HANA", "SAP BW", "SAP C4C"],
    "data_platforms": ["PySpark", "Databricks", "Apache Iceberg", "Azure Data Factory", "Delta Lake", "AWS Glue"],
    "programming_languages": ["Golang", "C", "C++", "C#", "Objective-C", "Dart", "Elixir", "Groovy", "Shell Scripting"],
    "web_frameworks": ["Spring", "Hibernate", "JPA", "ASP.NET Core", "NestJS", "Redux", "Tailwind CSS", "GraphQL", "gRPC", "Microservices"],
    "data_ml": ["Distributed Systems", "System Design", "Apache Kafka", "Kafka", "RabbitMQ", "SQS", "Apache Spark", "Airflow", "ETL", "Data Warehousing", "Snowflake", "BigQuery", "dbt", "RAG", "LangChain", "Generative AI"],
    "cloud_devops": ["DevOps", "SRE", "Site Reliability Engineering", "Observability", "Prometheus", "Grafana", "OpenTelemetry", "Helm", "ArgoCD", "GitOps", "Terraform", "CloudFormation", "GCP", "Azure DevOps", "GitLab CI"],
    "databases": ["NoSQL", "Oracle SQL", "MS SQL Server", "MSSQL", "MariaDB", "ClickHouse", "CosmosDB", "Firestore", "Neo4j", "Couchbase"],
    "qa_testing": ["Manual Testing", "Automation Testing", "API Testing", "Functional Testing", "Regression Testing", "Integration Testing", "Performance Testing", "Load Testing", "Playwright", "Selenium", "Selenium WebDriver", "Appium", "RestAssured", "Cypress", "TestNG", "JUnit", "Pytest", "Cucumber", "BDD", "JMeter", "SDET", "Maven", "Gradle"],
    "product_management": ["Stakeholder Management", "Product Life Cycle", "Product Management", "Roadmapping", "SDLC", "Agile", "Scrum", "Kanban", "Technical Leadership", "Mentoring", "People Management"],
}

# Conservative bidirectional synonym/abbreviation groups
ALIAS_GROUPS: tuple[tuple[str, ...], ...] = (
    ("adas", "advanced driver assistance systems", "advanced driver-assistance systems"),
    ("can", "controller area network"), ("uds", "unified diagnostic services"),
    ("hil", "hardware-in-the-loop", "hardware in the loop", "hardware-in-loop"),
    ("sil", "software-in-the-loop", "software in the loop"),
    ("aosp", "android open source project", "android open-source project"),
    ("android automotive", "android automotive os", "aaos"),
    ("vhal", "vehicle hardware abstraction layer"), ("hal", "hardware abstraction layer"),
    ("mvvm", "model-view-viewmodel"), ("room database", "room", "android room"),
    ("sap is-u", "sap isu", "sap utilities"), ("fica", "sap fica", "fi-ca", "sap fi-ca"),
    ("abap", "sap abap"), ("s/4hana", "s4hana", "s/4 hana", "sap s/4hana"),
    ("apache airflow", "airflow"), ("apache iceberg", "iceberg"),
    ("go", "golang"),
    ("js", "javascript", "ecmascript"),
    ("ts", "typescript"),
    ("py", "python"),
    ("node", "node.js", "nodejs"),
    ("react", "react.js", "reactjs"),
    ("next", "next.js", "nextjs"),
    ("vue", "vue.js", "vuejs"),
    ("angular", "angularjs", "angular.js"),
    ("express", "express.js", "expressjs"),
    ("nest", "nestjs", "nest.js"),
    ("dotnet", ".net", ".net core", "dotnet core", "asp.net", "asp.net core"),
    ("csharp", "c#"),
    ("cpp", "c++"),
    ("postgres", "postgresql", "psql"),
    ("mongo", "mongodb"),
    ("mssql", "ms sql", "sql server", "ms sql server", "microsoft sql server"),
    ("oracle", "oracle sql", "oracle db", "oracle database"),
    ("k8s", "kubernetes"),
    ("aws", "amazon web services"),
    ("gcp", "google cloud", "google cloud platform"),
    ("azure", "microsoft azure"),
    ("ci/cd", "cicd", "ci cd", "continuous integration", "continuous delivery"),
    ("ml", "machine learning"),
    ("dl", "deep learning"),
    ("nlp", "natural language processing"),
    ("llm", "large language model", "large language models"),
    ("sre", "site reliability", "site reliability engineering"),
    ("rest", "rest api", "restful", "restful api"),
    ("nosql", "non-relational database", "non-relational databases", "document database"),
    ("distributed systems", "distributed system", "distributed architecture"),
    ("product life cycle", "product lifecycle", "product development lifecycle"),
    ("sdlc", "software development life cycle", "software development lifecycle"),
    ("stakeholder management", "stakeholder communication", "managing stakeholders"),
    ("oop", "object-oriented programming", "object oriented programming"),
    ("tdd", "test-driven development", "test driven development"),
    ("bdd", "behavior-driven development", "behaviour-driven development"),
    ("iac", "infrastructure as code"),
    ("kafka", "apache kafka"),
    ("spark", "apache spark"),
    ("pmp", "project management professional"),
    ("cka", "certified kubernetes administrator"),
    ("playwright", "playwright automation"),
    ("selenium", "selenium webdriver"),
)

_ALIAS_MAP: dict[str, set[str]] = {}
for _grp in ALIAS_GROUPS:
    _norm_grp = {" ".join(x.lower().split()) for x in _grp}
    for _item in _norm_grp:
        _ALIAS_MAP.setdefault(_item, set()).update(_norm_grp)

# Stopwords for TF-IDF & unknown-term filtering
_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "from",
    "has", "have", "in", "is", "it", "its", "of", "on", "or", "that", "the",
    "to", "was", "were", "will", "with", "this", "these", "those", "you",
    "your", "we", "our", "their", "they", "been", "being", "can", "may",
    "should", "would", "could", "such", "also", "into", "over", "about",
    "more", "most", "other", "than", "then", "there", "when", "where", "which",
    "while", "who", "all", "any", "both", "each", "not", "no", "only", "own",
    "same", "so", "too", "very", "just", "using", "used", "use", "work",
    "working", "strong", "experience", "years", "year", "yrs", "yr", "role",
    "skills", "skill", "required", "preferred", "nice", "good", "understanding",
    "knowledge", "ability", "build", "building", "across", "secure", "maintainable",
    "must", "plus", "minimum", "maximum", "responsibilities", "requirements",
})

_NON_SKILL_WORDS = frozenset({
    "and", "or", "the", "with", "for", "from", "etc", "via", "plus", "bonus",
    "preferred", "required", "mandatory", "minimum", "years", "yrs", "experience",
    "role", "position", "strong", "hands", "on", "in", "of", "to", "a", "an",
    "software engineer", "senior software engineer", "engineer", "developer",
    "description", "skills", "skill", "understanding", "knowledge", "ability",
    "proven", "excellent", "good", "solid", "deep", "high", "low", "stack",
    "team", "teams", "client", "clients", "business", "system", "systems",
})

EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
PHONE_RE = re.compile(r"(?<!\d)(\+?\d{1,3}[\s.-]?)?(\(?\d{2,4}\)?[\s.-]?){2,4}\d{3,4}(?!\d)")
# Requires explicit experience noun so "5 years warranty" or "10 years ago" never matches!
STATED_EXP_RE = re.compile(
    r"\b(?:having|with|over|nearly|approx(?:imately)?|more\s+than|at\s+least|around|about)?\s*"
    r"(\d+(?:\.\d+)?)\+?\s*(?:years?|yrs?)\s+(?:of\s+)?"
    r"(?:(?:overall|total|professional|work|industry|relevant|hands[- ]on|software|technical|it|practical)\s+)*"
    r"(?:experience|exp\.?)\b",
    re.IGNORECASE,
)

# Date interval extraction
_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_DATE_ATOM = (
    r"(?:(?:\d{1,2}\s+)?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*[\s',.\-/]*\d{4}"
    r"|(?:\d{1,2}/)?\d{1,2}/\d{4}"
    r"|\d{4}-\d{1,2}"
    r"|q[1-4]\s*\d{4}"
    r"|(?:19|20)\d{2})"
)
_DATE_END_ATOM = rf"(?:present|current|now|till\s+date|till\s+now|ongoing|to\s+date|{_DATE_ATOM})"
DATE_RANGE_RE = re.compile(
    rf"\b(?P<start>{_DATE_ATOM})\s*(?:-|–|—|to)\s*(?P<end>{_DATE_END_ATOM})\b",
    re.IGNORECASE,
)

# Natural-language JD experience extraction
_JD_EXP_RANGE_RE = re.compile(
    r"\b(?P<lo>\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(?P<hi>\d+(?:\.\d+)?)\+?\s*(?:years?|yrs?)\b"
    r"(?:\s+(?:of\s+)?(?:experience\s+)?(?:for|in|as)\s+(?P<label>[A-Za-z][A-Za-z0-9 &/\-]{2,45}))?",
    re.IGNORECASE,
)
_JD_EXP_MIN_RE = re.compile(
    r"\b(?:minimum(?:\s+of)?|at\s+least|over|more\s+than|requires?)\s*(?P<val>\d+(?:\.\d+)?)\+?\s*(?:years?|yrs?)\b"
    r"|\b(?P<plus>\d+(?:\.\d+)?)\+\s*(?:years?|yrs?)\b"
    r"|\bexperience\s*[:\-–—]\s*(?P<lbl>\d+(?:\.\d+)?)\+?\s*(?:years?|yrs?)\b",
    re.IGNORECASE,
)

# Education parsing (word-boundary safe; rejects certifications like "Scrum Master")
_NON_ACADEMIC_CERT_RE = re.compile(
    r"\b(?:scrum\s+master|master\s+trainer|certified|certification|pmp|cka|ckad|cissp|istqb|six\s+sigma|aws\s+certified|azure\s+certified|qspiders|coursera|udemy|completion\s+certificate)\b",
    re.IGNORECASE,
)
_DEGREE_PATTERNS: tuple[tuple[str, int, str], ...] = (
    (r"\b(?:ph\.?\s*d\.?|doctorate|doctor\s+of\s+philosophy)\b", 4, "Ph.D"),
    (r"\b(?:m\.?\s*tech|master\s+of\s+technology)\b", 3, "M.Tech"),
    (r"\b(?:m\.?\s*e\.?|master\s+of\s+engineering)\b", 3, "M.E."),
    (r"\b(?:m\.?\s*s\.?|m\.?\s*sc\.?|master\s+of\s+science)\b", 3, "M.Sc/M.S."),
    (r"\b(?:m\.?\s*c\.?\s*a\.?|master\s+of\s+computer\s+applications)\b", 3, "MCA"),
    (r"\b(?:m\.?\s*b\.?\s*a\.?|master\s+of\s+business\s+administration)\b", 3, "MBA"),
    (r"\b(?:pgdm|pgdca|post\s+graduate\s+diploma)\b", 3, "PGDM"),
    (r"\bmaster(?:'?s)?(?:\s+degree|\s+in\b|\s+of\b)", 3, "Masters"),
    (r"\b(?:b\.?\s*tech|bachelor\s+of\s+technology)\b", 2, "B.Tech"),
    (r"\b(?:b\.?\s*e\.?|bachelor\s+of\s+engineering)\b", 2, "B.E."),
    (r"\b(?:b\.?\s*s\.?|b\.?\s*sc\.?|bachelor\s+of\s+science)\b", 2, "B.Sc/B.S."),
    (r"\b(?:b\.?\s*c\.?\s*a\.?|bachelor\s+of\s+computer\s+applications)\b", 2, "BCA"),
    (r"\b(?:b\.?\s*b\.?\s*a\.?|bachelor\s+of\s+business\s+administration)\b", 2, "BBA"),
    (r"\b(?:b\.?\s*com\.?|bachelor\s+of\s+commerce)\b", 2, "B.Com"),
    (r"\b(?:b\.?\s*a\.?|bachelor\s+of\s+arts)\b", 2, "B.A."),
    (r"\bbachelor(?:'?s)?(?:\s+degree|\s+in\b|\s+of\b)?\b", 2, "Bachelors"),
    (r"\b(?:associate(?:'?s)?\s+degree|diploma|polytechnic)\b", 1, "Diploma/Associate"),
)
_EDU_FIELD_GROUPS: tuple[tuple[str, ...], ...] = (
    ("computer science", "computer science and engineering", "computer science & engineering", "cse", "cs"),
    ("information technology", "it"),
    ("software engineering",),
    ("electronics", "electronics and communication", "electronics/telecommunications", "electronics & communication", "ece"),
    ("electrical engineering", "electrical", "ee"),
    ("mechanical engineering", "mechanical"),
    ("civil engineering", "civil"),
    ("data science",),
    ("mathematics", "math"),
    ("statistics",),
    ("finance",),
    ("accounting", "commerce"),
    ("business administration", "business management"),
)
_EDU_EQUIV_RE = re.compile(
    r"\b(?:or\s+equivalent|related\s+(?:field|discipline|degree|major)|any\s+(?:engineering|graduate|degree))\b",
    re.IGNORECASE,
)

# Section detection
SECTION_ALIASES = {
    "education": ["education", "education and training", "educational qualification", "education qualifications", "academic background", "academic qualifications", "qualifications"],
    "experience": ["experience", "work experience", "professional experience", "employment history", "work history", "career history", "employment"],
    "projects": ["projects", "project details", "project experience", "professional projects", "personal projects", "academic projects", "key projects", "technical projects"],
    "skills": ["skills", "core skills", "technical skills", "core competencies", "key skills", "technical expertise", "skills & tools", "tools and technologies"],
    "certifications": ["certification", "certifications", "certificates", "licenses", "licenses & certifications", "professional certifications"],
    "languages": ["languages", "spoken languages"],
    "summary": ["summary", "professional summary", "career summary", "objective", "profile", "about", "about me"],
}
EXPECTED_SECTIONS = ["experience", "education", "skills"]

# Strict line-anchored irrelevant markers (won't falsely hit "business interests"!)
_IRRELEVANT_LINE_RES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("hobbies", re.compile(r"^\s*(?:hobbies|hobbies\s*(?:&|and)\s*interests)\s*[:\-–—]?", re.I)),
    ("interests", re.compile(r"^\s*interests\s*[:\-–—]?\s*$", re.I)),
    ("references", re.compile(r"\breferences\s+available\s+upon\s+request\b", re.I)),
    ("marital status", re.compile(r"\bmarital\s+status\b", re.I)),
    ("date of birth", re.compile(r"\b(?:date\s+of\s+birth|dob)\s*[:\-]", re.I)),
)

# JD marker regexes (line-start anchored so prose words like "play a key role" NEVER cut sections!)
_JD_REQUIRED_HDR = re.compile(r"^\s*(?:required(?:\s+skills)?|requirements|must[- ]have(?:\s+skills)?|mandatory(?:\s+skills)?|minimum\s+qualifications|basic\s+qualifications|skills?)\s*(?:[:\-–—]|$)", re.I)
_JD_PREFERRED_HDR = re.compile(r"^\s*(?:preferred(?:\s+skills|\s+qualifications)?|nice[- ]to[- ]have|bonus(?:\s+skills)?|good\s+to\s+have|desired(?:\s+skills)?)\b\s*[:\-–—]?", re.I)
_JD_RESP_HDR = re.compile(r"^\s*(?:role\s+description|responsibilities|job\s+description|what\s+you(?:'ll|\s+will)\s+do|duties)\s*[:\-–—]?", re.I)
_JD_PRIMARY_SKILL_LINE = re.compile(r"^\s*(?:primary\s+)?skills?\s*[:\-–—]\s*(.+)$", re.I)
_JD_TITLE_LINE = re.compile(r"^\s*(?:role|job\s*title|position(?:\s*/\s*title)?|title)\s*[:\-–—]\s*(.+)$", re.I)
_JD_EDU_LINE = re.compile(r"^\s*(?:education|qualification|qualifications|degree)\s*[:\-–—]\s*(.+)$", re.I)

# Context-aware evidence checks
_NEGATION_RE = re.compile(
    r"\b(?:no\s+(?:hands[- ]on\s+)?experience|not\s+experienced|without\s+experience|"
    r"never\s+used|lack(?:s|ing)?|no\s+knowledge|not\s+familiar|unfamiliar|"
    r"no\s+exposure|zero\s+experience)\b",
    re.I,
)
# Split contrast clauses without breaking a negated list such as "no experience in X, Y".
_CLAUSE_SPLIT_RE = re.compile(
    r"(?<=[.!?;])\s+|\n+|\s+(?:but|however|whereas|although)\s+|,\s*(?="
    + _NEGATION_RE.pattern + r")", re.I
)
_BUILD_CONTEXT_RE = re.compile(
    r"\b(?:build|building|develop|developing|design|designing|architect|architecting|"
    r"implement|implementing|create|creating|write|writing|code|coding|engineer|engineering|"
    r"maintain|maintaining|ship|deploy|own)\b",
    re.I,
)
_TEST_ONLY_PHRASE_RE = re.compile(
    r"\b(?:testing|tested|qa|quality\s+assurance|automation\s+testing|manual\s+testing|"
    r"test\s+(?:cases?|scenarios?|scripts?|suites?|strategies?))\b",
    re.I,
)

# Role families (general — prevents QA/Tester from aligning with Software Engineer, etc.)
ROLE_FAMILIES: dict[str, tuple[str, ...]] = {
    "automotive_platform": ("aosp", "android automotive", "aaos", "vhal"),
    "qt": ("qt", "qml"),
    "sap": ("sap is-u", "sap utilities", "sap consultant", "sap fico", "sap mm", "sap sd", "abap", "s/4hana"),
    "software_engineering": (
        "software engineer", "software developer", "backend engineer", "backend developer",
        "full stack", "fullstack", "frontend engineer", "frontend developer",
        "application developer", "systems engineer", "platform engineer", "web developer",
        "golang developer", "python developer", "java developer", "node developer",
    ),
    "qa_testing": (
        "qa", "quality assurance", "quality analyst", "sdet", "test engineer",
        "automation tester", "manual tester", "software tester", "qa engineer",
        "qa analyst", "automation engineer", "verification engineer",
    ),
    "devops_sre": (
        "devops", "sre", "site reliability", "infrastructure engineer",
        "cloud engineer", "release engineer", "systems administrator",
    ),
    "data_ml": (
        "data engineer", "data scientist", "data analyst", "ml engineer",
        "machine learning engineer", "ai engineer", "analytics engineer",
        "business intelligence",
    ),
    "product_management": (
        "product manager", "program manager", "project manager", "scrum master",
        "business analyst", "product owner",
    ),
    "mobile": (
        "android engineer", "mobile developer", "android developer", "ios developer", "flutter developer",
        "react native developer",
    ),
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _norm(text: str) -> str:
    return " ".join(str(text or "").strip().lower().split())


def _term_regex(term: str) -> re.Pattern[str]:
    if _norm(term) == "c":
        return re.compile(r"(?<![a-z0-9-])c(?![a-z0-9+#])", re.I)
    escaped = re.escape(_norm(term))
    return re.compile(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", re.IGNORECASE)


def _expand_aliases(term: str) -> set[str]:
    nt = _norm(term)
    if not nt:
        return set()
    out = {nt}
    if nt in _ALIAS_MAP:
        out.update(_ALIAS_MAP[nt])
    compact = nt.replace(".", "").replace("-", "")
    if compact in _ALIAS_MAP:
        out.update(_ALIAS_MAP[compact])
    return out


def _contains_term(text: str, term: str, *, use_aliases: bool = True) -> bool:
    if not text or not term:
        return False
    nt_text = _norm(text)
    candidates = _expand_aliases(term) if use_aliases else {_norm(term)}
    for cand in candidates:
        if not cand:
            continue
        # Guard ambiguous ultra-short token "go" against ordinary English verb usage
        # when checking standalone prose (match "Go" in skills/tech lists or capitalized/technical context)
        if cand in {"can", "lin", "sil", "hal", "room"}:
            # Avoid English verbs, meeting rooms and personal names.
            if re.search(rf"\b{cand.upper()}\b", text) or text.strip().lower() == cand:
                return True
            if cand == "room" and re.search(r"\bRoom\b", text) and re.search(r"(?i)\b(android|retrofit|mvvm|kotlin|jetpack|sqlite|dao)\b", text):
                return True
            if cand == "can" and re.search(r"\bcan (?:bus|protocol|fd)\b", nt_text):
                return True
            continue
        if cand == "go":
            # Match capitalized "Go", "Golang", or "go" paired with tech words / list delimiters
            if re.search(r"\bgolang\b", text, re.I):
                return True
            if re.search(r"(?<![a-z0-9])Go(?![a-z0-9])", text):
                # Avoid sentence-initial "Go to..."
                if re.search(r"(?<![a-z0-9])Go(?!\s+(?:to|through|beyond|ahead|back|live)\b)(?![a-z0-9])", text):
                    return True
            if re.search(r"[,;/|]\s*go\s*(?:[,;/|]|$)|\bgo\s+(?:microservices?|apis?|services?|developer|engineer|lang|routines?|programming|backend)\b", nt_text):
                return True
            continue
        if _term_regex(cand).search(nt_text):
            return True
    return False


def _dedupe_by_alias_group(skills: list[str]) -> list[str]:
    """Ensure alias pairs like 'SRE' and 'Site Reliability Engineering' are never double-counted."""
    seen_groups: set[str] = set()
    result: list[str] = []
    for skill in skills:
        aliases = _expand_aliases(skill)
        group_key = sorted(aliases)[0] if aliases else _norm(skill)
        if group_key not in seen_groups:
            seen_groups.add(group_key)
            result.append(skill)
    return result
def _canonicalize(term: str, canonical_index: dict[str, str]) -> str:
    nt = _norm(term)
    if nt in canonical_index:
        return canonical_index[nt]
    for alias in sorted(_expand_aliases(term)):
        if alias in canonical_index:
            return canonical_index[alias]
    return " ".join(term.strip().split())


def _module_installed(name: str) -> bool:
    try:
        __import__(name)
        return True
    except ImportError:
        return False


def get_capabilities() -> dict[str, Any]:
    return {
        "localMiniLMReady": local_model() is not None,
        "finalAtsDirFound": FINAL_ATS_DIR.exists(),
        "taxonomyFound": TAXONOMY_PATH.exists(),
        "pymupdfInstalled": _module_installed("pymupdf") or _module_installed("fitz"),
        "pdfplumberInstalled": _module_installed("pdfplumber"),
        "pythonDocxInstalled": _module_installed("docx"),
        "mammothInstalled": _module_installed("mammoth"),
        "sklearnInstalled": _module_installed("sklearn"),
        "rapidfuzzInstalled": _module_installed("rapidfuzz"),
        "sentenceTransformersInstalled": _module_installed("sentence_transformers"),
        "anthropicInstalled": _module_installed("anthropic"),
    }


def _load_taxonomy() -> dict[str, list[str]]:
    merged: dict[str, list[str]] = {}
    if TAXONOMY_PATH.exists():
        raw = json.loads(TAXONOMY_PATH.read_text(encoding="utf-8"))
        for k, v in raw.items():
            merged[k] = list(v)
    for cat, items in SUPPLEMENTARY_TAXONOMY.items():
        existing = {x.lower() for x in merged.get(cat, [])}
        bucket = merged.setdefault(cat, [])
        for item in items:
            if item.lower() not in existing:
                bucket.append(item)
                existing.add(item.lower())
    return merged


def _build_canonical_index(taxonomy: dict[str, list[str]]) -> dict[str, str]:
    index: dict[str, str] = {}
    for items in taxonomy.values():
        for skill in items:
            norm_s = _norm(skill)
            index[norm_s] = skill
            # Map known aliases onto the taxonomy's canonical name if not already defined
            for alias in _expand_aliases(skill):
                if alias not in index:
                    index[alias] = skill
    # Prefer "Go" / "Golang" cleanly as "Go (Golang)"? Keep "Go" if present, map golang->Go
    if "go" in index:
        index["golang"] = index["go"]
    return index


def _clean_text(text: str) -> str:
    text = text.replace("\ufeff", "").replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00a0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_text_from_bytes(data: bytes, filename: str) -> str:
    ext = Path(filename or "doc.txt").suffix.lower()
    if ext not in ALLOWED_EXTS:
        raise ValueError(f"Unsupported file type '{ext}'. Allowed: PDF, DOCX, DOC, TXT.")
    if not data:
        raise ValueError("Uploaded file is empty.")

    if ext == ".txt":
        text = _clean_text(data.decode("utf-8", errors="replace"))
        if not text:
            raise ValueError("Uploaded text file is empty.")
        return text

    if ext in (".pdf", ".docx"):
        try:
            from .resume_parser import extract_text as fa_extract_text

            with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
                tmp.write(data)
                tmp_path = Path(tmp.name)
            try:
                text = _clean_text(fa_extract_text(tmp_path, max_mb=15))
                if text:
                    return text
            finally:
                tmp_path.unlink(missing_ok=True)
        except Exception:
            pass

    if ext == ".pdf":
        import pymupdf

        with pymupdf.open(stream=data, filetype="pdf") as doc:
            text = _clean_text("\n".join(page.get_text("text") for page in doc))
        if text:
            return text
        raise ValueError("No readable text found in PDF (it may be scanned/image-only).")

    if ext == ".docx":
        import mammoth

        res = mammoth.extract_raw_text(io.BytesIO(data))
        text = _clean_text(res.value or "")
        if text:
            return text
        raise ValueError("No readable text found in DOCX file.")

    try:
        import asyncio
        from src.extractResumeText import extract_resume_text  # type: ignore

        result = asyncio.run(extract_resume_text(data, filename))
        text = _clean_text((result or {}).get("text") or "")
        if text:
            return text
    except Exception:
        pass

    raise ValueError("Legacy .doc could not be extracted. Please convert to .docx or .pdf.")


# ---------------------------------------------------------------------------
# Resume parsing & dated experience calculator
# ---------------------------------------------------------------------------
def _parse_date_atom(raw: str, *, is_end: bool, ref_date: datetime) -> int | None:
    low = raw.strip().lower().strip(".,; ")
    if low in ("present", "current", "now", "till date", "till now", "ongoing", "to date"):
        return ref_date.year * 12 + (ref_date.month - 1) + 1
    if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", low):
        try:
            low = datetime.strptime(low, "%d/%m/%Y").strftime("%m/%Y")
        except ValueError:
            return None
    m = re.match(r"^(\d{1,2})/(\d{4})$", low)
    if m:
        mon, yr = int(m.group(1)), int(m.group(2))
        if 1 <= mon <= 12 and 1950 <= yr <= 2100:
            return yr * 12 + (mon - 1) + (1 if is_end else 0)
    m = re.match(r"^(\d{4})-(\d{1,2})$", low)
    if m:
        yr, mon = int(m.group(1)), int(m.group(2))
        if 1 <= mon <= 12 and 1950 <= yr <= 2100:
            return yr * 12 + (mon - 1) + (1 if is_end else 0)
    m = re.match(r"^q([1-4])\s*(\d{4})$", low)
    if m:
        q, yr = int(m.group(1)), int(m.group(2))
        mon = (q * 3) if is_end else ((q - 1) * 3 + 1)
        return yr * 12 + (mon - 1) + (1 if is_end else 0)
    m = re.search(r"([a-z]{3,9})[\s',.\-/]*(\d{4})", low)
    if m and m.group(1) in _MONTHS:
        mon, yr = _MONTHS[m.group(1)], int(m.group(2))
        if 1950 <= yr <= 2100:
            return yr * 12 + (mon - 1) + (1 if is_end else 0)
    m = re.match(r"^(\d{4})$", low)
    if m:
        yr = int(m.group(1))
        if 1950 <= yr <= 2100:
            return yr * 12
    return None


def _merge_intervals(intervals: list[tuple[int, int]]) -> tuple[list[tuple[int, int]], int]:
    valid = [(s, e) for s, e in intervals if e > s]
    if not valid:
        return [], 0
    raw_sum = sum(e - s for s, e in valid)
    valid.sort()
    merged: list[list[int]] = [[valid[0][0], valid[0][1]]]
    for s, e in valid[1:]:
        if s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    out = [(s, e) for s, e in merged]
    merged_sum = sum(e - s for s, e in out)
    return out, max(0, raw_sum - merged_sum)


def _find_sections(text: str) -> dict[str, str]:
    alias_map = {a.lower(): canon for canon, aliases in SECTION_ALIASES.items() for a in aliases}
    sections: dict[str, str] = {}
    current = "header"
    buf: list[str] = []

    def flush() -> None:
        if buf:
            content = "\n".join(buf).strip()
            if content:
                sections[current] = (sections.get(current, "") + "\n" + content).strip()

    for line in text.split("\n"):
        cleaned_hdr = re.sub(r"^[•*\-–—\s]+", "", line).strip().lower().rstrip(":–—-")
        if re.match(r"^project\s*#?\d+\s*[:\-]", cleaned_hdr) and current != "experience":
            flush()
            current, buf = "projects", [line]
        elif 0 < len(cleaned_hdr) < 42 and cleaned_hdr in alias_map:
            flush()
            current = alias_map[cleaned_hdr]
            buf = []
        else:
            buf.append(line)
    flush()
    return {k: v for k, v in sections.items() if v.strip()}


def _split_experience_roles(exp_text: str, ref_date: datetime) -> list[dict[str, Any]]:
    """Split experience section into dated role blocks (handles PDF line-wrapped dates)."""
    if not exp_text.strip():
        return []
    lines = [l.strip() for l in exp_text.split("\n") if l.strip() and l.strip() != "|"]
    roles: list[dict[str, Any]] = []
    current_lines: list[str] = []
    current_range: tuple[int, int] | None = None

    def flush() -> None:
        if current_lines:
            roles.append({
                "text": "\n".join(current_lines),
                "interval": current_range,
                "title_hint": current_lines[0] if current_lines else "",
            })

    for line in lines:
        dm = DATE_RANGE_RE.search(line)
        if dm:
            s = _parse_date_atom(dm.group("start"), is_end=False, ref_date=ref_date)
            e = _parse_date_atom(dm.group("end"), is_end=True, ref_date=ref_date)
            iv = (s, e) if (s is not None and e is not None and e > s) else None
            # Consecutive single-line employers each own a separate dated interval.
            if current_range is not None and iv is not None:
                # If this line is a bare date line belonging to the last 1-2 header lines, split before the title
                bare = DATE_RANGE_RE.sub("", line).strip(" |–—-,()")
                if not bare and len(current_lines) >= 3:
                    header_tail = current_lines[-2:] if not current_lines[-2].startswith("•") else current_lines[-1:]
                    current_lines[:] = current_lines[:-len(header_tail)]
                    flush()
                    current_lines[:] = header_tail + [line]
                else:
                    flush()
                    current_lines[:] = [line]
                current_range = iv
            else:
                current_lines.append(line)
                if iv is not None and current_range is None:
                    current_range = iv
        else:
            current_lines.append(line)
    flush()
    return roles


def _guess_name(text: str) -> str | None:
    for line in text.split("\n")[:5]:
        c = line.strip()
        if not c or EMAIL_RE.search(c) or PHONE_RE.search(c):
            continue
        if len(c.split()) <= 5 and len(c) < 60:
            return c
    return None


def _parse_resume_text(raw_text: str, *, ref_date: datetime | None = None) -> dict[str, Any]:
    now = ref_date or datetime.now(timezone.utc)
    cleaned = _clean_text(raw_text)
    cleaned = re.sub(r"(?i)\btill\s+date\b", "till date", cleaned)
    sections = _find_sections(cleaned)
    email_m = EMAIL_RE.search(cleaned)
    phone_m = PHONE_RE.search(cleaned)

    roles = _split_experience_roles(sections.get("experience", ""), now)
    project_roles = _split_experience_roles(sections.get("projects", ""), now)
    dated_intervals = [r["interval"] for r in roles if r["interval"] is not None]
    merged_total, overlap_months = _merge_intervals(dated_intervals)
    total_months_dated = sum(e - s for s, e in merged_total)
    dated_years = round(total_months_dated / 12.0, 2) if total_months_dated > 0 else None

    stated_matches = STATED_EXP_RE.findall(cleaned)
    stated_years = max((float(m) for m in stated_matches), default=None)

    # An explicit duration is a lower bound, not a dated employment interval.
    numbers = "zero one two three four five six seven eight nine ten eleven twelve".split()
    for duration in re.findall(r"\b(" + "|".join(numbers[1:]) + r")\s+years?['’]?\s+(?:of\s+)?experience\b", sections.get("experience","").lower()):
        stated_years = max(stated_years or 0, float(numbers.index(duration)))
    # Prefer dated employment verification; fall back to explicit stated experience wording.
    total_years = dated_years if dated_years is not None else stated_years
    exp_verified_by_dates = dated_years is not None

    # Candidate role/title signals: header, summary opening line, and role block title hints
    title_corpus_parts: list[str] = []
    if "header" in sections:
        title_corpus_parts.append(sections["header"])
    if "summary" in sections:
        title_corpus_parts.append(sections["summary"].split(".")[0])
    for r in roles:
        title_corpus_parts.append(r["title_hint"])
        # Also include line 2 of role block (company or role when line-wrapped)
        r_lines = r["text"].split("\n")
        if len(r_lines) > 1 and not r_lines[1].startswith("•"):
            title_corpus_parts.append(r_lines[1])

    return {
        "raw_text": cleaned,
        "name": _guess_name(cleaned),
        "email": email_m.group(0) if email_m else None,
        "phone": phone_m.group(0) if phone_m else None,
        "years_experience": total_years,
        "dated_years": dated_years,
        "stated_years": stated_years,
        "exp_verified_by_dates": exp_verified_by_dates,
        "overlap_months_deduped": overlap_months,
        "roles": roles,
        "project_roles": project_roles,
        "title_corpus": "\n".join(title_corpus_parts),
        "sections": sections,
    }


# ---------------------------------------------------------------------------
# Job description parsing (open-vocabulary, natural-language exp, title, edu)
# ---------------------------------------------------------------------------
def _parse_job_text(raw_text: str) -> dict[str, Any]:
    cleaned = _clean_text(raw_text)
    if not cleaned:
        raise ValueError("Job description text is empty.")

    cleaned = re.sub(r"(?m)^[ \t]*#{1,6}[ \t]+", "", cleaned.replace("**", ""))
    if len(re.findall(r"[A-Za-z0-9][\w+#.]*", cleaned)) < 2:
        raise ValueError("Please include a role and its required skills or responsibilities.")
    lines = [l.strip() for l in cleaned.split("\n") if l.strip()]
    titles: list[str] = []
    primary_skill_lines: list[str] = []
    required_lines: list[str] = []
    preferred_lines: list[str] = []
    resp_lines: list[str] = []
    edu_lines: list[str] = []

    explicit_requirements = False
    current_bucket = "required"
    experience_lines = []
    overall_min = None
    relevant_min = None
    for line in lines:
        if re.match(r"^(?:location|notice period|bill rate|open positions|customer round|work mode)\s*:", line, re.I):
            continue
        label = re.match(r"^(overall|total|relevant)\s+experience\s*[:–—-]", line, re.I)
        if label:
            minimum = re.match(r"\s*(\d+(?:\.\d+)?)\+?\s*(?:(?:to|[-–—])\s*\d+(?:\.\d+)?\+?\s*)?(?:years?|yrs?)\b",
                               line[label.end():], re.I)
            if minimum and 0 < float(minimum[1]) <= 50:
                if label[1].lower() == "relevant":
                    relevant_min = float(minimum[1])
                else:
                    overall_min = float(minimum[1])
        if label or re.match(r"^experience\s*[:–—-]", line, re.I):
            experience_lines.append(line)
            # Preserve skills in prose such as "Experience: 3 years in Python".
            if re.search(r"\b(?:in|using|with)\s+", line, re.I):
                required_lines.append(line)
            continue
        tm = _JD_TITLE_LINE.match(line)
        if tm:
            raw_t = tm.group(1).strip()
            # Split compound titles like "Software Engineer & Senior Software Engineer"
            for part in re.split(r"\s*(?:&|/|,|\band\b)\s*", raw_t):
                p = part.strip(" .–—-")
                if p and len(p) >= 3:
                    titles.append(p)
            continue
        pm = _JD_PRIMARY_SKILL_LINE.match(line)
        if pm:
            val = pm.group(1).strip()
            if val:
                primary_skill_lines.append(val)
                required_lines.append(val)
            else:
                current_bucket = "required"
            continue
        em = _JD_EDU_LINE.match(line)
        if em:
            edu_lines.append(em.group(1).strip())
            continue
        if pref := _JD_PREFERRED_HDR.match(line):
            current_bucket = "preferred"
            after = line[pref.end():].strip()
            if after:
                preferred_lines.append(after)
            continue
        if req := _JD_REQUIRED_HDR.match(line):
            explicit_requirements = True
            current_bucket = "required"
            after = line[req.end():].strip()
            if after:
                required_lines.append(after)
            continue
        if _JD_RESP_HDR.match(line):
            current_bucket = "resp"
            after = re.split(r"[:\-–—]", line, maxsplit=1)[1].strip() if re.search(r"[:\-–—]", line) else ""
            if after and len(after) > 10:
                resp_lines.append(after)
            continue

        if current_bucket == "preferred":
            preferred_lines.append(line)
        elif current_bucket == "resp":
            resp_lines.append(line)
        else:
            required_lines.append(line)

    # Experience ranges (supports "4 to 7 years", "8-14 yrs", "5+ years", multi-role)
    exp_ranges: list[dict[str, Any]] = []
    experience_text = "\n".join(experience_lines + required_lines + resp_lines)
    for m in _JD_EXP_RANGE_RE.finditer(experience_text):
        lo, hi = float(m.group("lo")), float(m.group("hi"))
        if 0 < lo <= hi <= 50:
            exp_ranges.append({
                "min": lo,
                "max": hi,
                "label": (m.group("label") or "").strip() or None,
            })
    if not exp_ranges:
        for m in _JD_EXP_MIN_RE.finditer(experience_text):
            val_s = m.group("val") or m.group("plus") or m.group("lbl")
            if val_s:
                val = float(val_s)
                if 0 < val <= 50:
                    exp_ranges.append({"min": val, "max": None, "label": None})
    min_years = min((r["min"] for r in exp_ranges), default=None)

    if relevant_min is not None:
        min_years = relevant_min
    elif overall_min is not None:
        # A total-only threshold must not require all employment to be domain-specific.
        min_years = None

    # Education requirements (ignore certification lines)
    edu_reqs: list[str] = []
    seen_edu: set[str] = set()
    for src_line in edu_lines + lines:
        if _NON_ACADEMIC_CERT_RE.search(src_line):
            continue
        for pat, _, _ in _DEGREE_PATTERNS:
            if re.search(pat, src_line, re.I):
                item = src_line.strip(" .•*-")
                if item.lower() not in seen_edu and len(item) <= 160:
                    seen_edu.add(item.lower())
                    edu_reqs.append(item)
                break

    # A structured list takes precedence over generic words in responsibilities.
    required_text = "\n".join(required_lines if explicit_requirements else required_lines + resp_lines).strip()
    if not required_text and not preferred_lines:
        required_text = "\n".join(resp_lines) or cleaned
    preferred_text = "\n".join(preferred_lines).strip()
    primary_text = "\n".join(primary_skill_lines).strip()

    return {
        "raw_text": cleaned,
        "titles": list(dict.fromkeys(titles)),
        "primary_text": primary_text,
        "required_text": required_text,
        "explicit_requirements": explicit_requirements,
        "preferred_text": preferred_text,
        "responsibilities_text": "\n".join(resp_lines).strip(),
        "education_requirements": edu_reqs,
        "min_years_experience": min_years,
        "min_total_years": overall_min,
        "experience_ranges": exp_ranges,
    }


# ---------------------------------------------------------------------------
# Skill extraction (exact + aliases + open-vocabulary + safe fuzzy)
# ---------------------------------------------------------------------------
def _extract_taxonomy_skills(
    text: str,
    taxonomy: dict[str, list[str]],
    canonical_index: dict[str, str],
    *,
    allow_fuzzy: bool = True,
) -> dict[str, Any]:
    if not text:
        return {"skills": [], "by_category": {}}
    found_canon: set[str] = set()

    for skill_list in taxonomy.values():
        for skill in skill_list:
            if _contains_term(text, skill, use_aliases=True):
                found_canon.add(_canonicalize(skill, canonical_index))

    # Safe fuzzy matching ONLY for longer single-word terms (>= 6 chars, strict >= 90%)
    if allow_fuzzy:
        tokens = set(re.findall(r"[a-zA-Z0-9+#.]{6,}", text.lower()))
        single_word_canon = {
            _norm(s): s
            for items in taxonomy.values()
            for s in items
            if " " not in s and len(s) >= 6 and s not in found_canon
        }
        try:
            from rapidfuzz import fuzz  # type: ignore

            ratio_fn = lambda a, b: fuzz.ratio(a, b)
        except ImportError:
            from difflib import SequenceMatcher

            ratio_fn = lambda a, b: SequenceMatcher(None, a, b).ratio() * 100.0

        for alias_low, canonical in single_word_canon.items():
            for tok in tokens:
                if abs(len(tok) - len(alias_low)) > 2:
                    continue
                if ratio_fn(tok, alias_low) >= 90.0:
                    found_canon.add(canonical)
                    break

    by_category: dict[str, list[str]] = {}
    for cat, items in taxonomy.items():
        matched = sorted({s for s in items if s in found_canon})
        if matched:
            by_category[cat] = matched
    return {"skills": sorted(found_canon), "by_category": by_category}


def _extract_open_vocab_skills(primary_text: str, canonical_index: dict[str, str]) -> list[str]:
    """Preserve explicit unknown/proprietary technologies written in JD 'Skill:' lines."""
    if not primary_text.strip():
        return []
    found: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"[,;|•\n]+|/(?!4\s*hana\b|cd\b)|\band\b|\bor\b", primary_text, flags=re.I):
        item = part.strip(" .:;()[]\"'")
        low = _norm(item)
        if not item or len(item) < 2 or len(item) > 45 or low in _NON_SKILL_WORDS:
            continue
        if re.match(r"^\d", item):
            continue
        canon = _canonicalize(item, canonical_index)
        if _norm(canon) not in seen:
            seen.add(_norm(canon))
            found.append(canon)
    return found


# ---------------------------------------------------------------------------
# Context-aware requirement verification
# ---------------------------------------------------------------------------
def _skill_requires_building(jd_text: str, skill: str) -> bool:
    for clause in _CLAUSE_SPLIT_RE.split(jd_text):
        if _contains_term(clause, skill) and _BUILD_CONTEXT_RE.search(clause):
            return True
    return False


def _evaluate_skill_evidence(
    skill: str,
    resume: dict[str, Any],
    jd_text: str,
) -> dict[str, Any]:
    """Return status (MATCH/PARTIAL_MATCH/NO_MATCH), credit (0..1), strength, and reason."""
    sections: dict[str, str] = resume["sections"]
    needs_build = _skill_requires_building(jd_text, skill)

    demo_text = "\n".join(sections.get(s, "") for s in ("experience", "projects"))
    list_text = "\n".join(sections.get(s, "") for s in ("summary", "skills", "header", "certifications"))

    demo_pos = False
    demo_test_only = False
    negated = False

    # Check experience + projects clause-by-clause
    for clause in _CLAUSE_SPLIT_RE.split(demo_text):
        if not _contains_term(clause, skill):
            continue
        if _NEGATION_RE.search(clause):
            negated = True
            continue
        if needs_build and _TEST_ONLY_PHRASE_RE.search(clause) and not _BUILD_CONTEXT_RE.search(clause):
            demo_test_only = True
        else:
            demo_pos = True

    list_pos = False
    list_test_only = False
    for clause in _CLAUSE_SPLIT_RE.split(list_text):
        if not _contains_term(clause, skill):
            continue
        if _NEGATION_RE.search(clause):
            negated = True
            continue
        # Detect "Microservices Testing" style qualifier right around the skill
        escaped_list = "|".join(re.escape(a) for a in _expand_aliases(skill))
        test_adjacent = bool(
            re.search(rf"(?:testing|qa|test)\s+(?:of\s+|for\s+)?(?:{escaped_list})\b|\b(?:{escaped_list})\s+(?:testing|qa|tests?)\b", clause, re.I)
        )
        if needs_build and test_adjacent and not _BUILD_CONTEXT_RE.search(clause):
            list_test_only = True
        else:
            list_pos = True

    if negated and not demo_pos:
        return {"skill": skill, "status": "NO_MATCH", "credit": 0.0, "strength": "negative", "reason": f"Resume explicitly indicates lack of experience with {skill}."}
    if demo_pos:
        return {"skill": skill, "status": "MATCH", "credit": 1.0, "strength": "demonstrated", "reason": f"Demonstrated {skill} in experience/projects."}
    if demo_test_only or list_test_only:
        return {"skill": skill, "status": "PARTIAL_MATCH", "credit": 0.25, "strength": "testing_only", "reason": f"Only QA/testing mention of {skill}; JD asks to build/develop."}
    if list_pos:
        return {"skill": skill, "status": "PARTIAL_MATCH", "credit": 0.50, "strength": "mentioned_only", "reason": f"{skill} listed in summary/skills only without hands-on experience/project evidence."}
    return {"skill": skill, "status": "NO_MATCH", "credit": 0.0, "strength": "absent", "reason": f"No evidence of {skill} found in resume."}


# ---------------------------------------------------------------------------
# Similarity (TF-IDF + optional Sentence Transformers)
# ---------------------------------------------------------------------------
def _clean_tfidf_tokens(text: str) -> list[str]:
    raw = re.findall(r"(?<![a-z0-9])(?:\.?[a-z0-9]+(?:[.#/][a-z0-9]+)*(?:[+#]+)?)", text.lower())
    out: list[str] = []
    for tok in raw:
        t = tok.strip(".,;:")
        if t and t not in _STOPWORDS and (len(t) >= 2 or t in ("c", "r")):
            out.append(t)
    return out


def _tfidf_similarity(text_a: str, text_b: str) -> float:
    if not text_a.strip() or not text_b.strip():
        return 0.0
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer  # type: ignore
        from sklearn.metrics.pairwise import cosine_similarity as sk_cos  # type: ignore

        vec = TfidfVectorizer(stop_words="english", max_features=5000, token_pattern=r"(?u)\b[a-zA-Z0-9+#.]+\b")
        mat = vec.fit_transform([text_a, text_b])
        return float(max(0.0, min(1.0, sk_cos(mat[0:1], mat[1:2])[0][0])))
    except Exception:
        toks_a = _clean_tfidf_tokens(text_a)
        toks_b = _clean_tfidf_tokens(text_b)
        if not toks_a or not toks_b:
            return 0.0
        ca, cb = Counter(toks_a), Counter(toks_b)
        vocab = set(ca) | set(cb)
        # Sublinear TF + smooth IDF (prevents long boilerplate from drowning matches)
        idf = {w: math.log(3.0 / (1.0 + (1 if w in ca else 0) + (1 if w in cb else 0))) + 1.0 for w in vocab}
        wa = {w: (1.0 + math.log(c)) * idf[w] for w, c in ca.items()}
        wb = {w: (1.0 + math.log(c)) * idf[w] for w, c in cb.items()}
        dot = sum(wa[w] * wb[w] for w in set(wa) & set(wb))
        na = math.sqrt(sum(v * v for v in wa.values()))
        nb = math.sqrt(sum(v * v for v in wb.values()))
        return float(max(0.0, min(1.0, dot / (na * nb)))) if (na and nb) else 0.0


def _semantic_similarity(text_a: str, text_b: str) -> tuple[float, bool]:
    try:
        model = local_model()
        if model is not None:
            return max(0.0, min(1.0, model.similarity(text_a, text_b))), True
        import numpy as np

        model = _get_st_model()
        embs = model.encode([text_a, text_b], convert_to_numpy=True, normalize_embeddings=True)
        sim = float(np.dot(embs[0], embs[1]))
        # Continuous clamp (fixes negative-cosine discontinuity in upstream embeddings.py!)
        return max(0.0, min(1.0, sim)), True
    except Exception:
        return _tfidf_similarity(text_a, text_b), False


_ST_MODEL = None


def _get_st_model():
    global _ST_MODEL
    if _ST_MODEL is None:
        from sentence_transformers import SentenceTransformer  # type: ignore

        _ST_MODEL = SentenceTransformer("all-MiniLM-L6-v2", local_files_only=True)
    return _ST_MODEL


# ---------------------------------------------------------------------------
# Role-family alignment & education matcher
# ---------------------------------------------------------------------------
def _detect_role_families(text: str) -> set[str]:
    low = _norm(text)
    families: set[str] = set()
    for fam, keywords in ROLE_FAMILIES.items():
        if any(_term_regex(kw).search(low) for kw in keywords):
            families.add(fam)
    return families


def _check_title_alignment(resume_title_corpus: str, jd_titles: list[str]) -> tuple[bool | None, str]:
    if not jd_titles:
        return None, "No target job title detected in JD."
    jd_fams = _detect_role_families(" | ".join(jd_titles))
    cand_fams = _detect_role_families(resume_title_corpus)

    # Exact title match on candidate titles (not random body text)
    if any(_term_regex(t).search(resume_title_corpus) for t in jd_titles):
        return True, f"Candidate title directly matches target role ({', '.join(jd_titles)})."
    if jd_fams and cand_fams:
        if jd_fams & cand_fams:
            return True, f"Candidate role family aligns ({', '.join(sorted(jd_fams & cand_fams))})."
        return False, f"Role mismatch: JD targets {', '.join(sorted(jd_fams))}; resume titles indicate {', '.join(sorted(cand_fams))}."
    return False, f"Candidate titles do not align with target role ({', '.join(jd_titles)})."


def _parse_degree_info(text: str) -> tuple[int, str | None, str | None]:
    if _NON_ACADEMIC_CERT_RE.search(text):
        return 0, None, None
    level = 0
    dtype = None
    for pat, rank, label in _DEGREE_PATTERNS:
        if re.search(pat, text, re.I):
            level = rank
            dtype = label
            break
    field_norm = None
    low = _norm(text)
    for grp in _EDU_FIELD_GROUPS:
        if any(_term_regex(syn).search(low) for syn in grp):
            field_norm = grp[0]
            break
    return level, dtype, field_norm


def _education_score(resume_sections: dict[str, str], edu_reqs: list[str]) -> tuple[float | None, str]:
    if not edu_reqs:
        return None, "No academic education requirement specified in JD."
    edu_text = resume_sections.get("education", "")
    if not edu_text.strip():
        return 0.0, "No Education section found in resume."

    # Check each non-certification line in Education section
    cand_entries = [
        _parse_degree_info(line)
        for line in edu_text.split("\n")
        if line.strip() and not _NON_ACADEMIC_CERT_RE.search(line)
    ]
    cand_entries = [e for e in cand_entries if e[0] > 0]
    if not cand_entries:
        return 0.0, "No verifiable academic degree found in Education section."

    best_score = 0.0
    best_note = ""
    for req in edu_reqs:
        req_lvl, req_type, req_field = _parse_degree_info(req)
        equiv_ok = bool(_EDU_EQUIV_RE.search(req))
        if req_lvl == 0:
            continue
        for c_lvl, c_type, c_field in cand_entries:
            lvl_ok = c_lvl >= req_lvl
            field_ok = True
            if req_field:
                if c_field == req_field:
                    field_ok = True
                elif equiv_ok and c_field in ("computer science", "information technology", "software engineering", "data science") and req_field in ("computer science", "information technology", "software engineering", "data science"):
                    field_ok = True
                else:
                    field_ok = False
            if lvl_ok and field_ok:
                sc, note = 100.0, f"{c_type} ({c_field or 'unspecified field'}) satisfies '{req}'."
            elif lvl_ok and not field_ok:
                sc, note = 50.0, f"Degree level met ({c_type}), but field ({c_field or 'unspecified'}) differs from required ({req_field})."
            else:
                sc, note = round((c_lvl / req_lvl) * 40.0, 2), f"Degree level ({c_type}) is below required ({req_type})."
            if sc >= best_score:
                best_score, best_note = sc, note
    return best_score, best_note or "Could not verify degree against JD requirement."


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------
def run_final_ats(
    *,
    resume_text: str,
    jd_text: str,
    job_title_keywords: list[str] | None = None,
    use_llm: bool = False,
    reference_date: datetime | None = None,
) -> dict[str, Any]:
    taxonomy = _load_taxonomy()
    canonical_index = _build_canonical_index(taxonomy)
    resume = _parse_resume_text(resume_text, ref_date=reference_date)
    job = _parse_job_text(jd_text)

    if job_title_keywords:
        jd_titles = list(dict.fromkeys([k.strip() for k in job_title_keywords if k.strip()] + job["titles"]))
    else:
        jd_titles = job["titles"]

    # Extract skills on both sides (taxonomy + open-vocabulary primary JD skills)
    res_skills_obj = _extract_taxonomy_skills(resume["raw_text"], taxonomy, canonical_index, allow_fuzzy=True)
    primary_open = _extract_open_vocab_skills(job["primary_text"], canonical_index)
    req_tax = _extract_taxonomy_skills(job["required_text"], taxonomy, canonical_index, allow_fuzzy=False)["skills"]
    pref_tax = _extract_taxonomy_skills(job["preferred_text"], taxonomy, canonical_index, allow_fuzzy=False)["skills"]

    unknown_terms = []
    if job["explicit_requirements"]:
        for line in re.split(r"[,;\n]", job["required_text"]):
            if not line.strip() or _JD_EXP_MIN_RE.search(line) or _JD_EXP_RANGE_RE.search(line):
                continue
            item = line.lstrip("-•* ").strip()
            if (re.fullmatch(r"[\w.+#/ -]{2,45}", item) and len(item.split()) <= 3
                    and not any(_contains_term(item, term) for term in req_tax)
                    and not _BUILD_CONTEXT_RE.search(item)):
                unknown_terms.append(item)
        req_tax.extend(unknown_terms)
    required_skills = _dedupe_by_alias_group(primary_open + req_tax)
    req_alias_keys = {sorted(_expand_aliases(s))[0] for s in required_skills}
    preferred_skills = [
        s
        for s in _dedupe_by_alias_group(pref_tax)
        if sorted(_expand_aliases(s))[0] not in req_alias_keys
    ]
    primary_skill_set = {sorted(_expand_aliases(s))[0] for s in primary_open}
    all_job_skills = list(dict.fromkeys(required_skills + preferred_skills))

    # Context-aware per-skill evidence evaluation
    skill_evals = [_evaluate_skill_evidence(s, resume, job["raw_text"]) for s in all_job_skills]
    eval_by_skill = {e["skill"]: e for e in skill_evals}

    matching_skills = [e["skill"] for e in skill_evals if e["status"] == "MATCH"]
    partial_skills = [e["skill"] for e in skill_evals if e["status"] == "PARTIAL_MATCH"]
    missing_required = [s for s in required_skills if eval_by_skill[s]["status"] == "NO_MATCH"]
    missing_preferred = [s for s in preferred_skills if eval_by_skill[s]["status"] == "NO_MATCH"]
    missing_primary = [s for s in primary_open if eval_by_skill[s]["status"] == "NO_MATCH"]

    high_priority = sorted(
        set(missing_primary)
        | {s for s in missing_required if sum(1 for c in _CLAUSE_SPLIT_RE.split(job["raw_text"]) if _contains_term(c, s)) >= 2}
    )
    medium_priority = sorted(s for s in missing_required if s not in high_priority)
    low_priority = sorted(missing_preferred)

    # Weighted skill score: required skills weight 1.0, preferred skills weight 0.5;
    # primary "Skill:" skills count 1.5x so the core role technology matters most!
    earned = 0.0
    possible = 0.0
    for s in required_skills:
        w = 1.5 if sorted(_expand_aliases(s))[0] in primary_skill_set else 1.0
        possible += w
        earned += w * eval_by_skill[s]["credit"]
    for s in preferred_skills:
        possible += 0.5
        earned += 0.5 * eval_by_skill[s]["credit"]
    skill_score = round((earned / possible) * 100.0, 2) if possible > 0 else 0.0
    overlap_ratio = round(earned / possible, 4) if possible > 0 else 0.0

    # Merge dated roles and project intervals with relevant evidence only.
    jd_fams = _detect_role_families(" | ".join(jd_titles))
    core_terms = primary_open if primary_open else required_skills
    relevant_intervals: list[tuple[int, int]] = []
    for role in resume["roles"] + resume["project_roles"]:
        if role["interval"] is None:
            continue
        r_text = role["text"]
        r_fams = _detect_role_families(role["title_hint"])
        skill_hits = sum(
            _contains_term(r_text, t)
            and not any(_contains_term(cl, t) and (_NEGATION_RE.search(cl) or (_skill_requires_building(job["raw_text"], t) and _TEST_ONLY_PHRASE_RE.search(cl) and not _BUILD_CONTEXT_RE.search(cl))) for cl in _CLAUSE_SPLIT_RE.split(r_text))
            for t in core_terms
        )
        # A single incidental keyword must not qualify an entire unrelated role.
        skill_hit = skill_hits >= (2 if len(core_terms) >= 4 else 1)
        # An explicit primary skill takes precedence over broad role-family matches.
        if primary_open:
            is_rel = skill_hit
        else:
            is_rel = skill_hit or bool(jd_fams and r_fams and (jd_fams & r_fams))
        if is_rel:
            if role in resume["project_roles"]:
                # Only credit project months within documented employment.
                for employment in resume["roles"]:
                    if employment["interval"]:
                        start, end = role["interval"]
                        left, right = employment["interval"]
                        if max(start, left) < min(end, right):
                            relevant_intervals.append((max(start, left), min(end, right)))
            else:
                relevant_intervals.append(role["interval"])

    merged_rel, _ = _merge_intervals(relevant_intervals)
    relevant_years = round(sum(e - s for s, e in merged_rel) / 12.0, 2) if merged_rel else 0.0
    exp_req_min = job["min_years_experience"]
    total_min = job["min_total_years"]
    total_years = resume["dated_years"]
    uncertain_dates = (exp_req_min is not None or total_min is not None) and total_years is None
    total_short = total_min is not None and total_years is not None and total_years < total_min
    total_severe = total_short and total_years < total_min * 0.5
    if uncertain_dates:
        exp_score = None
        exp_note = "Relevant duration is unknown. Verify employment dates before applying the minimum."
    elif exp_req_min is None:
        exp_score = None
        exp_note = "No minimum experience specified in JD."
    elif relevant_years >= exp_req_min:
        exp_score = 100.0
        exp_note = f"Verified relevant experience ({relevant_years:g} yrs) meets minimum ({exp_req_min:g} yrs)."
    elif relevant_years > 0:
        exp_score = round(max(0.0, min(100.0, (relevant_years / exp_req_min) * 100.0)), 2)
        exp_note = f"Verified relevant experience ({relevant_years:g} yrs) is below minimum ({exp_req_min:g} yrs)."
    else:
        exp_score = 0.0
        exp_note = f"0 yrs verified relevant experience (total dated: {resume['years_experience'] or 0:g} yrs) vs required {exp_req_min:g} yrs."

    if total_min is not None and total_years is not None:
        total_score = round(min(100.0, 100 * total_years / total_min), 2)
        exp_score = min(exp_score, total_score) if exp_score is not None else total_score
        total_note = f"Total dated employment {total_years:g} yrs vs minimum {total_min:g} yrs."
        exp_note = f"{exp_note} {total_note}" if exp_req_min is not None else total_note

    # Education score (NO free 70% points when omitted!)
    edu_score, edu_note = _education_score(resume["sections"], job["education_requirements"])

    # Semantic similarity (TF-IDF fallback cleanly flagged)
    tfidf_sim = round(_tfidf_similarity(resume["raw_text"], job["raw_text"]), 4)
    sem_sim_raw, sem_available = _semantic_similarity(resume["raw_text"], job["raw_text"])
    sem_sim = round(sem_sim_raw, 4)
    semantic_score = round(sem_sim * 100.0, 2)

    # Redistribute weights proportionally across ACTIVE categories only
    active: dict[str, tuple[float, float]] = {
        "skill_match": (BASE_WEIGHTS["skill_match"], skill_score),
        "semantic_similarity": (BASE_WEIGHTS["semantic_similarity"], semantic_score),
    }
    if exp_score is not None:
        active["experience_match"] = (BASE_WEIGHTS["experience_match"], exp_score)
    if edu_score is not None:
        active["education_match"] = (BASE_WEIGHTS["education_match"], edu_score)

    # Project evidence measures demonstrated requirements, separately from keyword credit.
    core = required_skills or preferred_skills
    demonstrated = [s for s in core if eval_by_skill[s]["strength"] == "demonstrated"]
    project_score = round(100 * len(demonstrated) / len(core), 2) if core else None
    if project_score is not None:
        active["project_evidence"] = (BASE_WEIGHTS["project_evidence"], project_score)
    domain_score = None
    if jd_fams:
        domain_text = "\n".join([resume["title_corpus"], resume["sections"].get("experience", ""),
                                 resume["sections"].get("projects", "")])
        domain_score = 100.0 if jd_fams & _detect_role_families(domain_text) else 0.0
        active["domain_relevance"] = (BASE_WEIGHTS["domain_relevance"], domain_score)
    total_w = sum(w for w, _ in active.values())
    norm_weights = {k: round(w / total_w, 4) for k, (w, _) in active.items()}
    raw_overall = round(sum((w / total_w) * val for w, val in active.values()), 2)

    # Mandatory / primary skill & experience caps + Eligibility
    caps_applied: list[str] = []
    final_overall = raw_overall
    if missing_primary:
        final_overall = min(final_overall, 35.0)
        caps_applied.append(f"Missing primary required skill(s): {', '.join(missing_primary)} (capped at 35%)")
    elif missing_required:
        # Cap proportional to missing ratio of required skills
        if len(missing_required) >= max(1, len(required_skills) // 2 + 1):
            final_overall = min(final_overall, 49.0)
            caps_applied.append(f"Missing majority of required skills ({len(missing_required)}/{len(required_skills)}) (capped at 49%)")
        else:
            final_overall = min(final_overall, 69.0)
            caps_applied.append(f"Missing required skill(s): {', '.join(missing_required)} (capped at 69%)")
    if not uncertain_dates and exp_req_min is not None and relevant_years < exp_req_min * 0.5:
        final_overall = min(final_overall, 45.0)
        caps_applied.append(f"Relevant experience ({relevant_years:g} yrs) < 50% of required ({exp_req_min:g} yrs) (capped at 45%)")

    if total_severe:
        final_overall = min(final_overall, 45.0)
        caps_applied.append(f"Total experience below half the required {total_min:g} years (capped at 45%)")

    # ATS compatibility score (boundary-safe, context-aware, NO substring bugs!)
    if all_job_skills:
        missing_kw = [e["skill"] for e in skill_evals if e["status"] == "NO_MATCH"]
        coverage_pct = round((earned / possible) * 100.0, 2) if possible > 0 else 0.0
    else:
        missing_kw = []
        coverage_pct = 0.0

    sections_found = [s for s in EXPECTED_SECTIONS if s in resume["sections"]]
    sections_missing = [s for s in EXPECTED_SECTIONS if s not in resume["sections"]]
    title_aligned, title_note = _check_title_alignment(resume["title_corpus"], jd_titles)
    irrelevant_flags = [
        label
        for label, pat in _IRRELEVANT_LINE_RES
        if any(pat.search(line) for line in resume["raw_text"].split("\n"))
    ]

    section_score = (len(sections_found) / len(EXPECTED_SECTIONS)) * 100.0
    if title_aligned is True:
        title_score = 100.0
    elif title_aligned is False:
        title_score = 20.0
    else:
        title_score = 50.0  # neutral only when JD literally has no title
    penalty = min(20.0, len(irrelevant_flags) * 10.0)
    ats_raw = round(max(0.0, min(100.0, 0.55 * coverage_pct + 0.25 * section_score + 0.20 * title_score - penalty)), 2)
    ats_score = min(ats_raw, 45.0) if missing_primary else ats_raw

    # Eligibility & Confidence
    if not required_skills or (unknown_terms and not missing_primary and not set(missing_required).difference(unknown_terms)):
        eligibility = "REQUIRES_REVIEW"
    elif missing_primary or total_severe or (not uncertain_dates and exp_req_min is not None and relevant_years < exp_req_min * 0.5):
        eligibility = "INELIGIBLE"
    elif missing_required or title_aligned is False or (edu_score is not None and edu_score < 100.0):
        eligibility = "REQUIRES_REVIEW" if not missing_required else "INELIGIBLE"
    elif uncertain_dates or total_short or (exp_req_min is not None and relevant_years < exp_req_min):
        eligibility = "REQUIRES_REVIEW"
    elif any(s in required_skills for s in partial_skills):
        eligibility = "CONDITIONALLY_ELIGIBLE"
    else:
        eligibility = "ELIGIBLE"

    evidence_coverage = round(
        (sum(1 for e in skill_evals if e["status"] != "NO_MATCH") / len(skill_evals)) if skill_evals else 0.0,
        2,
    )
    confidence = "HIGH" if (resume["exp_verified_by_dates"] and sem_available) else (
        "MEDIUM" if (resume["exp_verified_by_dates"] or len(all_job_skills) >= 3) else "LOW"
    )

    notes: list[str] = []
    if not required_skills or unknown_terms or uncertain_dates:
        confidence = "LOW"
    if not required_skills:
        notes.append("No recognized mandatory requirements. Verify the JD before screening.")
    if unknown_terms:
        notes.append("Unrecognized requirements checked literally: " + ", ".join(unknown_terms))
    if sections_missing:
        notes.append(f"Missing standard sections: {', '.join(sections_missing)}")
    if title_aligned is False:
        notes.append(title_note)
    if irrelevant_flags:
        notes.append(f"Irrelevant section noise detected: {', '.join(irrelevant_flags)}")
    if coverage_pct < 60:
        notes.append("Low verified keyword/evidence alignment with job description.")
    if not resume["exp_verified_by_dates"]:
        notes.append("Experience could not be verified from dated employment intervals.")
    if exp_req_min is not None and not uncertain_dates and relevant_years < exp_req_min:
        notes.append(exp_note)
    if not sem_available:
        notes.append("Semantic model unavailable — similarity used TF-IDF lexical fallback.")
    notes.extend(caps_applied)

    improvements: list[str] = []
    if missing_primary:
        improvements.append(f"Primary required skill(s) missing: {', '.join(missing_primary)}.")
    if missing_required:
        other_req = [s for s in missing_required if s not in missing_primary]
        if other_req:
            improvements.append(f"Missing required skills/concepts: {', '.join(other_req[:5])}.")
    if partial_skills:
        improvements.append(f"Limited/non-demonstrated evidence for: {', '.join(partial_skills[:5])}.")
    if title_aligned is False:
        improvements.append(title_note)
    if not improvements and (eligibility != "ELIGIBLE" or coverage_pct < 60 or not jd_titles):
        improvements.append("Review the extracted requirements and experience evidence before deciding.")
    if not improvements:
        improvements.append("Strong verified alignment across skills, experience, and target role.")

    feedback = {
        "explanation": (
            f"Final score {final_overall}/100 (raw {raw_overall}/100) — Eligibility: {eligibility}. "
            f"{exp_note}"
        ),
        "resume_improvements": improvements,
        "skills_to_learn": high_priority[:3] or missing_required[:3],
        "bullet_point_suggestions": [
            "Demonstrate required technologies inside dated Work Experience / Project bullets rather than listing keywords only in Skills/Summary."
        ],
        "source": "deterministic_verified",
    }

    return {
        "resume": {
            "name": resume["name"],
            "email": resume["email"],
            "phone": resume["phone"],
            "years_experience": resume["years_experience"],
            "relevant_experience_years": relevant_years,
            "experience_unknown": uncertain_dates,
            "exp_verified_by_dates": resume["exp_verified_by_dates"],
            "overlap_months_deduped": resume["overlap_months_deduped"],
            "sections_found": list(resume["sections"].keys()),
            "skills": res_skills_obj["skills"],
            "skills_by_category": res_skills_obj["by_category"],
        },
        "job": {
            "titles": jd_titles,
            "min_years_experience": exp_req_min,
            "min_total_years": total_min,
            "experience_ranges": job["experience_ranges"],
            "education_requirements": job["education_requirements"],
            "skills": all_job_skills,
            "primary_skills": primary_open,
            "required_skills": required_skills,
            "unrecognized_requirements": unknown_terms,
            "preferred_skills": preferred_skills,
        },
        "match": {
            "tfidf_similarity": tfidf_sim,
            "semantic_similarity": sem_sim,
            "semantic_available": sem_available,
            "skill_overlap_ratio": overlap_ratio,
        },
        "score": {
            "overall_score": final_overall,
            "project_evidence_score": project_score,
            "domain_relevance_score": domain_score,
            "raw_score": raw_overall,
            "skill_match_score": skill_score,
            "semantic_score": semantic_score,
            "experience_score": exp_score if exp_score is not None else 0.0,
            "education_score": edu_score if edu_score is not None else 0.0,
            "active_categories": list(active.keys()),
            "weights": norm_weights,
            "caps_applied": caps_applied,
            "eligibility_status": eligibility,
            "confidence_level": confidence,
            "evidence_coverage": evidence_coverage,
        },
        "skill_gap": {
            "matching_skills": matching_skills,
            "partial_skills": partial_skills,
            "missing_required": missing_required,
            "missing_preferred": missing_preferred,
            "high_priority": high_priority,
            "medium_priority": medium_priority,
            "low_priority": low_priority,
            "evidence": skill_evals,
        },
        "ats": {
            "ats_score": ats_score,
            "raw_ats_score": ats_raw,
            "keyword_coverage_pct": coverage_pct,
            "missing_keywords": missing_kw,
            "sections_found": sections_found,
            "sections_missing": sections_missing,
            "title_aligned": bool(title_aligned) if title_aligned is not None else True,
            "title_note": title_note,
            "irrelevant_content_flags": irrelevant_flags,
            "notes": notes,
        },
        "feedback": feedback,
    }
