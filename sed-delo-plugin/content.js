(function () {
  if (document.getElementById('hmao-delo-btn')) return;

  const SERVERS = ['http://localhost:8000', 'https://hmao-spell.duckdns.org'];
  async function getDeloApiUrl() {
    for (const s of SERVERS) {
      try {
        const ctrl = new AbortController();
        const tid = setTimeout(() => ctrl.abort(), 1200);
        const r = await fetch(`${s}/api/v1/health`, { signal: ctrl.signal });
        clearTimeout(tid);
        if (r.ok) return `${s}/api/v1/integrations/sed-delo/check`;
      } catch (_) {}
    }
    return `${SERVERS[0]}/api/v1/integrations/sed-delo/check`;
  }

  const btn = document.createElement('button');
  btn.id = 'hmao-delo-btn';
  btn.textContent = 'Нормоконтроль Югры';
  Object.assign(btn.style, {
    position: 'fixed', right: '18px', bottom: '18px', zIndex: '99999',
    background: '#2B579A', color: '#fff', border: 'none', borderRadius: '6px',
    padding: '10px 16px', fontSize: '13.5px', fontWeight: '600',
    fontFamily: 'Segoe UI, system-ui, sans-serif', cursor: 'pointer',
    boxShadow: '0 4px 14px rgba(0,0,0,0.22)'
  });

  const panel = document.createElement('div');
  panel.id = 'hmao-delo-panel';
  Object.assign(panel.style, {
    position: 'fixed', right: '18px', bottom: '68px', zIndex: '99999',
    width: '380px', maxHeight: '460px', overflowY: 'auto', display: 'none',
    background: '#fff', color: '#201F1E', border: '1px solid #C8C6C4',
    borderRadius: '8px', padding: '12px', fontFamily: 'Segoe UI, system-ui, sans-serif',
    fontSize: '13px', boxShadow: '0 8px 28px rgba(0,0,0,0.22)'
  });

  function collectDeloFields() {
    const sel = window.getSelection()?.toString()?.trim();
    if (sel) return { body: sel };
    const inputs = Array.from(document.querySelectorAll('textarea, input[type="text"], [contenteditable="true"]'));
    const texts = inputs.map(el => (el.value ?? el.innerText ?? '').trim()).filter(t => t.length >= 4);
    return { body: texts.join('\n') || (document.body?.innerText || '').slice(0, 4000) };
  }

  btn.addEventListener('click', async () => {
    if (panel.style.display === 'block') {
      panel.style.display = 'none';
      return;
    }
    panel.style.display = 'block';
    panel.innerHTML = '<strong>Нормоконтроль · Югра</strong><div style="margin-top:6px;color:#595755">Проверка карточки СЭД «ДЕЛО»…</div>';

    const payload = collectDeloFields();
    try {
      const apiUrl = await getDeloApiUrl();
      const resp = await fetch(apiUrl, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await resp.json();
      const badge = data.approved
        ? '<span style="color:#107C10;font-weight:700">ОДОБРЕНО (критичных ошибок нет)</span>'
        : `<span style="color:#A4262C;font-weight:700">НА ДОРАБОТКУ (критичных: ${data.critical_count})</span>`;

      const cards = (data.errors || []).map(e => `
        <div style="margin-top:8px;padding:8px;border:1px solid #E1DFDD;border-left:4px solid #2B579A;border-radius:4px;background:#FAF9F8">
          <div style="font-size:11.5px;color:#595755;font-weight:600">${e.rule}</div>
          <div style="margin:3px 0"><s style="color:#A4262C">${e.error_text}</s> → <b style="color:#107C10">${e.suggested_text}</b></div>
          <div style="font-size:12px;color:#484644">${e.explanation}</div>
        </div>
      `).join('');

      panel.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center">
          <strong>СЭД «ДЕЛО» · Нормоконтроль</strong>
          <div style="font-size:11.5px;color:#595755">Карточка проверена</div>
        </div>
        <div style="margin:6px 0">${badge}</div>
        ${cards || '<div style="color:#107C10;margin-top:6px">Замечаний не найдено!</div>'}
      `;
    } catch (err) {
      panel.innerHTML = '<strong>Ошибка</strong><div style="margin-top:6px;color:#A4262C">Не удалось подключиться к серверу проверки</div>';
    }
  });

  document.body.appendChild(btn);
  document.body.appendChild(panel);
})();
