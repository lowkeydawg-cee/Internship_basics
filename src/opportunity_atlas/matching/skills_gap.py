"""Skills employers keep asking for that your confirmed CV does not show.

Counts open listings in your feed that name a skill (each with a quote), and pairs
each gap with a free place to learn it. The course links are a fixed list chosen by
BackToIt, never taken from listings. Nothing is added to your profile: once you have
learned a skill, add it to your CV and confirm it again.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import quote

from opportunity_atlas.domain.models import Opportunity
from opportunity_atlas.domain.profile import CandidateProfile


def _edx(term: str) -> str:
    return "https://www.edx.org/search?q=" + quote(term)


MS_TRAINING = "https://support.microsoft.com/en-us/training"
# label, aliases (regex fragments), course name, course URL
VOCAB: tuple[tuple[str, tuple[str, ...], str, str], ...] = (
    ("Excel", (r"excel", r"spreadsheets?"), "Microsoft 365 training (free)", MS_TRAINING),
    (
        "Microsoft Office",
        (r"ms office", r"microsoft office", r"office suite"),
        "Microsoft 365 training (free)",
        MS_TRAINING,
    ),
    (
        "Power BI",
        (r"power ?bi",),
        "Microsoft Learn: Power BI (free)",
        "https://learn.microsoft.com/en-us/training/powerplatform/power-bi",
    ),
    ("Python", (r"python",), "The official Python tutorial", "https://docs.python.org/3/tutorial/"),
    (
        "SQL",
        (r"sql", r"databases?"),
        "Khan Academy: SQL",
        "https://www.khanacademy.org/computing/computer-programming/sql",
    ),
    (
        "R",
        (r"r programming", r"\bR\b(?= ?(?:,|and|or|/|studio))", r"rstudio"),
        "R for Data Science (free book)",
        "https://r4ds.hadley.nz/",
    ),
    (
        "Data analysis",
        (r"data analy[sz](?:is|ing|e)", r"data analytics"),
        "Khan Academy: Statistics",
        "https://www.khanacademy.org/math/statistics-probability",
    ),
    (
        "Statistics",
        (r"statistic(?:s|al)", r"stata", r"spss"),
        "Khan Academy: Statistics",
        "https://www.khanacademy.org/math/statistics-probability",
    ),
    (
        "JavaScript",
        (r"javascript", r"typescript", r"react\.?js"),
        "MDN Learn web development",
        "https://developer.mozilla.org/en-US/docs/Learn",
    ),
    (
        "Git",
        (r"\bgit\b", r"github", r"version control"),
        "Pro Git (free book)",
        "https://git-scm.com/book/en/v2",
    ),
    ("Linux", (r"linux", r"unix"), "Linux Journey", "https://linuxjourney.com/"),
    (
        "Networking",
        (r"network(?:ing)? (?:administration|support|engineering)", r"\bccna\b", r"tcp/ip"),
        "Cisco Networking Academy (free courses)",
        "https://www.netacad.com/",
    ),
    (
        "Machine learning",
        (r"machine learning", r"\bml\b", r"artificial intelligence"),
        "Google Machine Learning Crash Course",
        "https://developers.google.com/machine-learning/crash-course",
    ),
    (
        "GIS",
        (r"\bgis\b", r"qgis", r"arcgis", r"geospatial"),
        "QGIS training manual",
        "https://docs.qgis.org/latest/en/docs/training_manual/",
    ),
    ("CAD", (r"\bcad\b", r"autocad", r"solidworks"), "edX: CAD courses", _edx("CAD")),
    ("MATLAB", (r"matlab",), "edX: MATLAB courses", _edx("MATLAB")),
    (
        "Embedded systems",
        (r"embedded (?:systems|software|c)", r"firmware", r"microcontrollers?"),
        "edX: embedded systems",
        _edx("embedded systems"),
    ),
    (
        "Digital marketing",
        (r"digital marketing", r"social media", r"seo\b", r"google analytics"),
        "Google Skillshop (free)",
        "https://skillshop.withgoogle.com/",
    ),
    (
        "Graphic design",
        (r"graphic design", r"adobe", r"photoshop", r"canva", r"figma"),
        "edX: graphic design",
        _edx("graphic design"),
    ),
    (
        "Project management",
        (r"project management", r"project coordination"),
        "edX: project management",
        _edx("project management"),
    ),
    (
        "Monitoring and evaluation",
        (r"monitoring and evaluation", r"\bm&e\b", r"\bmel\b"),
        "edX: monitoring and evaluation",
        _edx("monitoring and evaluation"),
    ),
    (
        "Report writing",
        (r"report writing", r"technical writing", r"writing skills"),
        "edX: report writing",
        _edx("report writing"),
    ),
    (
        "Research",
        (r"research (?:skills|methods|experience)", r"literature review"),
        "edX: research methods",
        _edx("research methods"),
    ),
    (
        "Accounting",
        (r"accounting", r"bookkeeping", r"quickbooks"),
        "Khan Academy: finance and accounting",
        "https://www.khanacademy.org/economics-finance-domain",
    ),
    (
        "Supply chain",
        (r"supply chain", r"procurement", r"logistics"),
        "edX: supply chain",
        _edx("supply chain"),
    ),
    (
        "Public health",
        (r"public health", r"epidemiolog"),
        "edX: public health",
        _edx("public health"),
    ),
    (
        "English",
        (r"english (?:proficiency|fluency)", r"fluent in english", r"ielts", r"toefl"),
        "British Council LearnEnglish",
        "https://learnenglish.britishcouncil.org/",
    ),
    ("French", (r"french", r"français"), "edX: French", _edx("French language")),
)
_PATTERNS = {
    label: re.compile(r"(?i)(?<![\w])(?:" + "|".join(aliases) + r")(?![\w])")
    for label, aliases, _, _ in VOCAB
}
_COURSES = {label: (name, url) for label, _, name, url in VOCAB}


@dataclass
class Gap:
    skill: str
    count: int
    course: str
    url: str
    examples: list[tuple[str, str, str]] = field(default_factory=list)  # (id, title, quote)


@dataclass(frozen=True)
class SkillsReport:
    gaps: list[Gap]
    strengths: list[tuple[str, int]]  # skills you have that listings ask for
    listings: int


def _has(profile: CandidateProfile, label: str) -> bool:
    pat = _PATTERNS[label]
    texts = [s.name for s in profile.skills] + list(profile.fields_of_study)
    return any(pat.search(t) or t.strip().lower() == label.lower() for t in texts)


def skills_report(
    opps: list[Opportunity], profile: CandidateProfile, limit: int = 6
) -> SkillsReport:
    """``opps`` are the open listings in your feed."""
    asked: dict[str, Gap] = {}
    for o in opps:
        c = o.candidate
        text = f"{c.title.value or ''}. {c.description.value or ''}"
        if c.requirements is not None and c.requirements.value:
            text += " " + c.requirements.value
        for label, pat in _PATTERNS.items():
            m = pat.search(text)
            if not m:
                continue
            name, url = _COURSES[label]
            g = asked.setdefault(label, Gap(label, 0, name, url))
            g.count += 1
            if len(g.examples) < 3:
                q = " ".join(text[max(0, m.start() - 60) : m.end() + 60].split())
                g.examples.append((o.id, str(c.title.value or o.title), q))
    have = {k for k in asked if _has(profile, k)}
    gaps = sorted((g for k, g in asked.items() if k not in have), key=lambda g: (-g.count, g.skill))
    strengths = sorted(((k, asked[k].count) for k in have), key=lambda x: (-x[1], x[0]))
    return SkillsReport(gaps[:limit], strengths, len(opps))
