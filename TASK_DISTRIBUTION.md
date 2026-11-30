# ТЕХНИЧЕСКИЙ РЕГЛАМЕНТ И РАСПРЕДЕЛЕНИЕ ОБЯЗАННОСТЕЙ: GEMINI & CLAUDE
**Проект:** ИИ-помощник проверки правописания в деловой переписке (Хантатон-2026, трек «Профи»)  
**Архитектура:** Hybrid Multi-Tier Pipeline (FastAPI + React + LanguageTool + Regional Matcher + Local LLM Ollama)  
**Репозиторий:** `khantaton2026_spellchecker`  

---

## 1. Карта ответственности агентов и инженеров

| Агент / Роль | Ответственный инженер | Зона ответственности (Что делает) |
|---|---|---|
| **Gemini (Этот агент)** | **Кодер 1 (Хост: Ноутбук 32GB RAM, RTX 4050 6GB)** | • **Слой 2 (Regional Entity Matcher):** Парсер `terms.py` и `fake_reference_catalog.sql`, построение индекса нечеткого поиска (`RapidFuzz`, `pymorphy3`), падежные формы, сопоставление должностей и ФИО.<br>• **Локальная LLM (Слой 3):** Поднятие `ollama run qwen2.5:3b`, интеграция точечной проверки сложных синтаксических конструкций.<br>• **Бенчмарк-валидатор (F1-score):** Автоматический расчет Precision, Recall, F1 на 121 эталонном письме.<br>• **Синхронизация и координация:** Ведение `SYNC_STATUS.md` в корне репозитория. |
| **Claude** | **Кодер 2 (Второй разработчик)** | • **Слой 1 (LanguageTool):** Обертка над локальным LanguageTool для орфографии, опечаток вне словаря и пунктуации (пробелы у знаков препинания).<br>• **Модуль дедупликации (NMS):** Объединение ошибок Слоя 1, Слоя 2 и Слоя 3 без пересечений диапазонов `[start:end]` (приоритет у справочников).<br>• **FastAPI Backend:** Маршруты `POST /api/v1/check`, `POST /api/v1/export-docx`, Pydantic-контракты.<br>• **React Frontend:** Двухпанельный редактор с подсветкой ошибок и принятием правок в 1 клик.<br>• **Docker:** `Dockerfile` и `docker-compose.yml`. |

---

## 2. Единый контракт данных (Pydantic / JSON Schema)

Оба агента строго следуют единой структуре ошибки. Никаких разночтений в ключах!

```python
from pydantic import BaseModel, Field
from typing import List, Optional

class ErrorItem(BaseModel):
    id: int
    start: int = Field(..., description="Абсолютный начальный символ (char offset) в исходном тексте")
    end: int = Field(..., description="Абсолютный конечный символ (char offset)")
    error_text: str = Field(..., description="Исходный фрагмент с ошибкой")
    suggested_text: str = Field(..., description="Предлагаемый правильный вариант")
    type: str = Field(..., description="Категория: 'reference_toponym' | 'reference_fio' | 'reference_org' | 'punctuation' | 'grammar' | 'spelling' | 'oov'")
    severity: str = Field(default="critical", description="'critical' | 'warning' | 'info'")
    rule: str = Field(..., description="Название правила / источника проверки")
    explanation: str = Field(..., description="Понятное человеку объяснение ошибки")

class DocumentCheckResponse(BaseModel):
    document_id: str
    filename: str
    processing_time_ms: int
    stats: dict
    errors: List[ErrorItem]
```

---

## 3. Матрица классов ошибок (по эталонному датасету жюри)

| Класс в `comments.xml` датасета | Кто обрабатывает | Алгоритм решения |
|---|---|---|
| **Справочник: топоним** (85 шт) | **Gemini** | `RegionalMatcher`: сопоставление с городами, поселками ХМАО из `terms.py` и `fake_reference_catalog.sql` через скользящее окно токенов и Levenshtein $\le 2$. |
| **Справочник: организация** (77 шт) | **Gemini** | `RegionalMatcher`: сверка полных и сокращенных названий департаментов Югры, контроль заглавных букв и кавычек. |
| **Справочник: ФИО** (140 шт) | **Gemini** | Сверка ФИО и инициалов, проверка привязки руководителя к организации (`manager` в SQL), учет склонений (мужские/женские). |
| **Пунктуация** (294 шт) | **Claude** | `LanguageTool` + регулярные выражения для пробелов перед запятыми, точками, закрывающими кавычками и скобками. |
| **Орфография** (95 шт) | **Claude** | `LanguageTool` (правила русской орфографии). |
| **Грамматика** (132 шт) | **Gemini + Claude** | Согласование падежей и окончаний причастий/прилагательных через `LanguageTool` + точечный вызов локальной `qwen2.5:3b`. |
| **Вне словаря** (81 шт) | **Claude** | `LanguageTool` (поиск слов с грубыми опечатками). |

---

## 4. Протокол взаимодействия через `SYNC_STATUS.md`

Чтобы Gemini и Claude не мешали друг другу и не ломали ветки:
1. В корне репозитория ведется файл `SYNC_STATUS.md`.
2. Каждый агент перед началом работы над задачей отмечает статус `[IN PROGRESS]` с кратким описанием.
3. По завершении этапа фиксируются:
   * Созданные/измененные файлы.
   * Текущие метрики на валидаторе (F1-score, время инференса).
   * Задачи для смежного агента.
4. Разработка ведется в изолированных модулях:
   * Gemini пишет в `backend/app/services/matcher/` и `scripts/`.
   * Claude пишет в `backend/app/api/`, `backend/app/services/languagetool/`, `frontend/`.
   * Точка интеграции: `backend/app/services/pipeline.py` (Non-Maximum Suppression).
