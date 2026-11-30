import re
import json
from typing import Dict, List, Any

def parse_terms_py(filepath: str) -> Dict[str, List[str]]:
    """Парсит terms.py и возвращает категории названий."""
    with open(filepath, 'r', encoding='utf-8') as f:
        content = f.read()

    categories = {
        "departments": [],
        "services": [],
        "institutions": [],
        "abbreviations": [],
        "settlements": [],
        "cities": [],
        "regions": []
    }

    current_cat = None
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith('"""') or line.startswith('---'):
            continue
        if "Departments (Full Names)" in line:
            current_cat = "departments"
            continue
        elif "Services (Full Names)" in line:
            current_cat = "services"
            continue
        elif "Institutions & Autonomous Organizations" in line:
            current_cat = "institutions"
            continue
        elif "Official Abbreviations" in line:
            current_cat = "abbreviations"
            continue
        elif "Settlements" in line:
            current_cat = "settlements"
            continue
        elif "Cities" in line:
            current_cat = "cities"
            continue
        elif "Regions & Administrative Units" in line:
            current_cat = "regions"
            continue

        if current_cat:
            # Для сокращений и поселений они часто идут через запятую
            if current_cat in ("abbreviations", "settlements", "cities", "regions"):
                items = [item.strip() for item in line.split(',') if item.strip()]
                categories[current_cat].extend(items)
            else:
                categories[current_cat].append(line)

    return categories

def parse_fake_catalog_sql(filepath: str) -> Dict[str, Any]:
    """Парсит fake_reference_catalog.sql: ФИО, топонимы и организации."""
    with open(filepath, 'r', encoding='utf-8') as f:
        sql = f.read()

    fios = []
    toponyms = []
    organizations = []

    # 1. Извлечение ФИО (catalog_id = 1)
    # Пример: (1, 'Ветрин Артём Олегович', 'А.О. Ветрин', '{"fake": true, ...}'::jsonb, now())
    fio_matches = re.findall(r"\(1,\s*'([^']+)',\s*'([^']+)',\s*'(\{.*?\})'::jsonb", sql)
    for name, short_name, params_str in fio_matches:
        try:
            params = json.loads(params_str)
        except (json.JSONDecodeError, OSError):
            params = {}
        fios.append({
            "name": name,
            "short_name": short_name,
            "params": params
        })

    # 2. Извлечение топонимов (catalog_id = 2)
    # Пример: (2, 'Ханты-Мансийск', 'Ханты-Мансийск', '{"dataset": true, ...}'::jsonb, now())
    toponym_matches = re.findall(r"\(2,\s*'([^']+)',\s*'([^']+)',\s*'(\{.*?\})'::jsonb", sql)
    for name, short_name, params_str in toponym_matches:
        toponyms.append(name)

    # 3. Извлечение организаций
    # Пример: ('Департамент...', 'Депздрав Югры', 'ДЗ, Депздрав', 'Колосов Денис Игоревич', now(), now())
    org_matches = re.findall(r"\('([^']+)',\s*'([^']+)',\s*'([^']+)',\s*'([^']+)',\s*now\(\),\s*now\(\)\)", sql)
    for name, short_name, slang_name, manager in org_matches:
        organizations.append({
            "name": name,
            "short_name": short_name,
            "slang_name": [s.strip() for s in slang_name.split(',')],
            "manager": manager
        })

    return {
        "fios": fios,
        "toponyms": toponyms,
        "organizations": organizations
    }
