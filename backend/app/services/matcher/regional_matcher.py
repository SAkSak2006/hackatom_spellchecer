import re
import os
import json
from typing import List, Dict, Set, Tuple
from rapidfuzz import fuzz, process
import pymorphy3
from backend.app.models.schemas import ErrorItem
from backend.app.services.matcher.loader import parse_terms_py, parse_fake_catalog_sql
from backend.app.paths import data_path

CASES = ('nomn', 'gent', 'datv', 'accs', 'ablt', 'loct')

COMMON_ADJECTIVES = {
    'горный', 'лесной', 'советский', 'мирный', 'добрый', 'светлый', 'дальний', 'высокий',
    'октябрьский', 'комсомольский', 'пионерский', 'юбилейный', 'солнечный', 'песчаный',
    'сибирский', 'заречный', 'андрей', 'елизаров'
}


def _best_match_preserving_case(span_text: str, candidates: List[str], min_score: float = 82.0) -> Tuple[str, float]:
    """
    Выбирает лучшего кандидата, учитывая совпадение падежного окончания
    и бесдефисное совпадение (чтобы «Хантымансийск» -> «Ханты-Мансийск», «Пытьях» -> «Пыть-Ях»).
    """
    # 1. Приоритет: точное совпадение без дефисов/регистра (например «Пытьях» == «Пыть-Ях»)
    norm_span = span_text.lower().replace('-', '').replace(' ', '')
    for cand in candidates:
        if cand.lower().replace('-', '').replace(' ', '') == norm_span:
            return cand, 98.0

    top = process.extract(span_text, candidates, scorer=fuzz.ratio, limit=8)
    if not top:
        return "", 0.0

    best_name, best_base_score, _ = top[0]
    if best_base_score < min_score:
        return "", 0.0

    span_words = span_text.split()
    span_tail = span_words[-1][-2:].lower() if span_words else ""

    scored = []
    for name, base_score, _ in top:
        if base_score < min_score:
            continue
        name_words = name.split()
        name_tail = name_words[-1][-2:].lower() if name_words else ""
        bonus = 3.0 if (span_tail and name_tail == span_tail) else 0.0
        scored.append((base_score + bonus, base_score, name))

    if not scored:
        return "", 0.0
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored[0][2], scored[0][1]


class RegionalMatcher:
    def __init__(
        self,
        terms_path: str | None = None,
        catalog_path: str | None = None,
        custom_path: str | None = None,
        admhmao_path: str | None = None,
    ):
        terms_path = terms_path or str(data_path("terms.py"))
        catalog_path = catalog_path or str(data_path("fake_reference_catalog.sql"))
        custom_path = custom_path or str(data_path("custom_dictionary.json"))
        admhmao_path = admhmao_path or str(data_path("admhmao_dictionary.json"))
        self.terms = parse_terms_py(terms_path)
        self.catalog = parse_fake_catalog_sql(catalog_path)
        self.custom_path = custom_path
        self.admhmao_path = admhmao_path
        self.custom_data = self._load_json_dict(self.custom_path)
        self.admhmao_data = self._load_json_dict(self.admhmao_path)
        self.morph = pymorphy3.MorphAnalyzer()
        self._build_indices()

    def _load_json_dict(self, path: str) -> Dict[str, List]:
        if os.path.exists(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        return data
            except Exception:
                pass
        return {"toponyms": [], "fios": [], "organizations": [], "words": []}

    def _inflect_word_with_agreement(self, w: str, case: str, is_plural_phrase: bool = False) -> str:
        if case == 'nomn':
            return w
        w_low = w.lower()
        # Детерминированные правила для частых топонимических окончаний
        if w_low.endswith('ы') and is_plural_phrase:
            stem = w[:-1]
            map_pl = {'gent': '', 'datv': 'ам', 'accs': 'ы', 'ablt': 'ами', 'loct': 'ах'}
            return stem + map_pl.get(case, 'ы')
        if w_low in ('атлым', 'салым', 'казым', 'игрим', 'сорум', 'сургут', 'нефтеюганск', 'нижневартовск', 'ханты-мансийск'):
            map_m = {'gent': 'а', 'datv': 'у', 'accs': '', 'ablt': 'ом', 'loct': 'е'}
            return w + map_m.get(case, '')

        parses = self.morph.parse(w)
        # Если фраза во мн. числе (Верхние Нарыкары), берём разбор с plur
        chosen = parses[0]
        if is_plural_phrase:
            chosen = next((p for p in parses if 'plur' in p.tag), parses[0])
        elif w_low == 'большой':
            chosen = next((p for p in parses if 'masc' in p.tag and 'sing' in p.tag), parses[0])
        else:
            chosen = next((p for p in parses if p.is_known), parses[0])

        req = {case}
        if is_plural_phrase:
            req.add('plur')
        elif chosen.tag.gender:
            req.add(chosen.tag.gender)
            req.add('sing')

        inf = chosen.inflect(req) or chosen.inflect({case})
        if inf:
            return inf.word.capitalize() if w[0].isupper() else inf.word
        return w

    def _inflect_phrase(self, phrase: str, case: str) -> str:
        """Склоняет фразу (топоним или часть организации) в указанный падеж."""
        if case == 'nomn':
            return phrase
        words = phrase.split()
        is_plur = len(words) >= 2 and words[0].lower().endswith(('ие', 'ые')) and words[-1].lower().endswith(('ы', 'и'))
        res = []
        for w in words:
            if w in ('–', '-', 'и', 'в', 'по', 'на', 'с', 'о', 'Югры', 'Югра') or len(w) <= 2:
                if w == 'Югра' and case in ('gent', 'datv', 'accs', 'ablt', 'loct'):
                    ymap = {'gent': 'Югры', 'datv': 'Югре', 'accs': 'Югру', 'ablt': 'Югрой', 'loct': 'Югре'}
                    res.append(ymap[case])
                else:
                    res.append(w)
                continue
            if w.startswith('«') or w.endswith('»') or w.isupper():
                res.append(w)
                continue
            if '-' in w:
                parts = w.split('-')
                last_p = parts[-1]
                new_last = self._inflect_word_with_agreement(last_p, case, is_plural_phrase=False)
                res.append('-'.join(parts[:-1] + [new_last]))
                continue
            res.append(self._inflect_word_with_agreement(w, case, is_plural_phrase=is_plur))
        return ' '.join(res)

    def _inflect_surname(self, surname: str, is_female: bool, case: str) -> str:
        """Детерминированное склонение русских и региональных фамилий по правилам."""
        if case == 'nomn':
            return surname

        s_low = surname.lower()
        if s_low.endswith(('ых', 'их', 'енко', 'ко')):
            return surname

        if '-' in surname:
            parts = surname.split('-')
            first_inf = self._inflect_surname(parts[0], is_female, case)
            return f"{first_inf}-{'-'.join(parts[1:])}"

        ends_consonant = s_low[-1] not in 'аяоеёиыуюэьй'
        if is_female and ends_consonant:
            return surname

        # Женские на -ова, -ева, -ёва, -ина, -ына
        if is_female and s_low.endswith(('ова', 'ева', 'ёва', 'ина', 'ына')):
            stem = surname[:-1]
            fmap = {'gent': 'ой', 'datv': 'ой', 'accs': 'у', 'ablt': 'ой', 'loct': 'ой'}
            return stem + fmap[case]

        # Женские на -ская, -цкая, -ая
        if is_female and s_low.endswith(('ская', 'цкая', 'ая')):
            stem = surname[:-2]
            fmap = {'gent': 'ой', 'datv': 'ой', 'accs': 'ую', 'ablt': 'ой', 'loct': 'ой'}
            return stem + fmap[case]

        # Мужские на -ов, -ев, -ёв, -ин, -ын
        if not is_female and s_low.endswith(('ов', 'ев', 'ёв', 'ин', 'ын')):
            mmap = {'gent': 'а', 'datv': 'у', 'accs': 'а', 'ablt': 'ым', 'loct': 'е'}
            return surname + mmap[case]

        # Мужские на -ский, -цкий, -ий
        if not is_female and s_low.endswith(('ский', 'цкий')):
            stem = surname[:-2]
            mmap = {'gent': 'ого', 'datv': 'ому', 'accs': 'ого', 'ablt': 'им', 'loct': 'ом'}
            return stem + mmap[case]

        # Мужские на -ой (Бережной, Лесной)
        if not is_female and s_low.endswith('ой'):
            stem = surname[:-2]
            mmap = {'gent': 'ого', 'datv': 'ому', 'accs': 'ого', 'ablt': 'ым', 'loct': 'ом'}
            return stem + mmap[case]

        # Мужские на -а (Сорока)
        if not is_female and s_low.endswith('а'):
            stem = surname[:-1]
            mmap = {'gent': 'и', 'datv': 'е', 'accs': 'у', 'ablt': 'ой', 'loct': 'е'}
            return stem + mmap[case]

        # Остальные мужские на согласную (Гайдук, Мартынюк, Шульц)
        if not is_female and ends_consonant:
            mmap = {'gent': 'а', 'datv': 'у', 'accs': 'а', 'ablt': 'ом', 'loct': 'е'}
            return surname + mmap[case]

        return surname

    def _inflect_fio(self, surname: str, first_name: str, patr: str, case: str) -> Tuple[str, str, str]:
        if case == 'nomn':
            return surname, first_name, patr

        f_parses = self.morph.parse(first_name)
        f_best = next((p for p in f_parses if 'Name' in p.tag), f_parses[0])
        is_female = ('femn' in f_best.tag) and ('masc' not in f_best.tag)

        f_best = next((p for p in f_parses if 'Name' in p.tag), f_parses[0])
        p_parses = self.morph.parse(patr)
        p_best = next((p for p in p_parses if 'Patr' in p.tag), p_parses[0])

        f_inf = f_best.inflect({case})
        p_inf = p_best.inflect({case})
        new_first = f_inf.word.capitalize() if f_inf else first_name
        new_patr = p_inf.word.capitalize() if p_inf else patr
        new_surname = self._inflect_surname(surname, is_female, case)
        return new_surname, new_first, new_patr

    def _build_indices(self):
        # 1. Топонимы
        raw_toponyms = set()
        raw_toponyms.update(self.terms.get("settlements", []))
        raw_toponyms.update(self.terms.get("cities", []))
        raw_toponyms.update(self.terms.get("regions", []))
        raw_toponyms.update(self.catalog.get("toponyms", []))
        raw_toponyms.update(self.admhmao_data.get("toponyms", []))
        raw_toponyms.update(self.custom_data.get("toponyms", []))

        self.exact_toponym_set: Set[str] = set()
        self.toponym_by_word_count: Dict[int, Set[str]] = {}

        for t in raw_toponyms:
            clean = re.sub(r'^(г\.п\.|с\.п\.|п\.г\.т\.|г\.|с\.|д\.|п\.)\s*', '', t).strip()
            if len(clean) <= 2:
                continue
            for c in CASES:
                form = self._inflect_phrase(clean, c)
                self.exact_toponym_set.add(form)
                wc = len(form.split())
                self.toponym_by_word_count.setdefault(wc, set()).add(form)

        # Включаем множественное число для районов (например: «в Октябрьском и Кондинском районах»)
        for t in list(raw_toponyms):
            if t.endswith('район'):
                for pl_end in ('районы', 'районов', 'районам', 'районами', 'районах'):
                    self.exact_toponym_set.add(t[:-5] + pl_end)
                    # Также добавляем только прилагательное + районах для конструкций вида «Октябрьском и Кондинском районах»
                    adj = t.split()[0]
                    for adj_pl in (adj, self._inflect_word_with_agreement(adj, 'loct'), self._inflect_word_with_agreement(adj, 'gent'), self._inflect_word_with_agreement(adj, 'datv'), self._inflect_word_with_agreement(adj, 'ablt')):
                        self.exact_toponym_set.add(f"{adj_pl} {pl_end}")

        self.toponym_lists: Dict[int, List[str]] = {
            wc: list(forms) for wc, forms in self.toponym_by_word_count.items()
        }

        # 2. ФИО (полные и краткие во всех падежах)
        self.exact_fio_set: Set[str] = set()
        self.full_fio_forms: Set[str] = set()
        self.short_fio_forms: Set[str] = set()

        all_fios = list(self.catalog.get("fios", []))
        seen_fio_names = {f["name"] for f in all_fios if isinstance(f, dict) and "name" in f}
        for adm_fio in self.admhmao_data.get("fios", []):
            if isinstance(adm_fio, dict) and adm_fio.get("name") and adm_fio["name"] not in seen_fio_names:
                all_fios.append(adm_fio)
                seen_fio_names.add(adm_fio["name"])
        for custom_fio in self.custom_data.get("fios", []):
            if custom_fio not in seen_fio_names:
                all_fios.append({"name": custom_fio, "short_name": custom_fio})
                seen_fio_names.add(custom_fio)

        for fio in all_fios:
            name = fio["name"]
            parts = name.split()
            if len(parts) != 3:
                continue
            surname, first_name, patr = parts
            f_p = self.morph.parse(first_name)
            f_b = next((p for p in f_p if 'Name' in p.tag), f_p[0])
            is_female = ('femn' in f_b.tag) and ('masc' not in f_b.tag)
            initials = f"{first_name[0]}.{patr[0]}."

            for c in CASES:
                s_c, f_c, p_c = self._inflect_fio(surname, first_name, patr, c)
                full_c = f"{s_c} {f_c} {p_c}"
                self.exact_fio_set.add(full_c)
                self.full_fio_forms.add(full_c)

                sur_only = self._inflect_surname(surname, is_female, c)
                sh1 = f"{initials} {sur_only}"
                sh2 = f"{sur_only} {initials}"
                self.exact_fio_set.add(sh1)
                self.exact_fio_set.add(sh2)
                self.short_fio_forms.add(sh1)
                self.short_fio_forms.add(sh2)

        self.full_fio_list = list(self.full_fio_forms)
        self.short_fio_list = list(self.short_fio_forms)

        # 3. Организации (полные, краткие и сленг-названия)
        self.exact_org_set: Set[str] = set()
        self.org_by_word_count: Dict[int, Set[str]] = {}
        self.org_first_words: Set[str] = set()

        all_org_names = set()
        for org in list(self.catalog.get("organizations", [])) + list(self.admhmao_data.get("organizations", [])):
            all_org_names.add(org["name"])
            if org.get("short_name"):
                all_org_names.add(org["short_name"])
            for sl in org.get("slang_name", []):
                if sl:
                    all_org_names.add(sl)
        for dep in self.terms.get("departments", []):
            all_org_names.add(dep)
        for srv in self.terms.get("services", []):
            all_org_names.add(srv)
        for inst in self.terms.get("institutions", []):
            all_org_names.add(inst)
        for custom_org in self.custom_data.get("organizations", []):
            all_org_names.add(custom_org)

        for org_name in all_org_names:
            words = org_name.split()
            if len(words) < 2:
                self.exact_org_set.add(org_name)
                continue

            # Определяем длину склоняемой головной части (1 или 2 слова)
            head_len = 1
            if words[0].lower() in ('автономное', 'автономная', 'бюджетное', 'казённое', 'муниципальное', 'ветеринарная', 'региональная', 'окружная', 'городская'):
                if len(words) >= 2 and words[1].lower() in ('учреждение', 'некоммерческая', 'служба', 'больница', 'дума'):
                    head_len = 2
            if words[0].lower() in ('югорский', 'автономной') and len(words) >= 3 and words[1].lower() == 'государственный':
                head_len = 3
            if len(words) >= 3 and words[0].lower() == 'автономная' and words[1].lower() == 'некоммерческая':
                head_len = 3

            head = ' '.join(words[:head_len])
            tail = ' '.join(words[head_len:])

            for c in CASES:
                head_c = self._inflect_phrase(head, c)
                full_c = f"{head_c} {tail}".strip()
                self.exact_org_set.add(full_c)
                wc = len(full_c.split())
                self.org_by_word_count.setdefault(wc, set()).add(full_c)
                self.org_first_words.add(head_c.split()[0])

        self.org_lists: Dict[int, List[str]] = {
            wc: list(forms) for wc, forms in self.org_by_word_count.items()
        }
        self.org_first_word_list = list(self.org_first_words)

    def check_text(self, text: str) -> List[ErrorItem]:
        errors: List[ErrorItem] = []
        err_id = 1

        tokens = []
        for m in re.finditer(r'[А-ЯЁ]\.[А-ЯЁ]\.|[А-Яа-яA-Za-z0-9Ёё«»-]+|–', text):
            tokens.append((m.group(), m.start(), m.end()))

        n_tokens = len(tokens)
        occupied_spans: List[Tuple[int, int]] = []

        def is_occupied(s: int, e: int) -> bool:
            if '\n' in text[s:e]:
                return True
            return any(max(s, os) < min(e, oe) for os, oe in occupied_spans)

        # --- 1. Организации ---
        sorted_org_wcs = sorted(self.org_lists.keys(), reverse=True)
        for i in range(n_tokens):
            tok_text = tokens[i][0]
            if not tok_text[0].isupper() or tok_text.lower().startswith('прокурор'):
                continue
            first_match = process.extractOne(tok_text, self.org_first_word_list, scorer=fuzz.ratio)
            if not first_match or first_match[1] < 75:
                continue

            for wc in sorted_org_wcs:
                if i + wc > n_tokens:
                    continue
                window = tokens[i:i + wc]
                start_c = window[0][1]
                end_c = window[-1][2]
                if is_occupied(start_c, end_c):
                    continue

                span_text = text[start_c:end_c]
                if span_text.endswith(('–', '-', ' на', ' в', ' по')):
                    continue
                if span_text in self.exact_org_set:
                    occupied_spans.append((start_c, end_c))
                    break

                match_name, score = _best_match_preserving_case(span_text, self.org_lists[wc], min_score=87.0)
                if match_name and score < 99.8 and abs(len(span_text) - len(match_name)) <= 3:
                    # 1. Если есть кавычки «...», названия внутри кавычек должны совпадать (>= 82%)
                    q_span = re.search(r'«([^»]+)»', span_text)
                    q_match = re.search(r'«([^»]+)»', match_name)
                    if q_span and q_match and fuzz.ratio(q_span.group(1).lower(), q_match.group(1).lower()) < 82:
                        continue
                    # 2. Каждое различающееся слово (длиной >= 4) должно быть похоже (>= 65%), чтобы не путать Кондинского/Сургутского, тарифам/контроля
                    sw = span_text.split()
                    mw = match_name.split()
                    if len(sw) == len(mw):
                        if any(
                            len(a) >= 4 and len(b) >= 4 and a.lower() != b.lower() and fuzz.ratio(a.lower(), b.lower()) < 65
                            for a, b in zip(sw, mw)
                        ):
                            continue
                    else:
                        if abs(len(sw) - len(mw)) > 1 or fuzz.ratio(' '.join(sw[-2:]).lower(), ' '.join(mw[-2:]).lower()) < 75:
                            continue
                    errors.append(ErrorItem(
                        id=err_id,
                        start=start_c,
                        end=end_c,
                        error_text=span_text,
                        suggested_text=match_name,
                        type="reference_org",
                        severity="critical",
                        rule="Справочник: организация",
                        explanation=f"Опечатка в наименовании организации. Рекомендуется: «{match_name}»"
                    ))
                    err_id += 1
                    occupied_spans.append((start_c, end_c))
                    break

        # --- 2. ФИО (полные и краткие) ---
        for n, candidates in ((3, self.full_fio_list), (2, self.short_fio_list)):
            for i in range(n_tokens - n + 1):
                window = tokens[i:i + n]
                if not all(t[0][0].isupper() for t in window):
                    continue

                start_c = window[0][1]
                end_c = window[-1][2]
                if is_occupied(start_c, end_c):
                    continue

                span_text = text[start_c:end_c]
                if span_text in self.exact_fio_set:
                    occupied_spans.append((start_c, end_c))
                    continue

                if n == 2 and '.' not in span_text:
                    continue

                match_name, score = _best_match_preserving_case(span_text, candidates, min_score=84.0)
                if match_name and score < 99.8 and abs(len(span_text) - len(match_name)) <= 2:
                    if n == 2:
                        src_init = next((t[0] for t in window if '.' in t[0]), '')
                        tgt_init = next((p for p in match_name.split() if '.' in p), '')
                        if src_init != tgt_init:
                            continue

                    errors.append(ErrorItem(
                        id=err_id,
                        start=start_c,
                        end=end_c,
                        error_text=span_text,
                        suggested_text=match_name,
                        type="reference_fio",
                        severity="critical",
                        rule="Справочник: ФИО",
                        explanation=f"Опечатка в ФИО. Согласно справочнику: «{match_name}»"
                    ))
                    err_id += 1
                    occupied_spans.append((start_c, end_c))

        # --- 3. Топонимы ---
        sorted_top_wcs = sorted((wc for wc in self.toponym_lists.keys() if wc <= 6), reverse=True)
        for wc in sorted_top_wcs:
            candidates = self.toponym_lists[wc]
            for i in range(n_tokens - wc + 1):
                window = tokens[i:i + wc]
                if not window[0][0][0].isupper():
                    continue

                start_c = window[0][1]
                end_c = window[-1][2]
                if is_occupied(start_c, end_c):
                    continue

                span_text = text[start_c:end_c]
                if span_text in self.exact_toponym_set:
                    occupied_spans.append((start_c, end_c))
                    continue

                if wc == 1 and span_text.lower() in COMMON_ADJECTIVES:
                    continue

                match_name, score = _best_match_preserving_case(span_text, candidates, min_score=82.0)
                if match_name and score < 99.8 and abs(len(span_text) - len(match_name)) <= 2:
                    if span_text[0] == match_name[0]:
                        errors.append(ErrorItem(
                            id=err_id,
                            start=start_c,
                            end=end_c,
                            error_text=span_text,
                            suggested_text=match_name,
                            type="reference_toponym",
                            severity="critical",
                            rule="Справочник: топоним",
                            explanation=f"Опечатка в названии населённого пункта/региона. Рекомендуется: «{match_name}»"
                        ))
                        err_id += 1
                        occupied_spans.append((start_c, end_c))

        return sorted(errors, key=lambda x: x.start)
