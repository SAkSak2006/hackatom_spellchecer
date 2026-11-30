import re
from typing import List, Set, Tuple
import pymorphy3
from spellchecker import SpellChecker
from rapidfuzz import process, fuzz
from backend.app.models.schemas import ErrorItem

KNOWN_ABBRS = {
    'хмао', 'югра', 'югры', 'югре', 'юнииит', 'мбоу', 'сош', 'омвд', 'куми',
    'бу', 'ау', 'ано', 'ку', 'фгбоу', 'фку', 'гку', 'мвд', 'фнс', 'фсс', 'пфр',
    'депздрав', 'депобр', 'депсоц', 'депфин', 'деппром', 'депит', 'депнедра',
    'депкульт', 'депдорхоз', 'депжкх', 'депспорта', 'дептруда', 'депэкономики',
    'депимущества', 'депполитики', 'депгосзаказа', 'депгосслужбы', 'депбезопасности',
    'депинформтехнологий', 'депобразования', 'деппромышленности', 'депмолодёжи',
    'гостехнадзор', 'госкультохрана', 'жилстройнадзор', 'природнадзор', 'ветслужба',
    'юграконтроль', 'тарифслужба', 'горадминистрация', 'райадминистрация', 'райуправление',
    'рст', 'икт', 'дит', 'двп', 'дгз', 'дггс', 'дз', 'дэр', 'дср', 'дуги', 'бсю', 'уад', 'югу', 'окб', 'аг',
    'гост', 'снип', 'санпин', 'фз', 'гк', 'тк', 'нк', 'ук', 'коап', 'апк', 'гпк',
    'инн', 'кпп', 'огрн', 'бик', 'кбк', 'октмо', 'окато', 'снилс', 'егрн', 'егрюл',
    'сэд', 'мфц', 'жкх', 'тсж', 'ит', 'ии', 'эцп', 'смэв', 'есиа', 'гис',
    'тел', 'факс', 'доб', 'ул', 'пр', 'пер', 'бул', 'наб', 'пл', 'мкр', 'кв', 'стр', 'корп', 'лит',
    'пгт', 'рп', 'снт', 'днт', 'рф', 'ссср', 'ооо', 'зао', 'оао', 'пао', 'ип', 'нко',
    'млн', 'млрд', 'тыс', 'руб', 'коп', 'экз', 'шт', 'чел', 'га', 'кг', 'км', 'см', 'мм',
    'тарко', 'сале', 'ханты', 'мансийск', 'сивыс', 'ях',
    'цифровизация', 'цифровизации', 'цифровизацию', 'цифровизацией', 'субсидирования', 'субсидирование'
}

NON_SENTENCE_END_ABBRS = {
    'тыс', 'млн', 'млрд', 'руб', 'коп', 'стр', 'рис', 'табл', 'доб', 'тел', 'факс',
    'корп', 'лит', 'офис', 'пом', 'пгт', 'снт', 'днт', 'пос', 'дер', 'обл', 'р-н',
    'ул', 'пр', 'пер', 'бул', 'наб', 'пл', 'мкр', 'кв', 'им', 'отд', 'арт', 'гл', 'ст'
}

SUBORDINATE_WORDS = (
    'который', 'которая', 'которое', 'которые', 'которого', 'которой', 'которых',
    'которым', 'которыми', 'котором', 'чтобы', 'поскольку'
)

PRE_CHTO_TRIGGERS = {
    'сообщаем', 'уведомляем', 'информируем', 'просим', 'отмечаем', 'считаем',
    'полагаем', 'подтверждаем', 'указываем', 'напоминаем', 'установлено',
    'выявлено', 'показано', 'известно', 'отмечено', 'указано', 'сказано', 'видно'
}


class LinguisticChecker:
    """
    Слой 1: Сверхбыстрый анализатор пунктуации, орфографии и грамматики на чистом Python.
    Работает без Java и без интернета за ~15-25 мс на документ.
    """
    def __init__(self, extra_known_words: Set[str] = None):
        self.morph = pymorphy3.MorphAnalyzer()
        self.spell = SpellChecker(language='ru', distance=1)
        self.known_extra = set(KNOWN_ABBRS)
        if extra_known_words:
            self.known_extra.update(w.lower() for w in extra_known_words)
        self.spell_vocab = list(self.spell.word_frequency.dictionary.keys())
        self._compile_rules()

    def _compile_rules(self):
        self.phrase_rules: List[Tuple[re.Pattern, str, str, str]] = [
            (re.compile(r'\b([Нн])е\s+взирая\b'), r'\1евзирая', 'Орфография', 'Предлог «невзирая» пишется слитно.'),
            (re.compile(r'\b([Вв])\s+тоже\s+время\b'), r'\1 то же время', 'Орфография', 'Устойчивое сочетание «в то же время» пишется раздельно.'),
            (re.compile(r'\b([Вв])\s+течении\s+(?=(?:трёх|трех|двух|четырёх|четырех|пяти|шести|семи|восьми|девяти|десяти|нескольких|рабочих|календарных|ближайших|текущего|прошедшего|этого|прошлого|следующего|всего|дня|дней|недели|недель|месяца|месяцев|квартала|кварталов|полугодия|года|лет|часа|часов|суток|времени|периода|срока|января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)\b)'), r'\1 течение ', 'Орфография', 'Производный предлог времени пишется «в течение» (с «е» на конце).'),
            (re.compile(r'\b([Вв])\s+следствии\b'), r'\1следствие', 'Орфография', 'Производный предлог причины «вследствие» пишется слитно с «е» на конце.'),
            (re.compile(r'\b([Вв])\s+последствии\b'), r'\1последствии', 'Орфография', 'Наречие «впоследствии» пишется слитно.'),
            (re.compile(r'\b([Аа])\s+так\s+же\b'), r'\1 также', 'Орфография', 'Присоединительный союз «а также» пишется слитно.'),
            (re.compile(r'\b([Пп])о\s+завершению\b'), r'\1о завершении', 'Грамматика', 'После предлога «по» в значении «после» требуется предложный падеж: «по завершении».'),
            (re.compile(r'\b([Пп])о\s+окончанию\b'), r'\1о окончании', 'Грамматика', 'После предлога «по» в значении «после» требуется предложный падеж: «по окончании».'),
            (re.compile(r'\b([Пп])о\s+прибытию\b'), r'\1о прибытии', 'Грамматика', 'Правильная форма: «по прибытии».'),
            (re.compile(r'\b([Пп])о\s+истечению\b'), r'\1о истечении', 'Грамматика', 'Правильная форма: «по истечении».'),
            (re.compile(r'\b([Пп])о\s+возвращению\b'), r'\1о возвращении', 'Грамматика', 'После предлога «по» в значении «после» требуется предложный падеж: «по возвращении».'),
            (re.compile(r'\b([Вв])\s+место\s+(?=[а-яё]{4,})'), r'\1место ', 'Орфография', 'Предлог «вместо» пишется слитно.'),
            (re.compile(r'\b([Оо])деть\s+(?=(?:[а-яё]+\s+)?(?:каск|форм|одежд|костюм|перчат|жилет|маск|халат|куртк|спецодежд))'), lambda m: ('Н' if m.group(1) == 'О' else 'н') + 'адеть ', 'Грамматика', 'По отношению к одежде и СИЗ используется глагол «надеть».'),
            (re.compile(r'\b([Хх])одатайствуем\s+предоставить\b'), r'\1одатайствуем представить', 'Грамматика', 'По отношению к награждению/поощрению используется глагол «представить».'),
            (re.compile(r'\b([Оо])\s+согласовании\s+проект\b'), r'\1 согласовании проекта', 'Грамматика', 'Существительное «проект» после «о согласовании» должно стоять в родительном падеже: «проекта».'),
            (re.compile(r'\b([Оо])\s+(предоставлени|согласовани|рассмотрени|проведени|направлени|выполнени|утверждени|назначени|оказани|выделени)е\b'), r'\1 \2и', 'Грамматика', 'После предлога «о» в теме письма требуется предложный падеж (-ии).'),
            (re.compile(r'\bэкономичного\s+развития\b'), 'экономического развития', 'Грамматика', 'Устойчивое сочетание: «экономического развития» (не «экономичного»).'),
            (re.compile(r'\bУважаемые\s+руководитель\b'), 'Уважаемые руководители', 'Грамматика', 'При обращении во множественном числе существительное должно стоять во множественном числе.'),
            (re.compile(r'\b([Пп])рилогается\b'), r'\1рилагается', 'Орфография', 'Корень с чередованием -лаг-/-лож-: перед «г» пишется «а» — «прилагается».'),
            (re.compile(r'\b([Сс])воевремнное\b'), r'\1воевременное', 'Орфография', 'Пропущена гласная «е» в слове «своевременное».'),
        ]

    def _is_known_word(self, word_lower: str) -> bool:
        if word_lower in self.known_extra:
            return True
        parses = self.morph.parse(word_lower)
        if any(p.is_known for p in parses):
            return True
        if word_lower in self.spell:
            return True
        return False

    def _fast_correction(self, word_lower: str) -> str:
        # 1. Быстрый поиск на расстоянии 1
        cands = self.spell.edit_distance_1(word_lower)
        known_cands = [c for c in cands if c in self.spell]
        if known_cands:
            return max(known_cands, key=lambda c: self.spell.word_frequency[c])
        # 2. Если длинное слово, ищем через RapidFuzz (быстро на C++)
        if len(word_lower) >= 6:
            res = process.extractOne(word_lower, self.spell_vocab, scorer=fuzz.ratio)
            if res and res[1] >= 80:
                return res[0]
        return ""

    def check_text(self, text: str, skip_spans: Set[Tuple[int, int]] = None) -> List[ErrorItem]:
        errors: List[ErrorItem] = []
        err_id = 10000

        # 1. Двойная запятая (,, -> ,)
        for m in re.finditer(r',,+', text):
            errors.append(ErrorItem(
                id=err_id, start=m.start(), end=m.end(),
                error_text=m.group(0), suggested_text=',',
                type="punctuation", severity="warning", rule="Пунктуация",
                explanation="Лишняя повторяющаяся запятая."
            ))
            err_id += 1

        # 2. Пропущенный пробел после запятой/точки с запятой/двоеточия
        for m in re.finditer(r'([А-Яа-яЁё0-9]+[,;:])([А-Яа-яЁё]{2,})', text):
            errors.append(ErrorItem(
                id=err_id, start=m.start(), end=m.end(),
                error_text=m.group(0), suggested_text=f"{m.group(1)} {m.group(2)}",
                type="punctuation", severity="warning", rule="Пунктуация",
                explanation="После знака препинания необходим пробел."
            ))
            err_id += 1

        # 2b. Пропущенный пробел после точки перед новым предложением (срок.Решение -> срок. Решение)
        for m in re.finditer(r'([а-яё]{2,}\.)([А-ЯЁ][а-яё]{2,})', text):
            errors.append(ErrorItem(
                id=err_id, start=m.start(), end=m.end(),
                error_text=m.group(0), suggested_text=f"{m.group(1)} {m.group(2)}",
                type="punctuation", severity="warning", rule="Пунктуация",
                explanation="После точки перед новым предложением необходим пробел."
            ))
            err_id += 1

        # 2c. Пропущена точка после «г» у года (2023 г Предложения -> 2023 г. Предложения)
        for m in re.finditer(r'\b((?:19|20)\d{2})[ \t]+(г)(?=[ \t]+[А-ЯЁ])', text):
            errors.append(ErrorItem(
                id=err_id, start=m.start(2), end=m.end(2),
                error_text="г", suggested_text="г.",
                type="punctuation", severity="warning", rule="Пунктуация",
                explanation="После сокращения «г.» (год) ставится точка."
            ))
            err_id += 1

        # 2d. Пропущена точка во вторых инициалах (М.Б Трофимов -> М.Б. Трофимов)
        for m in re.finditer(r'\b([А-ЯЁ]\.[А-ЯЁ])[ \t]+([А-ЯЁ][а-яё]{2,})', text):
            errors.append(ErrorItem(
                id=err_id, start=m.start(), end=m.end(),
                error_text=m.group(0), suggested_text=f"{m.group(1)}. {m.group(2)}",
                type="punctuation", severity="warning", rule="Пунктуация",
                explanation="После второго инициала необходима точка."
            ))
            err_id += 1

        # 3. Лишний пробел перед знаком препинания
        for m in re.finditer(r'([А-Яа-яЁё0-9]+)([ \t]+)([,;.!?])', text):
            errors.append(ErrorItem(
                id=err_id, start=m.start(), end=m.end(),
                error_text=m.group(0), suggested_text=f"{m.group(1)}{m.group(3)}",
                type="punctuation", severity="warning", rule="Пунктуация",
                explanation="Перед знаком препинания пробел не ставится."
            ))
            err_id += 1

        # 4. Пробел между числом/датой и «г.»
        for m in re.finditer(r'(\b\d{4}|\b\d{2}\.\d{2}\.\d{4})(г\.)', text):
            errors.append(ErrorItem(
                id=err_id, start=m.start(), end=m.end(),
                error_text=m.group(0), suggested_text=f"{m.group(1)} {m.group(2)}",
                type="punctuation", severity="warning", rule="Пунктуация",
                explanation="Между числом и «г.» нужен пробел."
            ))
            err_id += 1

        # 5. Пробел между инициалами и фамилией (С.М.Денисенко -> С.М. Денисенко)
        for m in re.finditer(r'([А-ЯЁ]\.[А-ЯЁ]\.)([А-ЯЁ][а-яё]{2,})', text):
            errors.append(ErrorItem(
                id=err_id, start=m.start(), end=m.end(),
                error_text=m.group(0), suggested_text=f"{m.group(1)} {m.group(2)}",
                type="punctuation", severity="warning", rule="Пунктуация",
                explanation="Инициалы пишутся с пробелом перед фамилией."
            ))
            err_id += 1

        # 6. Строчная буква после точки в конце предложения (исключаем сокращения тыс., млн., руб. и др.)
        for m in re.finditer(r'\b([а-яё]{3,})\.[ \t]+([а-яё][а-яё]+)', text):
            prev_word = m.group(1)
            next_word = m.group(2)
            if prev_word.lower() in NON_SENTENCE_END_ABBRS:
                continue
            errors.append(ErrorItem(
                id=err_id, start=m.start(2), end=m.end(2),
                error_text=next_word, suggested_text=next_word[0].upper() + next_word[1:],
                type="punctuation", severity="warning", rule="Пунктуация",
                explanation="Новое предложение должно начинаться с заглавной буквы."
            ))
            err_id += 1

        # 7. Пропущенная запятая перед придаточным и составными союзами
        sub_pattern = r'\b([а-яёА-ЯЁ]{2,})[ \t]+(' + '|'.join(SUBORDINATE_WORDS) + r'|однако|так как|а также|так и)\b'
        for m in re.finditer(sub_pattern, text):
            prev_w = m.group(1)
            if prev_w.lower() in ('и', 'или', 'а', 'но', 'да', 'то', 'все', 'всё', 'те', 'тех', 'тем', 'о', 'по', 'при', 'для', 'без', 'из', 'от', 'до', 'на', 'в', 'с', 'к'):
                continue
            errors.append(ErrorItem(
                id=err_id, start=m.start(1), end=m.end(1),
                error_text=prev_w, suggested_text=f"{prev_w},",
                type="punctuation", severity="warning", rule="Пунктуация",
                explanation="Перед придаточным предложением или союзом необходима запятая."
            ))
            err_id += 1

        # 8. Запятая перед «что» после глаголов сообщения
        for m in re.finditer(r'\b([А-Яа-яЁё]+)[ \t]+что\b', text):
            prev_w = m.group(1)
            if prev_w.lower() in PRE_CHTO_TRIGGERS:
                errors.append(ErrorItem(
                    id=err_id, start=m.start(1), end=m.end(1),
                    error_text=prev_w, suggested_text=f"{prev_w},",
                    type="punctuation", severity="warning", rule="Пунктуация",
                    explanation="Перед союзом «что» в сложноподчинённом предложении нужна запятая."
                ))
                err_id += 1

        # 9. Устойчивые орфографические и грамматические правила
        for pat, repl, rule_name, expl in self.phrase_rules:
            for m in pat.finditer(text):
                sug = repl(m) if callable(repl) else m.expand(repl)
                errors.append(ErrorItem(
                    id=err_id, start=m.start(), end=m.end(),
                    error_text=m.group(0), suggested_text=sug,
                    type="spelling" if rule_name == "Орфография" else "grammar",
                    severity="critical", rule=rule_name, explanation=expl
                ))
                err_id += 1

        # 10. Грамматика: «согласно» + дательный падеж (согласно технического задания -> техническому заданию)
        for m in re.finditer(r'\b([Сс]огласно)[ \t]+([а-яё]+)(?:[ \t]+([а-яё]+))?', text):
            w1 = m.group(2)
            parses1 = self.morph.parse(w1)
            # Если уже есть разбор в дательном падеже (например «графикам», «приказу»), не трогаем
            if any('datv' in p.tag for p in parses1):
                continue
            p1 = next((p for p in parses1 if 'gent' in p.tag), None)
            if p1:
                inf1 = p1.inflect({'datv'})
                if inf1:
                    sug_words = [inf1.word]
                    span_s, span_e = m.start(2), m.end(2)
                    err_txt = w1
                    if m.group(3) and 'ADJF' in p1.tag:
                        p2 = self.morph.parse(m.group(3))[0]
                        if 'gent' in p2.tag and 'NOUN' in p2.tag:
                            inf2 = p2.inflect({'datv'})
                            if inf2:
                                sug_words.append(inf2.word)
                                span_e = m.end(3)
                                err_txt = f"{w1} {m.group(3)}"
                    errors.append(ErrorItem(
                        id=err_id, start=span_s, end=span_e,
                        error_text=err_txt, suggested_text=' '.join(sug_words),
                        type="grammar", severity="critical", rule="Грамматика",
                        explanation="Предлог «согласно» требует дательного падежа (чему?)."
                    ))
                    err_id += 1

        # 11. Грамматика: согласование причастия после запятой (Отчёты, представленный -> представленные)
        for m in re.finditer(r'\b([А-Яа-яЁё]{3,}),[ \t]+((?:представленн|согласованн|утверждённ|утвержденн|подготовленн|направленн)[а-яё]+)\b', text):
            noun_w, part_w = m.group(1), m.group(2)
            n_parses = [p for p in self.morph.parse(noun_w) if 'NOUN' in p.tag and ('nomn' in p.tag or 'accs' in p.tag)]
            p_parses = [p for p in self.morph.parse(part_w) if 'PRTF' in p.tag]
            if not n_parses or not p_parses:
                continue
            p_best = p_parses[0]
            # Проверяем, есть ли хотя бы один совместимый разбор по роду/числу
            compatible = False
            for np in n_parses:
                if 'plur' in np.tag and 'plur' in p_best.tag:
                    compatible = True
                    break
                if 'sing' in np.tag and 'sing' in p_best.tag and np.tag.gender == p_best.tag.gender:
                    compatible = True
                    break
            if not compatible:
                np0 = n_parses[0]
                req = {np0.tag.case or 'nomn', np0.tag.number or 'sing'}
                if req and 'sing' in req and np0.tag.gender:
                    req.add(np0.tag.gender)
                inf = p_best.inflect(req)
                if inf and inf.word != part_w.lower():
                    errors.append(ErrorItem(
                        id=err_id, start=m.start(2), end=m.end(2),
                        error_text=part_w, suggested_text=inf.word,
                        type="grammar", severity="critical", rule="Грамматика",
                        explanation=f"Причастие должно согласовываться с существительным «{noun_w}» в роде и числе."
                    ))
                    err_id += 1

        # 11. Словарные опечатки (OOV / Spelling) через pymorphy3 + быстрый edit_distance_1
        for m in re.finditer(r'\b[А-Яа-яЁё]{4,}\b', text):
            s, e = m.start(), m.end()
            if skip_spans and any(max(s, ss) < min(e, se) for ss, se in skip_spans):
                continue

            word = m.group(0)
            if word.isupper():
                continue

            w_low = word.lower()
            if self._is_known_word(w_low):
                continue

            corr = self._fast_correction(w_low)
            if corr and corr != w_low:
                if word[0].isupper():
                    corr = corr[0].upper() + corr[1:]
                errors.append(ErrorItem(
                    id=err_id, start=s, end=e,
                    error_text=word, suggested_text=corr,
                    type="spelling", severity="critical", rule="Орфография",
                    explanation=f"Возможная опечатка в слове. Рекомендуется: «{corr}»"
                ))
                err_id += 1
            elif len(w_low) >= 6:
                # Даже если замена не нашлась в коротком словаре, слово точно вне словаря (OOV)
                errors.append(ErrorItem(
                    id=err_id, start=s, end=e,
                    error_text=word, suggested_text=word,
                    type="oov", severity="warning", rule="Вне словаря",
                    explanation="Слово не найдено в словаре — возможна опечатка."
                ))
                err_id += 1

        return errors
