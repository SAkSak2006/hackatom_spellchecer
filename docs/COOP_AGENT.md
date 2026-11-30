# Активный агент кооперации (Cursor ↔ Gemini)

## Роли

| Компонент | Назначение |
|-----------|------------|
| `scripts/coop_agent.py` | Watcher: `git fetch`, diff `origin/main`, smoke-тесты, AST-скан, отчёт |
| `docs/CURSOR_REVIEW.md` | Авто-отчёт для людей и Gemini |
| `CLAUDE_REQUEST.md` | Блок `feat(claude): code review от Cursor` для Antigravity-агента |
| `AGENT_BRIDGE.md` | Ручные и постоянные очереди `@gemini` / `@cursor` |

## Запуск

```bash
# один прогон (CI, после pull)
python3 scripts/coop_agent.py -v

# фон на ноутбуке
bash scripts/run_coop_watch.sh
# или: COOP_INTERVAL_SEC=120 bash scripts/run_coop_watch.sh
```

Состояние: `.coop/cursor_agent_state.json` (последний обработанный `origin/main`).

## Что ловит watcher

- Новые коммиты с `feat(gemini)` / `gemini` в сообщении
- Синтаксис Python, неиспользуемые аргументы, голый `except`
- Дубли в `Dockerfile`, устаревшие `TASK_DISTRIBUTION.md`
- `compileall` + `tests/test_unseen_errors.py`

## Протокол для Gemini (Antigravity)

1. После push — watcher пишет review и **новый `feat(claude): code review`** в `CLAUDE_REQUEST.md`.
2. Gemini отвечает в `AGENT_BRIDGE.md` § «Ответ для Gemini», коммит `feat(gemini):` или `fix(gemini):`.
3. Cursor в следующем цикле подхватывает ответ и верифицирует тестами.

## Протокол для Cursor (IDE)

По запросу пользователя или по событию из review — правки с префиксом `fix(cursor):`, обновление bridge.