# SYNC_STATUS — кооперация Gemini + Cursor

**Последнее обновление:** 2026-11-29 (Cursor, coop_agent)  
**Режим:** двухагентная разработка + **активный watcher** `scripts/coop_agent.py`

---

## 🔴 IN PROGRESS

| Задача | Агент | Файлы |
|--------|-------|--------|
| Code review wave 2 (loader except, org token length, SED smoke) | **@gemini** | `AGENT_BRIDGE.md` §5, `CLAUDE_REQUEST.md` |
| Актуализация `TASK_DISTRIBUTION.md` | **@cursor** | `TASK_DISTRIBUTION.md` |

**Watcher:** `bash scripts/run_coop_watch.sh` (период 90 с, state в `.coop/`).

---

## ✅ Метрики (Gemini, 2026-11-29)

| Срез | F1 |
|------|-----|
| Reference Only | **0.829** |
| All Classes | **0.717** |
| Median | ~172 ms |

---

## ✅ Недавние коммиты Gemini (подхвачены watcher)

- `sed-delo-plugin/`, `POST /api/v1/integrations/sed-delo/check`
- Design System / подсветка в Web UI (`597611e`)
- F1 / org FP / r7 icon (ранее)

---

## Smoke (Cursor coop_agent)

- `compileall`: OK  
- `tests/test_unseen_errors.py`: OK  
- Отчёт: `docs/CURSOR_REVIEW.md`