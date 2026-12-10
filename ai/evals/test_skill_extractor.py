
import pytest

from ai.extraction.skill_extractor import (
    extract_skills_from_rules,
    extract_skills,
)


class MockClient:
    """Mock Gemini client for testing without real API calls."""

    def __init__(self, reply):
        self.reply = reply
        self.calls = 0

    def generate(self, prompt, *args, **kwargs):
        self.calls += 1

        if isinstance(self.reply, Exception):
            raise self.reply

        return self.reply, {"total_tokens": 0}


# Job description and expected skills.
CASES = [
    # Programming languages
    (
        "Python and Java developer required",
        ["Python", "Java"],
    ),
    (
        "Looking for a JavaScript and TypeScript developer",
        ["JavaScript", "TypeScript"],
    ),
    (
        "C, C++ and C# programming experience",
        ["C", "C++", "C#"],
    ),

    # Frameworks
    (
        "React, Angular and Vue.js experience required",
        ["React", "Angular", "Vue.js"],
    ),
    (
        "Backend developer with Django and FastAPI",
        ["Django", "FastAPI"],
    ),
    (
        "Spring Boot and Node.js developer",
        ["Spring Boot", "Node.js"],
    ),

    # Frontend
    (
        "HTML, CSS, Bootstrap and Tailwind CSS",
        ["HTML", "CSS", "Bootstrap", "Tailwind CSS"],
    ),

    # Databases
    (
        "Experience with PostgreSQL, MySQL and MongoDB",
        ["PostgreSQL", "MySQL", "MongoDB"],
    ),

    # AI / ML
    (
        "Machine Learning, Deep Learning and TensorFlow",
        ["Machine Learning", "Deep Learning", "TensorFlow"],
    ),
    (
        "Experience with PyTorch, Pandas and NumPy",
        ["PyTorch", "Pandas", "NumPy"],
    ),

    # APIs and tools
    (
        "REST APIs, GraphQL, Git and GitHub",
        ["REST API", "GraphQL", "Git", "GitHub"],
    ),
    (
        "Docker, Kubernetes and AWS experience",
        ["Docker", "Kubernetes", "AWS"],
    ),

    # Case-insensitive matching
    (
        "PYTHON, DJANGO AND REACT",
        ["Python", "React", "Django"],
    ),

    # Duplicate prevention
    (
        "Python developer with Python3 and Python programming",
        ["Python"],
    ),

    # No skills
    (
        "We are looking for a motivated team player",
        [],
    ),

    # Additional edge cases
    ("We use React.js in our frontend", ["React"]),
    ("Node.js and Express.js backend", ["Node.js", "Express.js"]),
    ("C++ and C# developer", ["C++", "C#"]),
    ("React.js developer", ["React"]),
    ("Python, Python3 and Python developer", ["Python"]),
]


@pytest.mark.parametrize("text,expected", CASES)
def test_extract_skills_from_rules(text, expected):
    result = extract_skills_from_rules(text)
    assert result == expected


def test_ai_fallback_extracts_unknown_skill():
    client = MockClient({"skills": ["Rust", "Python"]})

    result = extract_skills(
        "We need a Rust developer",
        use_ai=True,
        client=client,
    )

    assert result == ["Rust", "Python"]
    assert client.calls == 1


def test_ai_skipped_when_rules_are_confident():
    client = MockClient({"skills": ["Python"]})

    result = extract_skills(
        "We need a Python developer",
        use_ai=True,
        client=client,
    )

    assert result == ["Python"]
    assert client.calls == 0


def test_ai_disabled_by_default():
    client = MockClient({"skills": ["Rust"]})

    result = extract_skills(
        "We need a Rust developer",
        client=client,
    )

    assert result == []
    assert client.calls == 0


def test_ai_invalid_response_falls_back_to_rules():
    client = MockClient({"wrong_key": ["Rust"]})

    result = extract_skills(
        "We need a Rust developer",
        use_ai=True,
        client=client,
    )

    assert result == []
    assert client.calls == 1


def test_ai_exception_falls_back_to_rules():
    client = MockClient(RuntimeError("Gemini API failed"))

    result = extract_skills(
        "We need a Rust developer",
        use_ai=True,
        client=client,
    )

    assert result == []
    assert client.calls == 1


def test_ai_removes_duplicate_skills():
    client = MockClient({
        "skills": ["python", "Python", "Rust", " rust "]
    })

    result = extract_skills(
        "We need a Rust developer",
        use_ai=True,
        client=client,
    )

    assert result == ["Python", "Rust"]


def test_ai_preserves_unknown_skill_name():
    client = MockClient({"skills": ["PostGIS"]})

    result = extract_skills(
        "We need a PostGIS developer",
        use_ai=True,
        client=client,
    )

    assert result == ["PostGIS"]


def test_ai_without_client_does_not_crash():
    result = extract_skills(
        "We need a Rust developer",
        use_ai=True,
        client=None,
    )

    assert result == []


def test_ai_ignores_non_string_skills():
    client = MockClient({
        "skills": ["Rust", 123, None, "Python"]
    })

    result = extract_skills(
        "We need a Rust developer",
        use_ai=True,
        client=client,
    )

    assert result == ["Rust", "Python"]
