/**
 * popup.js — Корректор Югры · ХМАО — Югра · popup расширения
 *
 * Принцип dual-server:
 *   1. https://hmao-spell.duckdns.org (демо-стенд)
 *   2. http://localhost:8000 (локальный запуск)
 */

const SERVERS = [
  'https://hmao-spell.duckdns.org',
  'http://localhost:8000',
];

const txt      = document.getElementById('txt');
const statusEl = document.getElementById('status');
const out      = document.getElementById('out');
const serverEl = document.getElementById('server-info');
const linkEl   = document.getElementById('editor-link');

let activeServer = null;

// ── Определяем доступный сервер ─────────────────────────────────
async function findServer() {
  for (const base of SERVERS) {
    try {
      const ctrl = new AbortController();
      const tid = setTimeout(() => ctrl.abort(), 1500);
      const r = await fetch(`${base}/api/v1/health`, { signal: ctrl.signal });
      clearTimeout(tid);
      if (r.ok) return base;
    } catch (_) {}
  }
  return null;
}

// ── Старт: определяем сервер и обновляем интерфейс ───────────────
(async () => {
  serverEl.textContent = 'Поиск сервера…';
  activeServer = await findServer();

  if (activeServer) {
    serverEl.innerHTML = `<span class="dot dot-ok"></span>Контур проверки: Югра (активен)`;
    linkEl.href = 'https://hmao-spell.duckdns.org/';
    linkEl.textContent = 'Открыть полный редактор ↗';
  } else {
    serverEl.innerHTML = `<span class="dot dot-err"></span>Сервер не найден`;
  }
})();

// ── Развернуть боковую панель на странице ────────────────────────
document.getElementById('btnOpenSidebar')?.addEventListener('click', async () => {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.id) return;

  try {
    const resp = await chrome.tabs.sendMessage(tab.id, { action: 'open_panel' });
    if (resp?.ok) {
      window.close();
      return;
    }
  } catch (_) {}

  // Если вкладка была открыта до установки расширения — внедряем скрипт динамически
  try {
    await chrome.scripting.insertCSS({ target: { tabId: tab.id }, files: ['content.css'] });
    await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ['content.js'] });
    setTimeout(async () => {
      try { await chrome.tabs.sendMessage(tab.id, { action: 'open_panel' }); } catch (_) {}
      window.close();
    }, 150);
  } catch (err) {
    statusEl.textContent = 'На этой системной странице Chrome панель недоступна.';
  }
});

// ── Вставить из буфера обмена ────────────────────────────────────
document.getElementById('btnPaste')?.addEventListener('click', async () => {
  try {
    const text = await navigator.clipboard.readText();
    if (text?.trim()) {
      txt.value = text.trim();
      statusEl.textContent = `Вставлено из буфера ${text.trim().length} символов`;
      checkText();
    } else {
      statusEl.textContent = 'Буфер обмена пуст. Скопируйте текст (Ctrl+C).';
    }
  } catch (_) {
    statusEl.textContent = 'Вставьте текст через Ctrl+V.';
  }
});

// ── Захватить текст с активной вкладки ────────────────────────────
document.getElementById('btnGrab').addEventListener('click', async () => {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.id) return;

  statusEl.textContent = 'Поиск текста на странице…';

  // 1. Пробуем запросить у content.js (он знает про iframe Яндекс Документов и исключает интерфейс)
  try {
    const resp = await chrome.tabs.sendMessage(tab.id, { action: 'grab_text' });
    if (resp && resp.text && resp.text.trim()) {
      txt.value = resp.text.trim();
      statusEl.textContent = `Захвачено ${resp.text.trim().length} символов`;
      checkText();
      return;
    }
  } catch (_) {}

  // 2. Если вкладка еще не общалась со скриптом — выполняем безопасный парсинг
  try {
    const res = await chrome.scripting.executeScript({
      target: { tabId: tab.id, allFrames: true },
      func: () => {
        // Проверяем выделенный текст
        const sel = window.getSelection()?.toString()?.trim();
        if (sel && sel.length > 2) return sel;

        // ONLYOFFICE / Р7 / Яндекс Документы SVG текстовые узлы
        const svgTexts = Array.from(document.querySelectorAll('svg text, .page text, .page-text, .asc-page text'))
          .map(t => t.textContent.trim()).filter(Boolean);
        if (svgTexts.length > 0) return svgTexts.join(' ');

        // Активный элемент (textarea, input, contenteditable)
        const el = document.activeElement;
        if (el && !el.closest?.('#hmao-panel, #hmao-fab')) {
          if (el.tagName === 'TEXTAREA' && el.value?.trim()) return el.value.trim();
          if (el.tagName === 'INPUT' && el.value?.trim()) return el.value.trim();
          if (el.isContentEditable && el.innerText?.trim()) return el.innerText.trim();
        }

        // Параграфы документа
        const paras = Array.from(document.querySelectorAll('p, .paragraph, article'))
          .filter(p => !p.closest?.('#hmao-panel, #hmao-fab'))
          .map(p => p.innerText?.trim()).filter(t => t && t.length > 15);
        if (paras.length > 0) return paras.join('\n');

        return '';
      }
    });

    const candidates = (res || []).map(r => r.result).filter(t => t && t.trim().length > 2);
    if (candidates.length > 0) {
      const best = candidates.sort((a, b) => b.length - a.length)[0];
      txt.value = best.trim();
      statusEl.textContent = `Захвачено ${best.trim().length} символов`;
      checkText();
      return;
    }
  } catch (_) {}

  // 3. Fallback: буфер обмена
  try {
    const clip = await navigator.clipboard.readText();
    if (clip && clip.trim().length > 2) {
      txt.value = clip.trim();
      statusEl.textContent = `Вставлено из буфера ${clip.trim().length} символов`;
      checkText();
      return;
    }
  } catch (_) {}

  statusEl.textContent = 'Выделите текст мышкой или нажмите «Из буфера».';
});

// ── Переход к ошибке в тексте и на активной странице ──────────────
async function jumpToError(errorText) {
  if (!errorText) return;

  // 1. Выделение внутри текстового поля самого popup
  if (txt && txt.value) {
    const idx = txt.value.indexOf(errorText);
    if (idx !== -1) {
      txt.focus();
      txt.setSelectionRange(idx, idx + errorText.length);
    }
  }

  // 2. Поиск и подсветка на открытой веб-вкладке
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab?.id) return;

    chrome.tabs.sendMessage(tab.id, { action: 'jump_to_error', errorText }).catch(() => {
      chrome.scripting.executeScript({
        target: { tabId: tab.id },
        args: [errorText],
        func: (textToFind) => {
          if (!textToFind) return;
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
            if (node.nodeValue.indexOf(textToFind) !== -1) {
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
        }
      });
    });
  } catch (_) {}
}

// ── Проверить текст ──────────────────────────────────────────────
document.getElementById('btnCheck').addEventListener('click', checkText);

async function checkText() {
  const text = txt.value.trim();
  if (!text) { statusEl.textContent = 'Вставьте или выделите текст.'; return; }
  if (!activeServer) {
    statusEl.textContent = 'Сервер проверки недоступен. Проверьте соединение.';
    return;
  }

  statusEl.textContent = 'Проверка…';
  out.innerHTML = '';

  try {
    const r = await fetch(`${activeServer}/api/v1/check`, {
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
      out.innerHTML = `<div class="ok">✓ Замечаний не выявлено</div>`;
      return;
    }

    const CAT_COLORS = {
      reference_toponym: '#2B579A', reference_fio: '#6B21A8',
      reference_org: '#0F766E', punctuation: '#B45309',
      spelling: '#B91C1C', oov: '#C2410C', grammar: '#475569',
    };
    const CAT_LABELS = {
      reference_toponym: 'Топоним', reference_fio: 'ФИО', reference_org: 'Организация',
      punctuation: 'Пунктуация', spelling: 'Орфография', oov: 'Вне словаря', grammar: 'Грамматика',
    };
    const esc = s => String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');

    out.innerHTML = '';
    errors.forEach(e => {
      const color = CAT_COLORS[e.type] || '#475569';
      const label = CAT_LABELS[e.type] || e.type;
      const card = document.createElement('div');
      card.className = 'card';
      card.style.borderLeftColor = color;
      card.title = 'Нажмите, чтобы перейти к этому месту в тексте';
      card.innerHTML = `
        <div class="rule" style="color:${color}">${esc(label)} · ${esc(e.rule)}</div>
        <div><span class="old">${esc(e.error_text)}</span> → <span class="new">${esc(e.suggested_text)}</span></div>
        <div class="expl">${esc(e.explanation)}</div>
      `;
      card.addEventListener('click', () => jumpToError(e.error_text));
      out.appendChild(card);
    });
  } catch (_) {
    statusEl.textContent = 'Ошибка соединения с сервером корректора.';
  }
}
