/* Navegação progressiva: links e formulários continuam funcionando sem JavaScript. */
(() => {
  'use strict';
  const root = document.getElementById('tool-browser');
  if (!root) return;
  const form = root.querySelector('#tool-search');
  const query = form.elements.filtro;
  const error = root.querySelector('#tool-network-error');
  const expanded = new Set();
  const mobile = window.matchMedia('(max-width:900px)');
  let generation = 0, controller = null, debounce = null, retry = null;
  root.classList.add('tools-enhanced');

  function controls(result) {
    form.elements.status.value = result.dataset.filter;
    query.value = result.dataset.query;
    root.querySelectorAll('[data-tool-filter]').forEach(link => {
      const url = new URL(root.dataset.url, location.origin);
      if (link.dataset.toolFilter) url.searchParams.set('status', link.dataset.toolFilter);
      if (query.value) url.searchParams.set('filtro', query.value);
      link.href = url;
      if (link.dataset.toolFilter === result.dataset.filter) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    });
  }
  function limit(group) {
    const rows = [...group.querySelectorAll('.tool-row')];
    const all = expanded.has(group.dataset.category);
    rows.forEach((row, i) => { row.hidden = !all && i >= 4; });
    const button = group.querySelector('[data-tool-more]');
    if (button) {
      button.hidden = false;
      button.textContent = all ? 'Mostrar menos' : `Ver mais ${rows.length - 4} ferramentas`;
      button.setAttribute('aria-expanded', String(all));
    }
  }
  function enhance(result) {
    result.querySelectorAll('.tool-group').forEach(group => {
      const rows = [...group.querySelectorAll('.tool-row')];
      if (rows.findIndex(row => row.classList.contains('is-selected')) >= 4) expanded.add(group.dataset.category);
      limit(group);
    });
    result.querySelectorAll('[data-tool-close]').forEach(button => { button.hidden = false; });
    root.classList.remove('tool-detail-closed');
    root.classList.toggle('tool-detail-open', result.dataset.explicit === '1' && !!result.dataset.selected);
    controls(result);
  }
  function cancel() {
    generation++;
    clearTimeout(debounce);
    if (controller) controller.abort();
    root.removeAttribute('aria-busy');
  }
  function urlForFilter(status) {
    const url = new URL(root.dataset.url, location.origin);
    if (query.value.trim()) url.searchParams.set('filtro', query.value.trim());
    if (status) url.searchParams.set('status', status);
    return url;
  }
  async function load(target, mode = 'push', focus = false) {
    cancel();
    const own = generation;
    controller = new AbortController();
    const signal = controller.signal;
    const timeout = setTimeout(() => controller && own === generation && controller.abort(), 20000);
    retry = {target, mode, focus};
    error.hidden = true;
    root.setAttribute('aria-busy', 'true');
    try {
      const response = await fetch(target, {headers: {'X-Tools-Fragment': '1'}, credentials: 'same-origin', signal, cache: 'no-store'});
      if (own !== generation) return;
      if (response.redirected) { location.assign(response.url); return; }
      if (!response.ok) throw new Error('Falha na consulta');
      const html = await response.text();
      if (own !== generation) return;
      const result = new DOMParser().parseFromString(html, 'text/html').getElementById('tool-results');
      if (!result) throw new Error('Resposta incompleta');
      root.querySelector('#tool-results').replaceWith(result);
      enhance(result);
      if (mode !== 'none') history[mode === 'replace' ? 'replaceState' : 'pushState']({}, '', target);
      if (focus && result.dataset.selected) {
        const heading = result.querySelector('#tool-detail-title');
        heading.focus({preventScroll: true});
        if (mobile.matches) heading.scrollIntoView({block:'start'});
      }
    } catch (failure) {
      if (own === generation) error.hidden = false;
    } finally {
      clearTimeout(timeout);
      if (own === generation) root.removeAttribute('aria-busy');
    }
  }
  root.addEventListener('click', event => {
    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const filter = event.target.closest('[data-tool-filter]');
    const row = event.target.closest('[data-tool-id]');
    if (filter || row) {
      event.preventDefault();
      load(row ? row.href : urlForFilter(filter.dataset.toolFilter), 'push', !!row);
      return;
    }
    const summary = event.target.closest('.tool-group > summary');
    if (summary) {
      event.preventDefault();
      const group = summary.parentElement, open = !group.open;
      root.querySelectorAll('.tool-group').forEach(other => { other.open = other === group && open; });
    }
    const more = event.target.closest('[data-tool-more]');
    if (more) {
      const group = more.closest('.tool-group');
      if (expanded.has(group.dataset.category)) expanded.delete(group.dataset.category);
      else expanded.add(group.dataset.category);
      limit(group);
    }
    if (event.target.closest('[data-tool-close]')) {
      cancel();
      root.classList.remove('tool-detail-open');
      root.classList.add('tool-detail-closed');
      const selected = root.querySelector('.tool-row.is-selected');
      if (selected) { selected.closest('.tool-group').open = true; selected.hidden = false; selected.focus({preventScroll:true}); if (mobile.matches) selected.scrollIntoView({block:'center'}); }
      const url = new URL(location.href); url.searchParams.delete('ferramenta'); history.replaceState({}, '', url);
    }
    if (event.target.closest('[data-tools-retry]') && retry) load(retry.target, retry.mode, retry.focus);
  });
  query.addEventListener('input', () => {
    cancel();
    debounce = setTimeout(() => load(urlForFilter(form.elements.status.value), 'replace'), 250);
  });
  form.addEventListener('submit', event => { event.preventDefault(); load(urlForFilter(form.elements.status.value), 'replace'); });
  document.addEventListener('click', event => {
    root.querySelectorAll('.tool-menu[open]').forEach(menu => { if (!menu.contains(event.target)) menu.open = false; });
  });
  root.addEventListener('keydown', event => {
    if (event.key === 'Escape') root.querySelectorAll('.tool-menu[open]').forEach(menu => { menu.open = false; menu.querySelector('summary').focus(); });
  });
  window.addEventListener('popstate', () => load(location.href, 'none'));
  enhance(root.querySelector('#tool-results'));
})();
