/* Busca progressiva: o formulário GET e os filtros funcionam também sem JS. */
(() => {
  'use strict';
  const root = document.getElementById('stock-browser');
  if (!root) return;
  const form = root.querySelector('#stock-search');
  const query = form.elements.filtro;
  const error = root.querySelector('#stock-network-error');
  let generation = 0, controller = null, debounce = null, retry = null, composing = false;

  function target(situation) {
    const url = new URL(root.dataset.url, location.origin);
    if (query.value.trim()) url.searchParams.set('filtro', query.value.trim());
    if (situation) url.searchParams.set('situacao', situation);
    return url;
  }
  function controls(result) {
    const counts = JSON.parse(result.dataset.counts);
    form.elements.situacao.value = result.dataset.situation;
    query.value = result.dataset.query;
    root.querySelectorAll('[data-stock-filter]').forEach(link => {
      link.href = target(link.dataset.stockFilter);
      link.querySelector('[data-stock-count]').textContent = counts[link.dataset.stockFilter];
      if (link.dataset.stockFilter === result.dataset.situation) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    });
    const badge = document.getElementById('filters-active-badge');
    if (badge) badge.style.display = result.dataset.situation ? 'inline-flex' : 'none';
  }
  function cancel() {
    generation++;
    clearTimeout(debounce);
    if (controller) controller.abort();
    root.removeAttribute('aria-busy');
  }
  async function load(url, mode = 'replace') {
    cancel();
    const own = generation;
    const active = new AbortController();
    controller = active;
    const timeout = setTimeout(() => active.abort(), 20000);
    retry = {url, mode};
    error.hidden = true;
    root.setAttribute('aria-busy', 'true');
    try {
      const response = await fetch(url, {headers: {'X-Stock-Fragment': '1'}, credentials: 'same-origin', signal: active.signal, cache: 'no-store'});
      if (own !== generation) return;
      if (response.redirected) { location.assign(response.url); return; }
      if (!response.ok) throw new Error('Falha na consulta');
      const html = await response.text();
      if (own !== generation) return;
      const result = new DOMParser().parseFromString(html, 'text/html').getElementById('stock-results');
      if (!result) throw new Error('Resposta incompleta');
      // Valida metadados antes de substituir uma lista utilizável.
      JSON.parse(result.dataset.counts);
      root.querySelector('#stock-results').replaceWith(result);
      controls(result);
      if (mode !== 'none') history[mode === 'push' ? 'pushState' : 'replaceState']({}, '', url);
    } catch (failure) {
      if (own === generation) error.hidden = false;
    } finally {
      clearTimeout(timeout);
      if (own === generation) root.removeAttribute('aria-busy');
    }
  }
  root.addEventListener('click', event => {
    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const filter = event.target.closest('[data-stock-filter]');
    const clear = event.target.closest('[data-stock-clear]');
    if (filter || clear) {
      event.preventDefault();
      load(clear ? clear.href : target(filter.dataset.stockFilter), 'push');
    }
    if (event.target.closest('[data-stock-retry]') && retry) load(retry.url, retry.mode);
  });
  function search() {
    cancel();
    if (!composing) debounce = setTimeout(() => load(target(form.elements.situacao.value)), 250);
  }
  query.addEventListener('input', search);
  query.addEventListener('compositionstart', () => { composing = true; cancel(); });
  query.addEventListener('compositionend', () => { composing = false; search(); });
  form.addEventListener('submit', event => { event.preventDefault(); load(target(form.elements.situacao.value)); });
  window.addEventListener('popstate', () => load(location.href, 'none'));
  controls(root.querySelector('#stock-results'));
})();
