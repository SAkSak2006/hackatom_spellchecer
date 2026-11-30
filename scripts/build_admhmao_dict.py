#!/usr/bin/env python3
"""
Собирает полный актуальный справочник ХМАО – Югры с официального портала admhmao.ru:
  1. /phonebook/ — все исполнительные органы, подразделения и реальные ФИО сотрудников;
  2. /organy-vlasti/ispolnitelnye-organy/ — официальные полные и сокращённые наименования органов власти;
  3. /ob-okruge/munitsipalnye-obrazovaniya/ — все 22 муниципальных образования, их главы и населённые пункты.

Сохраняет результат в data/admhmao_dictionary.json для использования в RegionalMatcher.
"""
import html
import json
import os
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Set, Tuple

BASE_URL = "https://admhmao.ru"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.5",
}

# Слова, которые НЕ могут быть ФИО в телефонном справочнике
NON_FIO_KEYWORDS = (
    "приемн", "приёмн", "ваканс", "дежурн", "факс", "отдел", "управлен",
    "сектор", "кабинет", "секретариат", "горячая", "линия", "диспетчер",
    "канцеляр", "архив", "бухгалтер", "охрана", "пост", "пресс", "служб",
)

CYR_WORD_RE = re.compile(r"^[А-ЯЁ][а-яё-]+$")


def fetch_html(path_or_url: str, timeout: int = 20) -> str:
    url = path_or_url if path_or_url.startswith("http") else BASE_URL + path_or_url
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def html_to_lines(raw_html: str) -> List[str]:
    clean = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw_html, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", "\n", html.unescape(clean))
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines()]
    return [ln for ln in lines if ln]


def is_valid_fio(name: str) -> bool:
    if not name:
        return False
    low = name.lower()
    if any(kw in low for kw in NON_FIO_KEYWORDS):
        return False
    parts = name.split()
    if len(parts) != 3:
        return False
    # Проверяем, что все 3 слова — кириллические с заглавной буквы (допускается дефис)
    if not all(CYR_WORD_RE.match(p) for p in parts):
        return False
    # Отчество обычно оканчивается на -ич / -на / -оглы / -кызы
    if not (parts[2].endswith(("ич", "на", "оглы", "кызы")) or len(parts[2]) >= 5):
        return False
    return True


def to_short_fio(full_name: str) -> str:
    parts = full_name.split()
    if len(parts) == 3:
        return f"{parts[1][0]}.{parts[2][0]}. {parts[0]}"
    return full_name


def parse_phonebook() -> Tuple[List[Dict], List[Dict]]:
    """Парсит /phonebook/: возвращает (organizations, fios)."""
    raw = fetch_html("/phonebook/", timeout=30)
    m = re.search(r"new resultJs\((\[.*?\])\);", raw, re.S)
    if not m:
        raise RuntimeError("Не найден блок resultJs на странице /phonebook/")
    data = json.loads(m.group(1))

    orgs_map: Dict[str, Dict] = {}
    fios_map: Dict[str, Dict] = {}

    def walk(node: Dict, top_org: str):
        node_name = (node.get("NAME") or "").strip()
        if node_name and node_name == top_org:
            orgs_map.setdefault(node_name, {"name": node_name, "short_name": "", "slang_name": []})

        for el in (node.get("elements") or []):
            fio_raw = re.sub(r"\s+", " ", (el.get("name") or "")).strip()
            if is_valid_fio(fio_raw):
                prop = el.get("prop") or {}
                post = re.sub(r"\s+", " ", (prop.get("post") or "")).strip()
                fios_map.setdefault(
                    fio_raw,
                    {
                        "name": fio_raw,
                        "short_name": to_short_fio(fio_raw),
                        "department": top_org,
                        "post": post,
                    },
                )

        for sub in (node.get("subsections") or []):
            walk(sub, top_org)

    for top in data:
        top_name = re.sub(r"\s+", " ", (top.get("NAME") or "")).strip()
        if top_name:
            walk(top, top_name)

    return list(orgs_map.values()), list(fios_map.values())


def parse_executive_body_page(url_path: str) -> Dict:
    raw = fetch_html(url_path)
    lines = html_to_lines(raw)
    res = {"name": "", "short_name": "", "head": "", "post": ""}

    for i, ln in enumerate(lines):
        if ln == "Назад" and i + 1 < len(lines):
            res["name"] = lines[i + 1]
        elif ln == "Сокращенное наименование" and i + 1 < len(lines):
            cand = lines[i + 1]
            if not cand.startswith(("Сайт:", "Телефон", "Адрес", "http")):
                res["short_name"] = cand
        elif is_valid_fio(ln) and not res["head"]:
            res["head"] = ln
            if i + 1 < len(lines) and not lines[i + 1].startswith(("+", "http")):
                res["post"] = lines[i + 1]

    return res


def parse_executive_bodies() -> Tuple[List[Dict], List[Dict]]:
    raw = fetch_html("/organy-vlasti/ispolnitelnye-organy/")
    sub_links = sorted(
        set(re.findall(r'href="(/organy-vlasti/ispolnitelnye-organy/[^"#?]+/)"', raw))
    )
    orgs: List[Dict] = []
    fios: List[Dict] = []

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(parse_executive_body_page, lnk): lnk for lnk in sub_links}
        for fut in as_completed(futures):
            try:
                info = fut.result()
                if info["name"]:
                    orgs.append(
                        {
                            "name": info["name"],
                            "short_name": info["short_name"],
                            "slang_name": [],
                        }
                    )
                if info["head"]:
                    fios.append(
                        {
                            "name": info["head"],
                            "short_name": to_short_fio(info["head"]),
                            "department": info["name"],
                            "post": info["post"],
                        }
                    )
            except Exception as exc:
                print(f"Warning: failed {futures[fut]}: {exc}")

    return orgs, fios


def parse_municipality_page(url_path: str) -> Tuple[List[str], List[Dict], List[Dict]]:
    raw = fetch_html(url_path)
    lines = html_to_lines(raw)
    toponyms: List[str] = []
    fios: List[Dict] = []
    orgs: List[Dict] = []

    for i, ln in enumerate(lines):
        if is_valid_fio(ln):
            post = lines[i + 1] if i + 1 < len(lines) else ""
            if "Глава" in post or "глава" in post or "Председатель" in post:
                fios.append(
                    {
                        "name": ln,
                        "short_name": to_short_fio(ln),
                        "department": post,
                        "post": post,
                    }
                )
                m_head = re.match(r"Глава\s+(.+)", post)
                if m_head:
                    adm_target = m_head.group(1).strip()
                    orgs.append(
                        {
                            "name": f"Администрация {adm_target}",
                            "short_name": "",
                            "slang_name": [],
                        }
                    )
        # Населённые пункты на карте района: сп. Угут, гп. Лянтор и т.д.
        m = re.match(r"^(гп\.|сп\.|г\.п\.|с\.п\.)\s*(.+)$", ln)
        if m:
            prefix = m.group(1)
            place = m.group(2).strip()
            if place and len(place) > 2 and "," not in place:
                norm_prefix = {"гп.": "г.п.", "сп.": "с.п."}.get(prefix, prefix)
                toponyms.append(f"{norm_prefix} {place}")

    return toponyms, fios, orgs


def parse_municipalities() -> Tuple[List[str], List[Dict], List[Dict]]:
    raw = fetch_html("/ob-okruge/munitsipalnye-obrazovaniya/")
    sub_links = sorted(
        set(re.findall(r'href="(/ob-okruge/munitsipalnye-obrazovaniya/[^"#?]+/)"', raw))
    )
    all_tops: List[str] = []
    all_fios: List[Dict] = []
    all_orgs: List[Dict] = []

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(parse_municipality_page, lnk): lnk for lnk in sub_links}
        for fut in as_completed(futures):
            try:
                tops, fios, orgs = fut.result()
                all_tops.extend(tops)
                all_fios.extend(fios)
                all_orgs.extend(orgs)
            except Exception as exc:
                print(f"Warning: failed {futures[fut]}: {exc}")

    return all_tops, all_fios, all_orgs


def parse_other_authorities() -> Tuple[List[Dict], List[Dict]]:
    """Парсит Думу, Счётную палату, Избирательную комиссию и Судебные органы ХМАО."""
    pages = [
        ("/organy-vlasti/duma/", "Дума Ханты-Мансийского автономного округа – Югры", "Дума Югры"),
        ("/organy-vlasti/schetnaya-palata-hmao/", "Счётная палата Ханты-Мансийского автономного округа – Югры", "Счётная палата Югры"),
        ("/organy-vlasti/izbiratelnaya-komissiya/", "Избирательная комиссия Ханты-Мансийского автономного округа – Югры", "Избирком Югры"),
        ("/organy-vlasti/sudebnye-organy/sud/", "Суд Ханты-Мансийского автономного округа – Югры", "Суд ХМАО – Югры"),
        ("/organy-vlasti/sudebnye-organy/arbitrazhnyy-sud/", "Арбитражный суд Ханты-Мансийского автономного округа – Югры", "Арбитражный суд Югры"),
    ]
    orgs: List[Dict] = []
    fios: List[Dict] = []
    for path, org_name, short_name in pages:
        orgs.append({"name": org_name, "short_name": short_name, "slang_name": []})
        try:
            lines = html_to_lines(fetch_html(path))
            for i, ln in enumerate(lines):
                if is_valid_fio(ln):
                    post = lines[i + 1] if i + 1 < len(lines) else ""
                    fios.append({
                        "name": ln,
                        "short_name": to_short_fio(ln),
                        "department": org_name,
                        "post": post,
                    })
                    break
        except Exception:
            pass
    return orgs, fios


def main():
    print("1/4 Загрузка телефонного справочника admhmao.ru/phonebook/...")
    pb_orgs, pb_fios = parse_phonebook()
    print(f"    -> Органов: {len(pb_orgs)}, ФИО: {len(pb_fios)}")

    print("2/4 Загрузка страниц исполнительных органов...")
    ex_orgs, ex_fios = parse_executive_bodies()
    print(f"    -> Органов: {len(ex_orgs)}, руководителей: {len(ex_fios)}")

    print("3/4 Загрузка 22 муниципальных образований...")
    mun_tops, mun_fios, mun_orgs = parse_municipalities()
    print(f"    -> Топонимов: {len(mun_tops)}, глав МО: {len(mun_fios)}, администраций: {len(mun_orgs)}")

    print("4/4 Загрузка Думы, Счётной палаты, Избиркома и судов...")
    oth_orgs, oth_fios = parse_other_authorities()
    print(f"    -> Органов: {len(oth_orgs)}, руководителей: {len(oth_fios)}")

    # Объединяем и дедуплицируем
    orgs_by_key: Dict[str, Dict] = {}
    for o in pb_orgs + ex_orgs + mun_orgs + oth_orgs:
        key = re.sub(r"\s+[-–]\s+", " – ", o["name"]).strip()
        if key not in orgs_by_key:
            orgs_by_key[key] = {
                "name": key,
                "short_name": o.get("short_name") or "",
                "slang_name": o.get("slang_name") or [],
            }
        elif o.get("short_name") and not orgs_by_key[key]["short_name"]:
            orgs_by_key[key]["short_name"] = o["short_name"]

    fios_by_name: Dict[str, Dict] = {}
    for f in pb_fios + ex_fios + mun_fios + oth_fios:
        if f["name"] not in fios_by_name:
            fios_by_name[f["name"]] = f

    toponyms = sorted(set(mun_tops))

    out = {
        "source": "https://admhmao.ru",
        "toponyms": toponyms,
        "fios": sorted(fios_by_name.values(), key=lambda x: x["name"]),
        "organizations": sorted(orgs_by_key.values(), key=lambda x: x["name"]),
    }

    out_path = os.path.join(os.path.dirname(__file__), "..", "data", "admhmao_dictionary.json")
    out_path = os.path.abspath(out_path)
    with open(out_path, "w", encoding="utf-8") as fp:
        json.dump(out, fp, ensure_ascii=False, indent=2)

    print(
        f"Готово! Сохранено в {out_path}:\n"
        f"  Топонимы: {len(out['toponyms'])}\n"
        f"  ФИО: {len(out['fios'])}\n"
        f"  Организации: {len(out['organizations'])}"
    )


if __name__ == "__main__":
    main()
