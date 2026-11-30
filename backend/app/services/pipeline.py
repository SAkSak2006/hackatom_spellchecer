from typing import List, Set, Tuple
from backend.app.models.schemas import ErrorItem
from backend.app.services.matcher.regional_matcher import RegionalMatcher
from backend.app.services.languagetool.lt_checker import LinguisticChecker
from backend.app.services.llm.gigachat_checker import GigaChatChecker

_regional_matcher: RegionalMatcher = None
_linguistic_checker: LinguisticChecker = None
_gigachat_checker = GigaChatChecker()


def reload_pipeline() -> None:
    """Перезагружает справочники (включая пользовательский словарь data/custom_dictionary.json)."""
    global _regional_matcher, _linguistic_checker
    _regional_matcher = RegionalMatcher()

    extra_words: Set[str] = set()
    for s in (_regional_matcher.exact_toponym_set | _regional_matcher.exact_fio_set | _regional_matcher.exact_org_set):
        for tok in s.replace('«', '').replace('»', '').replace('.', ' ').split():
            for sub in tok.split('-'):
                if len(sub) >= 3:
                    extra_words.add(sub.lower())

    for w in _regional_matcher.custom_data.get("words", []):
        if w.strip():
            extra_words.add(w.strip().lower())

    _linguistic_checker = LinguisticChecker(extra_known_words=extra_words)


def get_regional_matcher() -> RegionalMatcher:
    if _regional_matcher is None:
        reload_pipeline()
    return _regional_matcher


# Инициализируем при старте
reload_pipeline()

PRIORITY_MAP = {
    "reference_org": 5,
    "reference_fio": 5,
    "reference_toponym": 5,
    "grammar": 3,
    "spelling": 2,
    "oov": 2,
    "punctuation": 1,
}


def nms_merge(errors: List[ErrorItem]) -> List[ErrorItem]:
    """
    Non-Maximum Suppression: устраняет пересечения интервалов [start, end).
    Приоритет: Справочники Югры > Грамматика > Орфография > Пунктуация.
    """
    sorted_errs = sorted(
        errors,
        key=lambda e: (0 if e.id >= 20000 else PRIORITY_MAP.get(e.type, 0), e.end - e.start),
        reverse=True
    )

    accepted: List[ErrorItem] = []
    occupied: List[Tuple[int, int]] = []

    for err in sorted_errs:
        if any(max(err.start, s) < min(err.end, e) for s, e in occupied):
            continue
        accepted.append(err)
        occupied.append((err.start, err.end))

    accepted.sort(key=lambda e: e.start)
    for idx, err in enumerate(accepted, start=1):
        err.id = idx

    return accepted


def get_llm_status() -> dict:
    """Возвращает статус конфигурации слоя GigaChat."""
    return {
        "configured": _gigachat_checker.is_configured,
        "model": _gigachat_checker.model,
    }


def check_document_with_warnings(text: str, use_llm: bool = False) -> Tuple[List[ErrorItem], List[str]]:
    """
    Единый гибридный конвейер проверки текста + предупреждения (например, при отсутствии токена GigaChat):
    1. Слой 2: RegionalMatcher (топонимы, организации, ФИО Югры / ХМАО — Югра + пользовательские записи)
    2. Слой 1: LinguisticChecker (пунктуация, орфография, грамматика + разрешённые слова)
    3. Слой 3: GigaChat-3-Lightning (опционально при use_llm=True)
    4. Слой 4: NMS-слияние без коллизий координат
    """
    if not text or not text.strip():
        return [], []

    ref_errors = _regional_matcher.check_text(text)
    skip_spans = {(e.start, e.end) for e in ref_errors}

    ling_errors = _linguistic_checker.check_text(text, skip_spans=skip_spans)
    all_errors = ref_errors + ling_errors
    warnings: List[str] = []

    if use_llm:
        if _gigachat_checker.is_configured:
            llm_errors = _gigachat_checker.check_text(text)
            all_errors.extend(llm_errors)
            if _gigachat_checker.last_error:
                warnings.append(_gigachat_checker.last_error)
        else:
            warnings.append("Токен GigaChat (GIGACHAT_CREDENTIALS) не задан — проверка выполнена локальным контуром без LLM.")

    return nms_merge(all_errors), warnings


def check_document_pipeline(text: str, use_llm: bool = False) -> List[ErrorItem]:
    """Единый гибридный конвейер проверки текста."""
    errors, _ = check_document_with_warnings(text, use_llm=use_llm)
    return errors
