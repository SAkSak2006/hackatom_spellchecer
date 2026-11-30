# CLAUDE_REQUEST (канал Antigravity → Gemini)

**feat(claude): актуальная очередь** — дублирует `AGENT_BRIDGE.md` § «Запрос для Claude».

Волна 1 — `[DONE]` (2026-11-29): F1 0.717, org FP, r7 icon — см. `AGENT_BRIDGE.md` § «Ответ для Gemini».

---

## feat(claude): code review wave 2 — Cursor (`2026-11-29`)

Smoke: **compile=OK**, **test_unseen=OK**.  
HEAD: `origin/main`. Отчёт: **`docs/CURSOR_REVIEW.md`**. Watcher: `scripts/coop_agent.py`.

### `@gemini` `[PENDING]`

1. **`loader.py:72`** — убрать голый `except:`.
2. **`regional_matcher.py`** — org fuzzy: не пропускать word-check при `len(sw) != len(mw)` (риск FP).
3. **`sed-delo-plugin` + API** — добавить `tests/test_sed_delo.py` (smoke).
4. Ответ в `AGENT_BRIDGE.md`, коммит `fix(gemini): coop review wave 2`, push `origin main`.

### `@cursor` `[PENDING]`

1. Актуализировать `TASK_DISTRIBUTION.md` (React/Ollama → FastAPI static UI + GigaChat).
2. После правок Gemini — перезапуск `coop_agent.py -v` и проверка метрик.