import os
import sys
import time
from typing import List, Dict, Any, Tuple

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from backend.app.services.docx_handler import extract_docx_text_and_comments


def load_dataset_files(dataset_dir: str = "data/dataset_letters") -> List[Tuple[str, bytes]]:
    """Загружает все docx файлы датасета из локальной папки репозитория."""
    files = []
    if os.path.exists(dataset_dir):
        for root, _, filenames in os.walk(dataset_dir):
            for fn in filenames:
                if fn.endswith('.docx') and not fn.startswith('~$'):
                    fpath = os.path.join(root, fn)
                    with open(fpath, 'rb') as f:
                        rel_name = os.path.relpath(fpath, dataset_dir)
                        files.append((rel_name, f.read()))
    return sorted(files, key=lambda x: x[0])


def evaluate_predictions(ground_truth: List[Dict[str, Any]], predictions: List[Dict[str, Any]], iou_threshold: float = 0.5) -> Dict[str, float]:
    """
    Сравнивает предсказанные ошибки с эталоном по пересечению интервалов (IoU).
    """
    tp = 0
    fp = 0
    matched_gt = set()

    for pred in predictions:
        p_start, p_end = pred["start"], pred["end"]
        matched = False
        for i, gt in enumerate(ground_truth):
            if i in matched_gt:
                continue
            g_start, g_end = gt["start"], gt["end"]

            inter_start = max(p_start, g_start)
            inter_end = min(p_end, g_end)
            if inter_end > inter_start:
                inter_len = inter_end - inter_start
                union_len = (p_end - p_start) + (g_end - g_start) - inter_len
                iou = inter_len / union_len if union_len > 0 else 0
                if iou >= iou_threshold:
                    tp += 1
                    matched_gt.add(i)
                    matched = True
                    break
        if not matched:
            fp += 1

    fn = len(ground_truth) - len(matched_gt)
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0.0

    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1
    }


def run_benchmark():
    from backend.app.services.matcher.regional_matcher import RegionalMatcher

    # Если Claude уже добавил pipeline.py, подключаем его автоматически
    pipeline_fn = None
    try:
        from backend.app.services.pipeline import check_document_pipeline
        pipeline_fn = check_document_pipeline
        print("Mode: Full Hybrid Pipeline (pipeline.py)")
    except ImportError:
        matcher = RegionalMatcher()
        pipeline_fn = matcher.check_text
        print("Mode: RegionalMatcher only (Слой 2)")

    files = load_dataset_files()
    if not files:
        print("Dataset not found in data/dataset_letters")
        return

    total_tp = total_fp = total_fn = 0
    ref_tp = ref_fp = ref_fn = 0
    times = []

    for name, data in files:
        text, gt = extract_docx_text_and_comments(data)
        t0 = time.time()
        preds = pipeline_fn(text)
        times.append((time.time() - t0) * 1000)

        pred_dicts = [{"start": p.start, "end": p.end, "type": p.type} for p in preds]

        # Общий зачет (все классы)
        res_all = evaluate_predictions(gt, pred_dicts, iou_threshold=0.3)
        total_tp += res_all["tp"]
        total_fp += res_all["fp"]
        total_fn += res_all["fn"]

        # Отдельный зачет по справочникам (Reference)
        ref_gt = [g for g in gt if "Справочник" in g["meta"].get("class", "")]
        ref_preds = [p for p in pred_dicts if p["type"].startswith("reference_")]
        res_ref = evaluate_predictions(ref_gt, ref_preds, iou_threshold=0.3)
        ref_tp += res_ref["tp"]
        ref_fp += res_ref["fp"]
        ref_fn += res_ref["fn"]

    def calc(tp, fp, fn):
        p = tp / (tp + fp) if (tp + fp) else 0.0
        r = tp / (tp + fn) if (tp + fn) else 0.0
        f = 2 * p * r / (p + r) if (p + r) else 0.0
        return p, r, f

    p_all, r_all, f1_all = calc(total_tp, total_fp, total_fn)
    p_ref, r_ref, f1_ref = calc(ref_tp, ref_fp, ref_fn)
    med_ms = sorted(times)[len(times) // 2]

    print(f"Files evaluated: {len(files)}")
    print(f"[Reference Only] TP={ref_tp} FP={ref_fp} FN={ref_fn} | P={p_ref:.3f} R={r_ref:.3f} F1={f1_ref:.3f}")
    print(f"[All Classes]    TP={total_tp} FP={total_fp} FN={total_fn} | P={p_all:.3f} R={r_all:.3f} F1={f1_all:.3f}")
    print(f"Median time per doc: {med_ms:.1f} ms")


if __name__ == "__main__":
    run_benchmark()
