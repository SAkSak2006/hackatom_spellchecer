/**
 * content.js — Корректор Югры · ХМАО — Югра · Расширение браузера
 *
 * Что делает этот файл:
 *   Встраивает плавающую кнопку «Нормоконтроль · Югра» в любую веб-страницу
 *   (в том числе в ДЕЛО-Web, Р7-Офис Online и другие веб-редакторы).
 *   При нажатии забирает текст с активного поля или выделенный текст,
 *   отправляет на API сервера корректора и показывает замечания прямо
 *   в боковой панели поверх страницы — без перехода на другой сайт.
 *
 * Принцип dual-server (локальный + демо):
 *   1. Сначала проверяет localhost:8000 (для локального запуска / жюри)
 *   2. Если недоступен — использует https://hmao-spell.duckdns.org (демо-стенд)
 *   Выбранный сервер кэшируется в sessionStorage до перезагрузки страницы.
 */

(function () {
  'use strict';

  // Проверяем, в каком фрейме запущен скрипт
  const isTopFrame = (window.self === window.top);

  // ── Логика для дочерних фреймов (например, редактор Яндекс Документов / ONLYOFFICE внутри iframe) ──
  if (!isTopFrame) {
    const sendFrameSelection = () => {
      try {
        const sel = window.getSelection()?.toString()?.trim();
        if (sel && sel.length > 1) {
          window.top.postMessage({ type: 'HMAO_SELECTION', text: sel }, '*');
        }
      } catch (_) {}
    };

    document.addEventListener('selectionchange', sendFrameSelection);
    document.addEventListener('mouseup', sendFrameSelection);
    document.addEventListener('keyup', sendFrameSelection);

    window.addEventListener('message', (ev) => {
      if (ev.data && ev.data.type === 'HMAO_REQ_FRAME_TEXT') {
        try {
          const sel = window.getSelection()?.toString()?.trim();
          const svgTexts = Array.from(document.querySelectorAll('svg text, .page text, .page-text, .asc-page text'))
            .map(t => t.textContent.trim()).filter(Boolean);
          const officeText = svgTexts.length > 0 ? svgTexts.join(' ') : '';
          const paras = Array.from(document.querySelectorAll('p, .paragraph, article'))
            .map(p => p.innerText?.trim()).filter(t => t && t.length > 10).join('\n');
          const text = sel || officeText || paras || '';
          if (text) {
            window.top.postMessage({ type: 'HMAO_FRAME_TEXT_REPLY', text }, '*');
          }
        } catch (_) {}
      }
    });

    return; // Не создаём интерфейс внутри дочерних фреймов
  }

  // Не встраиваем дважды в верхнем фрейме
  if (document.getElementById('hmao-panel')) return;

  let lastCrossFrameText = '';
  window.addEventListener('message', (ev) => {
    if (ev.data && (ev.data.type === 'HMAO_SELECTION' || ev.data.type === 'HMAO_FRAME_TEXT_REPLY')) {
      if (ev.data.text && ev.data.text.trim()) {
        lastCrossFrameText = ev.data.text.trim();
      }
    }
  });

  // ── Конфигурация ────────────────────────────────────────────────
  const SERVERS = [
    'https://hmao-spell.duckdns.org',
    'http://localhost:8000',
  ];
  const HEALTH_TIMEOUT_MS = 1500;
  const SESSION_KEY = 'hmao_server';

  // ── Определяем доступный сервер ─────────────────────────────────
  async function findServer() {
    const cached = sessionStorage.getItem(SESSION_KEY);
    if (cached) return cached;

    for (const base of SERVERS) {
      try {
        const ctrl = new AbortController();
        const tid = setTimeout(() => ctrl.abort(), HEALTH_TIMEOUT_MS);
        const r = await fetch(`${base}/api/v1/health`, { signal: ctrl.signal });
        clearTimeout(tid);
        if (r.ok) {
          sessionStorage.setItem(SESSION_KEY, base);
          return base;
        }
      } catch (_) { /* следующий сервер */ }
    }
    return null;
  }

  // ── Извлекаем текст со страницы ─────────────────────────────────
  async function grabText() {
    // Запрашиваем текст у всех дочерних фреймов (Яндекс Документы, ONLYOFFICE и др.)
    document.querySelectorAll('iframe').forEach(ifr => {
      try { ifr.contentWindow?.postMessage({ type: 'HMAO_REQ_FRAME_TEXT' }, '*'); } catch (_) {}
    });

    // 1. Проверяем выделенный текст или текстовый слой из дочернего iframe
    if (lastCrossFrameText && lastCrossFrameText.length > 2) {
      return lastCrossFrameText;
    }

    // 2. Выделенный пользователем текст в главном окне
    const sel = window.getSelection()?.toString()?.trim();
    if (sel && sel.length > 2) return sel;

    // 3. Проверяем доступные iframe напрямую (если same-origin)
    for (const ifr of document.querySelectorAll('iframe')) {
      try {
        const iDoc = ifr.contentDocument || ifr.contentWindow?.document;
        if (iDoc) {
          const iSel = iDoc.getSelection()?.toString()?.trim();
          if (iSel && iSel.length > 2) return iSel;
          const svgTexts = Array.from(iDoc.querySelectorAll('svg text, .page text, .page-text, .asc-page text'))
            .map(t => t.textContent.trim()).filter(Boolean);
          if (svgTexts.length > 0) return svgTexts.join(' ');
          const iParas = Array.from(iDoc.querySelectorAll('p, .paragraph, article'))
            .map(p => p.innerText?.trim()).filter(t => t && t.length > 10);
          if (iParas.length > 0) return iParas.join('\n');
        }
      } catch (_) {}
    }

    // 4. Текстовый слой ONLYOFFICE / Р7 / SVG на текущей странице
    const svgTexts = Array.from(document.querySelectorAll('svg text, .page text, .page-text, .asc-page text'))
      .map(t => t.textContent.trim()).filter(Boolean);
    if (svgTexts.length > 0) return svgTexts.join(' ');

    // 5. Активный input или textarea (строго НЕ из расширения)
    const isExtUI = el => el && el.closest && el.closest('#hmao-panel, #hmao-fab');
    const el = document.activeElement;
    if (el && !isExtUI(el)) {
      if (el.tagName === 'TEXTAREA' && el.value?.trim()) return el.value.trim();
      if (el.tagName === 'INPUT' && el.value?.trim()) return el.value.trim();
      if (el.isContentEditable && el.innerText?.trim()) return el.innerText.trim();
    }

    // 6. Любой contenteditable на странице
    for (const editable of document.querySelectorAll('[contenteditable="true"]')) {
      if (!isExtUI(editable) && editable.innerText?.trim()) {
        return editable.innerText.trim();
      }
    }

    // 7. Попытка прочесть из буфера обмена (если пользователь скопировал текст через Ctrl+C)
    try {
      const clip = await navigator.clipboard.readText();
      if (clip && clip.trim().length > 2) return clip.trim();
    } catch (_) {}

    // 8. Параграфы документа (строго без элементов расширения)
    const paras = Array.from(document.querySelectorAll('p, .paragraph, .doc-para, article'))
      .filter(p => !isExtUI(p))
      .map(p => p.innerText?.trim())
      .filter(t => t && t.length > 15);
    if (paras.length > 0) return paras.join('\n');

    return '';
  }

  // ── Escape HTML для безопасного вывода ──────────────────────────
  const esc = s => String(s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');

  // ── Категории ошибок → цвет и метка ─────────────────────────────
  const CAT_COLORS = {
    reference_toponym: '#2B579A',
    reference_fio:     '#6B21A8',
    reference_org:     '#0F766E',
    punctuation:       '#B45309',
    spelling:          '#B91C1C',
    oov:               '#C2410C',
    grammar:           '#475569',
  };
  const CAT_LABELS = {
    reference_toponym: 'Топоним',
    reference_fio:     'ФИО',
    reference_org:     'Организация',
    punctuation:       'Пунктуация',
    spelling:          'Орфография',
    oov:               'Вне словаря',
    grammar:           'Грамматика',
  };

  // ── Строим HTML панели ───────────────────────────────────────────
  function buildPanel() {
    const panel = document.createElement('div');
    panel.id = 'hmao-panel';
    panel.innerHTML = `
      <div id="hmao-header">
        <span id="hmao-title">Корректор · ХМАО — Югра</span>
        <div style="display:flex;align-items:center;gap:6px">
          <button id="hmao-fab-toggle" title="Показывать или скрыть круглую кнопку ЮГРА в углу экрана" style="background:#F3F2F1;border:1px solid #D2D0CE;cursor:pointer;color:#605E5C;font-size:11px;padding:2px 6px;border-radius:4px;">Кнопка: <span id="hmao-fab-state-txt">Вкл</span></button>
          <button id="hmao-close" title="Закрыть">×</button>
        </div>
      </div>
      <div id="hmao-server-info"></div>
      <div id="hmao-actions">
        <button id="hmao-grab" class="hmao-btn hmao-btn-secondary" title="Захватить выделенный текст или документ">Взять со страницы</button>
        <button id="hmao-paste" class="hmao-btn hmao-btn-secondary" title="Вставить из буфера обмена (Ctrl+V)">Из буфера</button>
        <button id="hmao-check" class="hmao-btn hmao-btn-primary">Проверить</button>
      </div>
      <textarea id="hmao-text" placeholder="Выделите текст на странице и нажмите «Взять со страницы», или вставьте текст (Ctrl+V)…"></textarea>
      <div id="hmao-status">Готов к проверке</div>
      <div id="hmao-results"></div>
      <a id="hmao-link" href="#" target="_blank">Открыть полный редактор ↗</a>
    `;
    return panel;
  }

  // ── Инициализация ───────────────────────────────────────────────
  async function init() {
    // Встраиваем панель
    const panel = buildPanel();
    document.body.appendChild(panel);

    // Плавающая кнопка-триггер
    const fab = document.createElement('button');
    fab.id = 'hmao-fab';
    fab.title = 'Нормоконтроль · Югра (ХМАО — Югра)';
    fab.textContent = 'ЮГРА';

    // Восстанавливаем настройку видимости круглой кнопки
    const isFabHidden = localStorage.getItem('hmao_fab_disabled') === 'true';
    if (isFabHidden) {
      fab.style.display = 'none';
    }
    document.body.appendChild(fab);

    const fabToggleBtn = document.getElementById('hmao-fab-toggle');
    const fabStateTxt  = document.getElementById('hmao-fab-state-txt');
    if (fabStateTxt) {
      fabStateTxt.textContent = isFabHidden ? 'Выкл' : 'Вкл';
    }

    fabToggleBtn?.addEventListener('click', () => {
      const currentlyHidden = localStorage.getItem('hmao_fab_disabled') === 'true';
      const newState = !currentlyHidden;
      localStorage.setItem('hmao_fab_disabled', newState ? 'true' : 'false');
      fab.style.display = newState ? 'none' : 'flex';
      if (fabStateTxt) fabStateTxt.textContent = newState ? 'Выкл' : 'Вкл';
    });

    // Определяем сервер
    const serverInfo = document.getElementById('hmao-server-info');
    const statusEl   = document.getElementById('hmao-status');
    const resultsEl  = document.getElementById('hmao-results');
    const textEl     = document.getElementById('hmao-text');
    const link       = document.getElementById('hmao-link');

    serverInfo.textContent = 'Подключение…';
    const server = await findServer();
    if (server) {
      serverInfo.innerHTML =
        `<span class="hmao-dot hmao-dot-ok"></span>Контур проверки: Югра (активен)`;
      link.href = 'https://hmao-spell.duckdns.org/';
    } else {
      serverInfo.innerHTML =
        `<span class="hmao-dot hmao-dot-err"></span>Сервер временно недоступен`;
    }

    // Показать/скрыть панель
    const showPanel = () => {
      panel.classList.add('hmao-visible');
      fab.classList.add('hmao-hidden');
    };
    const hidePanel = () => {
      panel.classList.remove('hmao-visible');
      if (localStorage.getItem('hmao_fab_disabled') !== 'true') {
        fab.classList.remove('hmao-hidden');
      }
    };
    fab.addEventListener('click', showPanel);
    document.getElementById('hmao-close').addEventListener('click', hidePanel);

    // Слушатель сообщений от popup и расширения браузера
    if (typeof chrome !== 'undefined' && chrome.runtime?.onMessage) {
      chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
        if (request.action === 'open_panel') {
          showPanel();
          sendResponse({ ok: true, visible: true });
        } else if (request.action === 'toggle_panel') {
          if (panel.classList.contains('hmao-visible')) {
            hidePanel();
          } else {
            showPanel();
          }
          sendResponse({ ok: true, visible: panel.classList.contains('hmao-visible') });
        } else if (request.action === 'grab_text') {
          grabText().then(text => sendResponse({ text }));
          return true;
        } else if (request.action === 'jump_to_error') {
          jumpToError(request.errorText, textEl);
          sendResponse({ ok: true });
        }
      });
    }

    // Захватить текст со страницы
    document.getElementById('hmao-grab').addEventListener('click', async () => {
      statusEl.textContent = 'Захват текста…';
      const t = await grabText();
      if (t) {
        textEl.value = t;
        statusEl.textContent = `Захвачено ${t.length} символов`;
        checkText(server, textEl, statusEl, resultsEl);
      } else {
        statusEl.textContent = 'Выделите текст мышкой или нажмите «Из буфера».';
      }
    });

    // Вставить из буфера обмена
    document.getElementById('hmao-paste')?.addEventListener('click', async () => {
      try {
        const clip = await navigator.clipboard.readText();
        if (clip && clip.trim().length > 2) {
          textEl.value = clip.trim();
          statusEl.textContent = `Вставлено из буфера ${clip.trim().length} символов`;
          checkText(server, textEl, statusEl, resultsEl);
        } else {
          statusEl.textContent = 'Буфер обмена пуст. Скопируйте текст (Ctrl+C).';
        }
      } catch (_) {
        statusEl.textContent = 'Вставьте текст через Ctrl+V в поле ввода.';
      }
    });

    // Проверить
    document.getElementById('hmao-check').addEventListener('click', () => checkText(server, textEl, statusEl, resultsEl));
  }

  // ── Переход к ошибке в тексте и подсветка ──────────────────────────
  function jumpToError(errorText, textEl) {
    if (!errorText) return;

    // 1. Подсветка и фокус в поле ввода расширения
    if (textEl && textEl.value) {
      const idx = textEl.value.indexOf(errorText);
      if (idx !== -1) {
        textEl.focus();
        textEl.setSelectionRange(idx, idx + errorText.length);
      }
    }

    // 2. Поиск и подсветка на самой веб-странице
    try {
      const walker = document.createTreeWalker(
        document.body,
        NodeFilter.SHOW_TEXT,
        {
          acceptNode(node) {
            if (!node.nodeValue || !node.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
            if (node.parentElement && node.parentElement.closest('#hmao-panel, #hmao-fab')) {
              return NodeFilter.FILTER_REJECT;
            }
            return NodeFilter.FILTER_ACCEPT;
          }
        }
      );

      let node;
      while ((node = walker.nextNode())) {
        const pos = node.nodeValue.indexOf(errorText);
        if (pos !== -1) {
          const parent = node.parentElement;
          if (parent) {
            parent.scrollIntoView({ behavior: 'smooth', block: 'center' });
            const origBg = parent.style.backgroundColor;
            const origOutline = parent.style.outline;
            parent.style.outline = '3px solid #2B579A';
            parent.style.backgroundColor = '#FEF3C7';
            parent.style.transition = 'all 0.3s ease';
            setTimeout(() => {
              parent.style.outline = origOutline;
              parent.style.backgroundColor = origBg;
            }, 2500);
          }
          break;
        }
      }
    } catch (_) {}
  }

  // ── Запрос к API ─────────────────────────────────────────────────
  async function checkText(server, textEl, statusEl, resultsEl) {
    const text = textEl.value.trim();
    if (!text) { statusEl.textContent = 'Вставьте или захватите текст для проверки.'; return; }
    if (!server) { statusEl.textContent = 'Сервер проверки недоступен.'; return; }

    statusEl.textContent = 'Проверка…';
    resultsEl.innerHTML = '';

    try {
      const r = await fetch(`${server}/api/v1/check`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, use_llm: false }),
      });
      const d = await r.json();
      const errors = d.errors || [];

      statusEl.textContent = errors.length
        ? `Найдено замечаний: ${errors.length} (нажмите для перехода)`
        : `Ошибок не найдено`;

      if (!errors.length) {
        resultsEl.innerHTML = `<div class="hmao-ok">✓ Замечаний не выявлено</div>`;
        return;
      }

      resultsEl.innerHTML = '';
      errors.forEach((e, idx) => {
        const color = CAT_COLORS[e.type] || '#475569';
        const label = CAT_LABELS[e.type] || e.type;
        const card = document.createElement('div');
        card.className = 'hmao-card';
        card.style.borderLeftColor = color;
        card.title = 'Нажмите, чтобы перейти к этому месту в документе';
        card.innerHTML = `
          <div class="hmao-card-rule" style="color:${color}">${esc(label)} · ${esc(e.rule)}</div>
          <div class="hmao-card-diff">
            <span class="hmao-old">${esc(e.error_text)}</span>
            &rarr;
            <span class="hmao-new">${esc(e.suggested_text)}</span>
          </div>
          <div class="hmao-card-expl">${esc(e.explanation)}</div>
        `;
        card.addEventListener('click', () => jumpToError(e.error_text, textEl));
        resultsEl.appendChild(card);
      });
    } catch (err) {
      statusEl.textContent = 'Ошибка соединения с сервером корректора.';
    }
  }

  // ── Запуск ──────────────────────────────────────────────────────
  init();
})();
