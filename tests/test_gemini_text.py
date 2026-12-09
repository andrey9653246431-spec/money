import json
import sys
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import gemini_text as gt  # noqa: E402

SOURCE = (
    "Подписки легко забыть. Раз в месяц открывайте банковское приложение "
    "и смотрите списания за 30 дней.\n\nЕсли сумма выросла, отмените лишнее."
)


def test_disabled_without_flag_or_key():
    assert gt.enabled_from_env({}) is False
    assert gt.enabled_from_env({"GEMINI_TEXT_ENABLED": "true"}) is False
    assert gt.enabled_from_env({"GEMINI_API_KEY": "k"}) is False
    assert gt.enabled_from_env({"GEMINI_TEXT_ENABLED": "true", "GEMINI_API_KEY": "k"}) is True


def test_good_rewrite_accepted():
    rewrite = (
        "Подписки легко забыть. Раз в месяц откройте банк и посмотрите списания за 30 дней.\n\n"
        "Выросла сумма? Отмените лишнее."
    )
    assert gt.check_rewrite(SOURCE, rewrite) == []


def test_rejects_new_numbers_markdown_links_and_banned_phrases():
    assert any("новые числа" in p for p in gt.check_rewrite(SOURCE, "Раз в 7 дней.\n\nДа."))
    assert any("Markdown" in p for p in gt.check_rewrite(SOURCE, "**Подписки** легко.\n\nДа, 30 дней."))
    assert any("ссылка" in p for p in gt.check_rewrite(SOURCE, "См. https://example.com.\n\nДа, 30 дней."))
    assert any("шаблонная" in p for p in gt.check_rewrite(SOURCE, "Важно отметить: 30 дней.\n\nДа."))


def test_rejects_new_financial_topic_and_single_paragraph():
    assert any("скидк" in p for p in gt.check_rewrite(SOURCE, "Скидка 30 дней.\n\nДа."))
    assert any("абзацев" in p for p in gt.check_rewrite(SOURCE, "Одна строка про 30 дней и подписки."))


def test_parse_rewrite_requires_text_field():
    assert gt.parse_rewrite('{"text": " привет "}') == "привет"
    try:
        gt.parse_rewrite('{"other": 1}')
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")


def test_apply_falls_back_on_api_error():
    payload = {"posts": [{"telegram_text": SOURCE, "max_text": SOURCE, "reviewer": "lib"}], "library_version": "1.2.0", "editorial_summary": "x"}
    env = {"GEMINI_TEXT_ENABLED": "true", "GEMINI_API_KEY": "k"}
    with mock.patch.object(gt, "call_gemini", side_effect=OSError("network")):
        result = gt.apply_gemini_text(payload, date(2026, 11, 20), env)
    assert result["posts"][0]["telegram_text"] == SOURCE
    assert result["posts"][0]["reviewer"] == "lib"


def test_apply_replaces_text_when_valid():
    payload = {"posts": [{"telegram_text": SOURCE, "max_text": SOURCE, "reviewer": "lib"}], "library_version": "1.2.0", "editorial_summary": "x"}
    good = json.dumps({"text": "Подписки легко забыть, и деньги уходят тихо. Откройте банковское приложение и посмотрите списания за 30 дней.\n\nЕсли сумма выросла, отмените лишнее и не ждите конца месяца."})
    env = {"GEMINI_TEXT_ENABLED": "true", "GEMINI_API_KEY": "k", "GEMINI_MODEL": "gemini-3.8-flash"}
    with mock.patch.object(gt, "call_gemini", return_value=good):
        result = gt.apply_gemini_text(payload, date(2026, 11, 20), env)
    post = result["posts"][0]
    assert post["telegram_text"] == post["max_text"]
    assert post["reviewer"].startswith("dbp-gemini-text/gemini-3.8-flash")


def test_apply_noop_when_disabled():
    payload = {"posts": [{"telegram_text": SOURCE, "max_text": SOURCE}], "editorial_summary": "x"}
    with mock.patch.object(gt, "call_gemini") as call:
        gt.apply_gemini_text(payload, date(2026, 11, 20), {})
    call.assert_not_called()
