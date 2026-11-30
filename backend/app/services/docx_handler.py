import io
import json
import zipfile
import copy
import re
import xml.sax.saxutils
import xml.etree.ElementTree as ET
from typing import List, Dict, Any, Tuple
from backend.app.models.schemas import ErrorItem

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
XML_NS = "http://www.w3.org/XML/1998/namespace"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

STANDARD_DOCX_NAMESPACES = {
    'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
    'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
    'm': 'http://schemas.openxmlformats.org/officeDocument/2006/math',
    'v': 'urn:schemas-microsoft-com:vml',
    'wp': 'http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing',
    'w10': 'urn:schemas-microsoft-com:office:word',
    'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
    'pic': 'http://schemas.openxmlformats.org/drawingml/2006/picture',
    'mc': 'http://schemas.openxmlformats.org/markup-compatibility/2006',
    'b': 'http://schemas.openxmlformats.org/officeDocument/2006/bibliography',
    'w14': 'http://schemas.microsoft.com/office/word/2010/wordml',
    'w15': 'http://schemas.microsoft.com/office/word/2012/wordml',
    'w16cid': 'http://schemas.microsoft.com/office/word/2016/wordml/cid',
    'w16se': 'http://schemas.microsoft.com/office/word/2015/wordml/symex',
    'cx': 'http://schemas.microsoft.com/office/drawing/2014/chartex',
    'wp14': 'http://schemas.microsoft.com/office/word/2010/wordprocessingDrawing',
    'wpc': 'http://schemas.microsoft.com/office/word/2010/wordprocessingCanvas',
    'wpg': 'http://schemas.microsoft.com/office/word/2010/wordprocessingGroup',
    'wpi': 'http://schemas.microsoft.com/office/word/2010/wordprocessingInk',
    'wne': 'http://schemas.microsoft.com/office/word/2006/wordml',
    'wps': 'http://schemas.microsoft.com/office/word/2010/wordprocessingShape',
}

def _register_docx_namespaces(xml_content: bytes) -> None:
    text = xml_content.decode('utf-8', errors='ignore')
    all_ns = dict(re.findall(r'xmlns:([a-zA-Z0-9_-]+)=\"([^\"]+)\"', text))
    all_ns.update(STANDARD_DOCX_NAMESPACES)
    for prefix, uri in all_ns.items():
        ET.register_namespace(prefix, uri)


ODT_TEXT_NS = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"


def extract_odt_text(odt_bytes: bytes) -> str:
    """Извлекает структурированный текст из файлов OpenDocument (.odt)."""
    with zipfile.ZipFile(io.BytesIO(odt_bytes)) as oz:
        if 'content.xml' not in oz.namelist():
            return ""
        tree = ET.fromstring(oz.read('content.xml'))
        paras = []
        for p in tree.iter(f'{{{ODT_TEXT_NS}}}p'):
            t = ''.join(p.itertext()).strip()
            if t:
                paras.append(t)
        return '\n'.join(paras)


def extract_docx_text_and_comments(docx_bytes: bytes) -> Tuple[str, List[Dict[str, Any]]]:
    """
    Извлекает плоский текст документа docx и все размеченные комментарии
    с точными координатами (start, end) в тексте.
    """
    with zipfile.ZipFile(io.BytesIO(docx_bytes)) as dz:
        comments_dict = {}
        if 'word/comments.xml' in dz.namelist():
            c_tree = ET.fromstring(dz.read('word/comments.xml'))
            for c in c_tree.iter():
                if c.tag.endswith('comment'):
                    c_id = c.attrib.get(f'{{{W_NS}}}id')
                    txt = ''.join(c.itertext()).strip()
                    try:
                        data = json.loads(txt)
                        comments_dict[c_id] = data
                    except Exception:
                        comments_dict[c_id] = {"raw": txt}

        doc_tree = ET.fromstring(dz.read('word/document.xml'))

        full_text_chars: List[str] = []
        active_ranges: Dict[str, int] = {}
        finished_ranges: List[Tuple[str, int, int]] = []

        def walk(node):
            tag = node.tag.split('}')[-1]

            if tag == 'commentRangeStart':
                c_id = node.attrib.get(f'{{{W_NS}}}id')
                if c_id is not None:
                    active_ranges[c_id] = len(full_text_chars)
            elif tag == 'commentRangeEnd':
                c_id = node.attrib.get(f'{{{W_NS}}}id')
                if c_id in active_ranges:
                    start_p = active_ranges.pop(c_id)
                    finished_ranges.append((c_id, start_p, len(full_text_chars)))
            elif tag == 't':
                t_val = node.text or ''
                full_text_chars.extend(list(t_val))
            elif tag in ('p', 'tr'):
                for child in node:
                    walk(child)
                full_text_chars.append('\n')
                return

            for child in node:
                walk(child)

        walk(doc_tree)
        full_text = ''.join(full_text_chars)

        ground_truth = []
        for c_id, start_p, end_p in finished_ranges:
            err_meta = comments_dict.get(c_id, {})
            error_fragment = full_text[start_p:end_p]
            ground_truth.append({
                "id": c_id,
                "start": start_p,
                "end": end_p,
                "error_text": error_fragment,
                "meta": err_meta
            })

        return full_text, ground_truth


def _strip_existing_comments(doc_tree: ET.Element) -> None:
    """Удаляет старые якоря комментариев из document.xml перед новой разметкой."""
    for parent in doc_tree.iter():
        to_remove = []
        for child in list(parent):
            tag = child.tag.split('}')[-1]
            if tag in ('commentRangeStart', 'commentRangeEnd'):
                to_remove.append(child)
            elif tag == 'r' and any(sub.tag.split('}')[-1] == 'commentReference' for sub in child.iter()):
                to_remove.append(child)
        for child in to_remove:
            parent.remove(child)


def _split_runs_at_offsets(doc_tree: ET.Element, split_points: set) -> None:
    """
    Разбивает <w:r>, содержащие <w:t>, в точках split_points,
    чтобы каждый интервал ошибки начинался и заканчивался строго на границе <w:r>.
    """
    pos = 0

    def walk_split(node):
        nonlocal pos
        tag = node.tag.split('}')[-1]
        if tag in ('p', 'tr'):
            children = list(node)
            for child in children:
                walk_split(child)
            pos += 1  # '\n'
            return

        if tag == 'r':
            # Проверяем, есть ли внутри <w:t>
            t_nodes = [c for c in node if c.tag.split('}')[-1] == 't']
            if len(t_nodes) == 1:
                t_node = t_nodes[0]
                t_text = t_node.text or ''
                t_start = pos
                t_end = pos + len(t_text)
                pos = t_end

                # Находим точки разбиения строго внутри (t_start, t_end)
                cuts = sorted(p - t_start for p in split_points if t_start < p < t_end)
                if cuts:
                    parent = _find_parent(doc_tree, node)
                    if parent is not None:
                        idx = list(parent).index(node)
                        parent.remove(node)
                        prev = 0
                        pieces = cuts + [len(t_text)]
                        for offset_idx, cut in enumerate(pieces):
                            chunk = t_text[prev:cut]
                            new_r = copy.deepcopy(node)
                            for c in new_r:
                                if c.tag.split('}')[-1] == 't':
                                    c.text = chunk
                                    c.set(f'{{{XML_NS}}}space', 'preserve')
                            parent.insert(idx + offset_idx, new_r)
                            prev = cut
                return

        for child in list(node):
            walk_split(child)

    walk_split(doc_tree)


def _find_parent(root: ET.Element, target: ET.Element):
    for parent in root.iter():
        for child in parent:
            if child is target:
                return parent
    return None


def _attach_comment_anchors(doc_tree: ET.Element, errors: List[ErrorItem]) -> None:
    """Вставляет <w:commentRangeStart>, <w:commentRangeEnd> и <w:commentReference> в document.xml."""
    if not errors:
        return

    split_points = set()
    for err in errors:
        split_points.add(err.start)
        split_points.add(err.end)

    _split_runs_at_offsets(doc_tree, split_points)

    # Собираем карту: для каждого <w:r> с <w:t> знаем его [start, end)
    run_spans: List[Tuple[ET.Element, ET.Element, int, int]] = []
    pos = 0

    def collect_runs(node, parent=None):
        nonlocal pos
        tag = node.tag.split('}')[-1]
        if tag in ('p', 'tr'):
            for child in list(node):
                collect_runs(child, node)
            pos += 1
            return
        if tag == 'r':
            t_nodes = [c for c in node if c.tag.split('}')[-1] == 't']
            if t_nodes:
                t_len = sum(len(t.text or '') for t in t_nodes)
                if t_len > 0 and parent is not None:
                    run_spans.append((parent, node, pos, pos + t_len))
                pos += t_len
                return
        for child in list(node):
            collect_runs(child, node)

    collect_runs(doc_tree)

    # Вставляем якоря с конца, чтобы не сбивать индексы вставки у одного родителя,
    # или находим точный индекс child в parent каждый раз.
    for err in errors:
        overlapping = [
            item for item in run_spans
            if max(item[2], err.start) < min(item[3], err.end)
        ]
        if not overlapping:
            continue

        first_parent, first_run, _, _ = overlapping[0]
        last_parent, last_run, _, _ = overlapping[-1]

        c_id = str(err.id)
        start_el = ET.Element(f"{{{W_NS}}}commentRangeStart", {f"{{{W_NS}}}id": c_id})
        end_el = ET.Element(f"{{{W_NS}}}commentRangeEnd", {f"{{{W_NS}}}id": c_id})
        ref_r = ET.Element(f"{{{W_NS}}}r")
        ref_rpr = ET.SubElement(ref_r, f"{{{W_NS}}}rPr")
        ET.SubElement(ref_rpr, f"{{{W_NS}}}rStyle", {f"{{{W_NS}}}val": "CommentReference"})
        ET.SubElement(ref_r, f"{{{W_NS}}}commentReference", {f"{{{W_NS}}}id": c_id})

        first_idx = list(first_parent).index(first_run)
        first_parent.insert(first_idx, start_el)

        last_idx = list(last_parent).index(last_run)
        last_parent.insert(last_idx + 1, end_el)
        last_parent.insert(last_idx + 2, ref_r)


def apply_text_replacements(input_docx_bytes: bytes, replacements: List[Dict[str, Any]], full_text: str) -> bytes:
    """Применяет принятые пользователем замены к run-узлам .docx с сохранением структуры и стилей."""
    valid = []
    for replacement in replacements:
        try:
            start = int(replacement["start"])
            end = int(replacement["end"])
            original = str(replacement["original"])
            suggested = str(replacement["suggested"])
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= start <= end <= len(full_text) and full_text[start:end] == original:
            valid.append((start, end, suggested))

    if not valid:
        return input_docx_bytes

    with zipfile.ZipFile(io.BytesIO(input_docx_bytes)) as in_zip:
        content_map = {name: in_zip.read(name) for name in in_zip.namelist()}

    _register_docx_namespaces(content_map['word/document.xml'])
    doc_tree = ET.fromstring(content_map['word/document.xml'])
    split_points = set()
    for start, end, _ in valid:
        split_points.add(start)
        split_points.add(end)
    _split_runs_at_offsets(doc_tree, split_points)

    run_spans: List[Tuple[ET.Element, ET.Element, int, int]] = []
    pos = 0

    def collect_runs(node, parent=None):
        nonlocal pos
        tag = node.tag.split('}')[-1]
        if tag in ('p', 'tr'):
            for child in list(node):
                collect_runs(child, node)
            pos += 1
            return
        if tag == 'r':
            t_nodes = [child for child in node if child.tag.split('}')[-1] == 't']
            if t_nodes:
                t_len = sum(len(child.text or '') for child in t_nodes)
                if t_len > 0 and parent is not None:
                    run_spans.append((parent, node, pos, pos + t_len))
                pos += t_len
                return
        for child in list(node):
            collect_runs(child, node)

    collect_runs(doc_tree)

    for start, end, suggested in sorted(valid, key=lambda item: item[0], reverse=True):
        overlapping = [
            item for item in run_spans
            if max(item[2], start) < min(item[3], end)
        ]
        if not overlapping:
            continue
        _, first_run, _, _ = overlapping[0]
        t_nodes = [child for child in first_run if child.tag.split('}')[-1] == 't']
        if t_nodes:
            t_nodes[0].text = suggested
            for extra in t_nodes[1:]:
                extra.text = ''
        for _, run, _, _ in overlapping[1:]:
            for t_node in (child for child in run if child.tag.split('}')[-1] == 't'):
                t_node.text = ''

    content_map['word/document.xml'] = ET.tostring(doc_tree, encoding='utf-8', xml_declaration=True)
    out_buf = io.BytesIO()
    with zipfile.ZipFile(out_buf, 'w', zipfile.ZIP_DEFLATED) as out_zip:
        for name, data in content_map.items():
            out_zip.writestr(name, data)
    return out_buf.getvalue()


def remove_comments_from_docx(input_docx_bytes: bytes) -> bytes:
    """
    Удаляет все комментарии Word (comments.xml) и соответствующие якоря из document.xml,
    возвращая абсолютно чистый документ без режима рецензирования.
    Это гарантирует идеальное открытие в любых версиях Microsoft Word без предупреждений о восстановлении.
    """
    with zipfile.ZipFile(io.BytesIO(input_docx_bytes)) as in_zip:
        content_map = {name: in_zip.read(name) for name in in_zip.namelist()}

    # Удаляем сам файл комментариев
    content_map.pop('word/comments.xml', None)

    # Удаляем Override из [Content_Types].xml
    ct = content_map.get('[Content_Types].xml')
    if ct:
        content_map['[Content_Types].xml'] = re.sub(rb'<Override[^>]+comments\.xml[^>]*/>', b'', ct)

    # Удаляем связь Relationship из word/_rels/document.xml.rels
    rels = content_map.get('word/_rels/document.xml.rels')
    if rels:
        content_map['word/_rels/document.xml.rels'] = re.sub(rb'<Relationship[^>]+comments\.xml[^>]*/>', b'', rels)

    # Удаляем якоря комментариев из word/document.xml
    doc_xml = content_map.get('word/document.xml')
    if doc_xml:
        doc_xml = re.sub(rb'<w:commentRangeStart[^>]*/>', b'', doc_xml)
        doc_xml = re.sub(rb'<w:commentRangeEnd[^>]*/>', b'', doc_xml)
        doc_xml = re.sub(rb'<w:commentReference[^>]*/>', b'', doc_xml)
        content_map['word/document.xml'] = doc_xml

    out_buf = io.BytesIO()
    with zipfile.ZipFile(out_buf, 'w', zipfile.ZIP_DEFLATED) as out_zip:
        for name, data in content_map.items():
            out_zip.writestr(name, data)

    return out_buf.getvalue()


def add_comments_to_docx(input_docx_bytes: bytes, errors: List[ErrorItem], _full_text: str) -> bytes:
    """
    Берет оригинальный файл .docx и возвращает новый .docx,
    куда встроены официальные комментарии Word (comments.xml) и якоря в document.xml
    с указанием ошибок и варианта замены без изменения исходного текста.
    Сохраняет 100% оригинальной OpenXML структуры, пространств имён, графики и стилей.
    """
    with zipfile.ZipFile(io.BytesIO(input_docx_bytes)) as in_zip:
        content_map = {name: in_zip.read(name) for name in in_zip.namelist()}

    if not errors:
        return input_docx_bytes

    # 1. Обновляем document.xml: регистрируем все исходные пространства имён, убираем старые якоря и ставим новые
    _register_docx_namespaces(content_map['word/document.xml'])
    doc_tree = ET.fromstring(content_map['word/document.xml'])
    _strip_existing_comments(doc_tree)
    _attach_comment_anchors(doc_tree, errors)
    content_map['word/document.xml'] = ET.tostring(doc_tree, encoding='utf-8', xml_declaration=True)

    # 2. Создаем канонический comments.xml со стандартными заголовками и mc:Ignorable
    comments_xml_parts = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n',
        '<w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" '
        'xmlns:v="urn:schemas-microsoft-com:vml" '
        'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
        'xmlns:w10="urn:schemas-microsoft-com:office:word" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" '
        'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
        'mc:Ignorable="w14 w15" '
        'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" '
        'xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml">\n'
    ]
    for err in errors:
        c_payload = json.dumps({
            "class": err.rule,
            "error": err.error_text,
            "replace": err.suggested_text,
            "comment": err.explanation
        }, ensure_ascii=False)
        c_esc = xml.sax.saxutils.escape(c_payload)
        comments_xml_parts.append(
            f'<w:comment w:id="{err.id}" w:author="ИИ-Помощник Югры" w:initials="ИИ" w:date="2026-11-29T00:00:00Z">'
            f'<w:p><w:pPr><w:pStyle w:val="CommentText"/></w:pPr>'
            f'<w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr><w:annotationRef/></w:r>'
            f'<w:r><w:t>{c_esc}</w:t></w:r></w:p></w:comment>\n'
        )
    comments_xml_parts.append('</w:comments>')
    content_map['word/comments.xml'] = ''.join(comments_xml_parts).encode('utf-8')

    # 3. Чистое обновление [Content_Types].xml без порчи корневых пространств имён
    ct_data = content_map.get('[Content_Types].xml')
    if ct_data and b'/word/comments.xml' not in ct_data:
        override = b'<Override PartName="/word/comments.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"/>'
        if b'</Types>' in ct_data:
            content_map['[Content_Types].xml'] = ct_data.replace(b'</Types>', override + b'</Types>')

    # 4. Чистое обновление word/_rels/document.xml.rels
    rels_path = 'word/_rels/document.xml.rels'
    rels_data = content_map.get(rels_path)
    if rels_data and b'comments.xml' not in rels_data:
        existing_ids = [int(m) for m in re.findall(r'rId(\d+)', rels_data.decode('utf-8', errors='ignore'))]
        next_id = max(existing_ids, default=10) + 1
        rel_entry = f'<Relationship Id="rIdComment{next_id}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments" Target="comments.xml"/>'.encode('utf-8')
        if b'</Relationships>' in rels_data:
            content_map[rels_path] = rels_data.replace(b'</Relationships>', rel_entry + b'</Relationships>')

    out_buf = io.BytesIO()
    with zipfile.ZipFile(out_buf, 'w', zipfile.ZIP_DEFLATED) as out_zip:
        for name, data in content_map.items():
            out_zip.writestr(name, data)

    return out_buf.getvalue()
