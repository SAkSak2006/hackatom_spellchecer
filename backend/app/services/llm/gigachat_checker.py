import os
import json
import re
from typing import List
from dotenv import load_dotenv
from gigachat import GigaChat
from gigachat.models import Chat, Messages, MessagesRole
from backend.app.models.schemas import ErrorItem

load_dotenv()

SYSTEM_PROMPT = """Ты — строгий корректор официальных деловых писем органов власти Югры (ХМАО — Югра, ГОСТ Р 7.0.97-2016).
Твоя задача — находить ТОЛЬКО бесспорные ошибки, которые нельзя отловить простым словарём:
1. Нарушение согласования или управления (например: «согласно приказа» → «согласно приказу», «по завершению» → «по завершении», «оплатить за проезд» → «оплатить проезд»).
2. Смысловые паронимы (например: «предоставить слово» / «представить отчёт», «адресат» / «адресант», «компания» / «кампания»).
3. Грубые пропуски запятых в придаточных предложениях и причастных оборотах.

СТРОГО ЗАПРЕЩЕНО:
- Трогать ФИО, инициалы, должности, названия организаций, топонимы, даты и номера документов.
- Менять стилистику или предлагать синонимы, если исходная фраза грамматически верна.
- Выделять целые предложения: «error_text» должен содержать ТОЛЬКО минимальный фрагмент с ошибкой (1–4 слова).

Верни СТРОГО JSON-массив (без markdown и пояснений) вида:
[{"error_text": "1-4 слова с ошибкой", "suggested_text": "исправление", "explanation": "краткое правило (1 предложение)"}]
Если бесспорных ошибок нет — верни: []"""


class GigaChatChecker:
    """Слой 3: Опциональный глубокий контекстный анализ через Sber GigaChat API."""

    def __init__(self):
        self.credentials = os.getenv("GIGACHAT_CREDENTIALS", "").strip()
        self.scope = os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS").strip()
        self.model = os.getenv("GIGACHAT_MODEL", "GigaChat-3-Lightning").strip()
        self.last_error: str | None = None
        if not self.credentials:
            print("[GigaChatChecker] GIGACHAT_CREDENTIALS не задан — Слой 3 (GigaChat) отключён, работает локальный контур.")

    @property
    def is_configured(self) -> bool:
        return bool(self.credentials)

    def check_text(self, text: str) -> List[ErrorItem]:
        self.last_error = None
        if not text.strip():
            return []
        if not self.is_configured:
            self.last_error = "Токен GigaChat (GIGACHAT_CREDENTIALS) не задан — проверка выполнена локальным контуром без LLM."
            return []

        try:
            with GigaChat(
                credentials=self.credentials,
                scope=self.scope,
                model=self.model,
                verify_ssl_certs=False,
                timeout=15.0,
            ) as giga:
                payload = Chat(
                    messages=[
                        Messages(role=MessagesRole.SYSTEM, content=SYSTEM_PROMPT),
                        Messages(role=MessagesRole.USER, content=f"Проверь текст:\n\n{text[:4000]}"),
                    ],
                    temperature=0.1,
                    max_tokens=1024,
                )
                resp = giga.chat(payload)
                raw = resp.choices[0].message.content.strip()
        except Exception as exc:
            print(f"[GigaChatChecker] Fallback (skipped): {exc}")
            self.last_error = "Ошибка обращения к GigaChat API — выполнена резервная локальная проверка."
            return []

        # Извлекаем JSON-массив из ответа
        match = re.search(r'\[.*\]', raw, re.DOTALL)
        if not match:
            return []

        try:
            items = json.loads(match.group(0))
        except Exception:
            return []

        errors: List[ErrorItem] = []
        err_id = 20000
        search_from = 0

        for item in items:
            if not isinstance(item, dict):
                continue
            err_txt = str(item.get("error_text", "")).strip()
            sug_txt = str(item.get("suggested_text", "")).strip()
            expl = str(item.get("explanation", "Рекомендация ИИ-корректора по грамматике и стилю.")).strip()

            if not err_txt or not sug_txt or err_txt == sug_txt:
                continue
            # Отсекаем галлюцинации: слишком длинные фразы, числа/даты, инициалы и пояснения в скобках
            if len(err_txt) > 55 or len(err_txt.split()) > 6:
                continue
            if re.search(r'\d|[А-ЯЁ]\.[А-ЯЁ]\.', err_txt) or '(или ' in sug_txt:
                continue

            # Ищем точное вхождение подстроки в исходном тексте (исключаем галлюцинации смещений)
            idx = text.find(err_txt, search_from)
            if idx == -1:
                idx = text.find(err_txt)
            if idx == -1:
                continue

            errors.append(
                ErrorItem(
                    id=err_id,
                    start=idx,
                    end=idx + len(err_txt),
                    error_text=err_txt,
                    suggested_text=sug_txt,
                    type="grammar",
                    severity="warning",
                    rule="ИИ-корректор (GigaChat)",
                    explanation=expl,
                )
            )
            err_id += 1
            search_from = idx + len(err_txt)

        return errors
