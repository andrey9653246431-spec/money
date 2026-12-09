"""Переписывание evergreen-текстов дня через Gemini API.

Модуль включается только явно: GEMINI_TEXT_ENABLED=true и секрет GEMINI_API_KEY.
Gemini получает готовый текст из редакционной библиотеки и переписывает его
в авторской манере, не добавляя фактов. Любой сбой, ошибка API или ответ,
не прошедший проверки, оставляет текст из библиотеки. Изображения здесь не
создаются: карточки рисует локальный design_factory.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import date as date_type
from typing import Any

try:
    from .validate_content import BANNED, HIGH_RISK
except ImportError:  # Direct execution
    from validate_content import BANNED, HIGH_RISK

DEFAULT_MODEL = "gemini-3.8-flash"
API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GENERATOR_LABEL = "dbp-gemini-text"
MARKDOWN_CHARS = set("*_#`[]|")
NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")
URL_RE = re.compile(r"https?://|www\.|@|t\.me", re.IGNORECASE)

PROMPT_TEMPLATE = """Ты редактор финансового Telegram-канала «Деньги без паники».
Перепиши текст ниже в живой авторской манере: короче фразы, конкретика, позиция.

Жёсткие правила:
- сохрани все факты, числа и примеры из исходного текста; ничего нового не добавляй;
- не придумывай источники, эксперты, цитаты, акции, цены и проценты;
- не используй Markdown: ни звёздочек, ни решёток, ни списков с маркерами, ни ссылок;
- не пиши «в современном мире», «важно отметить», «подводя итог» и подобные шаблоны;
- раздели текст на 2–4 абзаца пустой строкой;
- длина примерно как у исходного текста.

Ответ верни строго JSON вида {{"text": "..."}} без пояснений.

Исходный текст:
\"\"\"
{source}
\"\"\"
"""


def enabled_from_env(environ: dict[str, str] | None = None) -> bool:
    env = os.environ if environ is None else environ
    return env.get("GEMINI_TEXT_ENABLED", "").strip().lower() == "true" and bool(
        env.get("GEMINI_API_KEY", "").strip()
    )


def build_prompt(source: str) -> str:
    return PROMPT_TEMPLATE.format(source=source)


def call_gemini(prompt: str, api_key: str, model: str, timeout: int = 60) -> str:
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.7,
            "responseMimeType": "application/json",
        },
    }
    request = urllib.request.Request(
        API_URL.format(model=model),
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        payload = json.loads(response.read().decode("utf-8"))
    try:
        return payload["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError) as error:
        raise ValueError("Gemini вернул ответ без текста") from error


def parse_rewrite(raw: str) -> str:
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("text"), str):
        raise ValueError("Ответ не содержит поле text")
    return data["text"].strip()


def check_rewrite(source: str, rewrite: str) -> list[str]:
    """Возвращает список причин отклонения; пустой список значит текст принят."""
    problems: list[str] = []
    if not rewrite:
        return ["пустой текст"]
    folded = rewrite.casefold()
    for phrase in BANNED:
        if phrase in folded:
            problems.append(f"шаблонная фраза «{phrase}»")
    if any(char in MARKDOWN_CHARS for char in rewrite):
        problems.append("Markdown-символы")
    if URL_RE.search(rewrite):
        problems.append("ссылка, адрес или упоминание")
    source_numbers = set(NUMBER_RE.findall(source))
    new_numbers = set(NUMBER_RE.findall(rewrite)) - source_numbers
    if new_numbers:
        problems.append(f"новые числа: {sorted(new_numbers)}")
    for stem in HIGH_RISK:
        if stem in folded and stem not in source.casefold():
            problems.append(f"новая финансовая тема «{stem}»")
    ratio = len(rewrite) / max(len(source), 1)
    if not 0.7 <= ratio <= 1.3:
        problems.append(f"длина {ratio:.2f} от исходной")
    paragraphs = [part for part in rewrite.split("\n\n") if part.strip()]
    if not 2 <= len(paragraphs) <= 4:
        problems.append(f"абзацев: {len(paragraphs)}")
    return problems


def rewrite_text(source: str, api_key: str, model: str) -> str | None:
    """Возвращает переписанный текст или None, если Gemini не дал пригодный результат."""
    try:
        raw = call_gemini(build_prompt(source), api_key, model)
        rewrite = parse_rewrite(raw)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError) as error:
        print(f"WARNING: Gemini недоступен, оставлен текст библиотеки: {error}", file=sys.stderr)
        return None
    problems = check_rewrite(source, rewrite)
    if problems:
        print(
            "WARNING: ответ Gemini отклонён, оставлен текст библиотеки: " + "; ".join(problems),
            file=sys.stderr,
        )
        return None
    return rewrite


def apply_gemini_text(
    payload: dict[str, Any], content_date: date_type, environ: dict[str, str] | None = None
) -> dict[str, Any]:
    """Меняет telegram_text и max_text у постов, где переписывание прошло проверку."""
    env = os.environ if environ is None else environ
    if not enabled_from_env(env):
        return payload
    api_key = env["GEMINI_API_KEY"].strip()
    model = env.get("GEMINI_MODEL", "").strip() or DEFAULT_MODEL
    for post in payload.get("posts", []):
        source = post.get("telegram_text", "")
        rewrite = rewrite_text(source, api_key, model)
        if rewrite is None:
            continue
        post["telegram_text"] = rewrite
        post["max_text"] = rewrite
        post["reviewer"] = f"{GENERATOR_LABEL}/{model}+library-v{payload.get('library_version')}"
        post["review_reason"] = (
            "Текст переписан Gemini по редакционной evergreen-библиотеке; "
            "факты и числа проверены относительно исходного текста"
        )
    payload["editorial_summary"] = (
        payload.get("editorial_summary", "")
        + f" Тексты переписаны через Gemini ({model}) с проверкой; при сбое остался текст библиотеки."
    )
    return payload
