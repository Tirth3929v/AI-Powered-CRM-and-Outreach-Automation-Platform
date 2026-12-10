
"""
AI-24: Tech Stack & Role Skill Tag Extractor.

Extracts normalized technical skills from job descriptions.
"""

import re
from typing import List, Optional, Protocol


CONFIDENCE_THRESHOLD = 0.6


# Canonical skill names and their possible variations.
SKILL_KEYWORDS = {
    # Programming languages
    "Python": ["python", "python3"],
    "Java": ["java"],
    "JavaScript": ["javascript"],
    "TypeScript": ["typescript", "ts"],
    "C": ["c"],
    "C++": ["c++"],
    "C#": ["c#"],

    # Frameworks
    "React": ["react", "react.js", "reactjs"],
    "Angular": ["angular"],
    "Vue.js": ["vue", "vue.js"],
    "Django": ["django"],
    "FastAPI": ["fastapi"],
    "Flask": ["flask"],
    "Spring Boot": ["spring boot"],
    "Node.js": ["node.js", "nodejs"],
    "Express.js": ["express.js", "express"],

    # Frontend
    "HTML": ["html", "html5"],
    "CSS": ["css", "css3"],
    "Bootstrap": ["bootstrap"],
    "Tailwind CSS": ["tailwind", "tailwind css"],

    # Databases
    "PostgreSQL": ["postgresql", "postgres"],
    "MySQL": ["mysql"],
    "MongoDB": ["mongodb"],
    "SQLite": ["sqlite"],
    "Redis": ["redis"],

    # AI / ML
    "Machine Learning": ["machine learning", "ml"],
    "Deep Learning": ["deep learning"],
    "TensorFlow": ["tensorflow"],
    "PyTorch": ["pytorch"],
    "Scikit-learn": ["scikit-learn", "sklearn"],
    "Pandas": ["pandas"],
    "NumPy": ["numpy"],
    "Natural Language Processing": [
        "natural language processing",
        "nlp",
    ],

    # APIs and tools
    "REST API": [
        "rest api",
        "rest apis",
        "restful api",
        "restful apis",
    ],
    "GraphQL": ["graphql"],
    "Git": ["git"],
    "GitHub": ["github"],
    "Docker": ["docker"],
    "Kubernetes": ["kubernetes"],
    "AWS": ["aws", "amazon web services"],
    "Azure": ["azure"],
}


class LLMClient(Protocol):
    """Expected interface for the Gemini client."""

    def generate(self, prompt: str, *args, **kwargs):
        ...


def extract_skills_from_rules(text: str) -> List[str]:
    """Extract known skills using deterministic keyword matching."""

    if not isinstance(text, str) or not text.strip():
        return []

    text = text.lower()
    found_skills = []

    for skill, keywords in SKILL_KEYWORDS.items():
        for keyword in keywords:

            if keyword in {"c", "ts", "ml"}:
                pattern = (
                    r"(?<![a-zA-Z0-9])"
                    + re.escape(keyword)
                    + r"(?![a-zA-Z0-9+#])"
                )
            else:
                pattern = (
                    r"(?<![a-zA-Z0-9])"
                    + re.escape(keyword)
                    + r"(?![a-zA-Z0-9])"
                )

            if re.search(pattern, text):
                found_skills.append(skill)
                break

    return found_skills


def _get_rule_confidence(skills: List[str]) -> float:
    """Return a simple confidence estimate for rule-based extraction."""

    if skills:
        return 0.8

    return 0.0


_AI_PROMPT = """
You are a technical skill extraction assistant.

Extract technical skills from the job description.

Return ONLY valid JSON in this format:
{{
    "skills": ["Python", "Django", "React"]
}}

Rules:
1. Return only skills explicitly mentioned in the job description.
2. Use canonical names for skills in the provided list.
3. For other explicitly mentioned technical skills, return their standard technology names.
4. Do not return duplicate skills.
5. Do not invent skills.
6. Ignore non-technical skills.

Allowed skills:
{allowed_skills}

Job description:
{text}
"""


def _parse_with_ai(
    text: str,
    client: LLMClient,
) -> Optional[List[str]]:
    """Extract and normalize skills using the AI client."""

    try:
        prompt = _AI_PROMPT.format(
            allowed_skills=", ".join(SKILL_KEYWORDS.keys()),
            text=text,
        )

        data, _usage = client.generate(prompt)

        if not isinstance(data, dict):
            return None

        skills = data.get("skills")

        if not isinstance(skills, list):
            return None

        normalized = []
        seen = set()

        for skill in skills:
            if not isinstance(skill, str):
                continue

            skill = skill.strip()

            if not skill:
                continue

            canonical = None

            for name, keywords in SKILL_KEYWORDS.items():
                if (
                    skill.lower() == name.lower()
                    or skill.lower() in keywords
                ):
                    canonical = name
                    break

            final_skill = canonical or skill

            if final_skill.lower() not in seen:
                normalized.append(final_skill)
                seen.add(final_skill.lower())

        return normalized

    except Exception:
        return None


def extract_skills(
    text: str,
    use_ai: bool = False,
    client: Optional[LLMClient] = None,
    threshold: float = CONFIDENCE_THRESHOLD,
) -> List[str]:
    """
    Extract technical skills using rules first and optional AI fallback.
    """

    # Step 1: Rule-based extraction.
    rules = extract_skills_from_rules(text)

    # Step 2: Calculate confidence.
    confidence = _get_rule_confidence(rules)

    # Step 3: Skip AI when rules are confident or AI is unavailable.
    if confidence >= threshold or not use_ai or client is None:
        return rules

    # Step 4: Try AI fallback.
    ai_skills = _parse_with_ai(text, client)

    # Step 5: Preserve rule results if AI fails.
    if ai_skills is None:
        return rules

    # Step 6: Combine results without duplicates.
    return list(dict.fromkeys(rules + ai_skills))
