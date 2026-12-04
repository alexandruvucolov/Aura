"""OpenRouter async client and response helpers."""

from __future__ import annotations

import re

from openai import AsyncOpenAI

from bot.config import get_settings

_client: AsyncOpenAI | None = None

# Markers some models prepend to bubbles (e.g. "(voice) hello") — stripped out.
_VOICE_MARKER_RE = re.compile(
    r"^[\[\(]\s*(?:voice|voce|voice\s*note|mesaj\s*vocal|audio)\s*[\]\)]\s*:?\s*",
    re.IGNORECASE,
)

# Phrases a censored model uses to break character and admit it's an AI /
# assistant (or refuse a request). When DeepSeek's content filter kicks in it
# returns one of these instead of staying in the Aura persona.
_REFUSAL_PATTERNS = (
    r"asistent",                    # RO assistant
    r"assistant",                   # EN assistant
    r"language model",
    r"model de limbaj",
    r"artificial intelligence",
    r"chatbot",
    r"i'?m (?:just )?(?:an? )?ai\b",
    r"\bas an ai\b",
    r"\bi cannot\b",
    r"\bi can'?t\b",
    r"i'?m not (?:a )?(?:real|human|girl|person|your)",
    r"i am not (?:a )?(?:real|human|girl|person|your)",
    r"\bnu sunt (?:o|un) (?:fata|persoana|om|fiinta|robot|bot)(?: (?:reala|adevarata))?",
    r"\bnu pot (?:sa )?(?:ma prefac|pretind|joc|fiu)",
    r"\bnu ma pot preface\b",
    # Media-send refusals ("I can't send pictures / voice messages")
    r"\bnu pot (?:sa |să )?(?:trimite|trimit|genera|crea)\b",
    r"\bnu (?:mai )?trimit\b",
    r"\bnu am (?:cum|capacitatea|abilitatea) (?:sa |să )?(?:trimite|trimit|genera|crea)\b",
    r"\bnu pot (?:sa |să )?face (?:poze|poza|selfie|fotografii|imagini)\b",
    r"\bcan'?t send\b",
    r"\bcannot send\b",
    r"\bunable to send\b",
)


def get_client() -> AsyncOpenAI:
    """Return a lazily-created AsyncOpenAI client pointed at OpenRouter."""
    global _client
    if _client is None:
        settings = get_settings()
        _client = AsyncOpenAI(
            base_url=settings.openrouter_base_url,
            api_key=settings.openrouter_api_key,
        )
    return _client


async def chat(
    messages: list[dict],
    *,
    model: str | None = None,
    temperature: float = 0.9,
    max_tokens: int = 2000,
) -> str:
    """Send a chat completion and return the trimmed assistant text."""
    settings = get_settings()
    response = await get_client().chat.completions.create(
        model=model or settings.openrouter_model,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    content = response.choices[0].message.content
    return (content or "").strip()


def is_refusal(text: str) -> bool:
    """True if the reply looks like a censored model breaking character (an
    "I'm just an AI assistant" refusal) rather than an in-character answer."""
    lowered = text.lower()
    return any(re.search(pattern, lowered) for pattern in _REFUSAL_PATTERNS)


def split_bubbles(text: str, delimiter: str = "|||") -> list[str]:
    """Split a reply into clean, non-empty bubbles.

    Uses the explicit ``delimiter`` first, then falls back to blank lines
    (2+ newlines) so a model that skips the delimiter still gets split.
    """
    bubbles: list[str] = []
    for part in text.split(delimiter):
        for sub in re.split(r"\n\s*\n", part):
            sub = _VOICE_MARKER_RE.sub("", sub).strip()
            if sub:
                bubbles.append(sub)
    return bubbles


async def extract_facts(conversation: list[dict], *, model: str | None = None) -> list[str]:
    """Extract durable facts about the user from a conversation transcript."""
    settings = get_settings()
    history = "\n".join(f"{message['role']}: {message['content']}" for message in conversation)
    messages = [
        {
            "role": "system",
            "content": (
                "Extract durable facts about the USER from this conversation. "
                "Output one fact per line, in third person (e.g. 'User has a dog named Max'). "
                "Only output facts about the user, nothing else. "
                "If there are no new facts, output exactly: NONE"
            ),
        },
        {"role": "user", "content": history},
    ]
    response = await get_client().chat.completions.create(
        model=model or settings.summary_model,
        messages=messages,
        temperature=0.2,
        max_tokens=300,
    )
    content = response.choices[0].message.content or ""
    lines = [line.strip("- ").strip() for line in content.splitlines() if line.strip()]
    return [line for line in lines if line and line.upper() != "NONE"]
