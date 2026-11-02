/* Melhorias de consulta. Nenhum formulário de operação é enviado por este arquivo. */
(() => {
  'use strict';
  const normalize = text => text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLocaleLowerCase('pt-BR');
  document.querySelectorAll('[data-record-browser]').forEach(browser => {
    const search = browser.querySelector('[data-list-search]');
    if (!search) return;
    const input = search.querySelector('input');
    const records = Array.from(browser.querySelectorAll('[data-record]'));
    const texts = records.map(record => normalize(record.textContent));
    const count = search.querySelector('[role="status"]');
    const empty = browser.querySelector('.ui-search-empty');
    search.hidden = false;
    const filter = () => {
      const terms = normalize(input.value).trim().split(/\s+/).filter(Boolean);
      let visible = 0;
      records.forEach((record, index) => {
        record.hidden = !terms.every(term => texts[index].includes(term));
        if (!record.hidden) visible++;
      });
      count.textContent = `${visible} de ${records.length}`;
      if (empty) empty.hidden = visible > 0 || records.length === 0;
    };
    input.addEventListener('input', filter);
    filter();
  });

  // Somente tabelas de consulta com cabeçalho simples. Grades de preenchimento,
  // células mescladas e relatórios para impressão conservam sua apresentação.
  const pages = new Set(['pedidos','manutencoes','diarios','diario_pendencias','setores',
    'obra_setores','componentes','cadastros_kits','kit_movimentacoes','relatorios','documentos',
    'setup','lixeira','funcionarios_desligados','historico_funcionarios','historico_obras',
    'historico_movimentacoes','historico_diarios','historico_setores','funcionarios_recuperacoes']);
  if (pages.has(document.body.dataset.page)) {
    document.querySelectorAll('main table').forEach(table => {
      const headers = Array.from(table.querySelectorAll('thead th'));
      if (!headers.length || table.querySelectorAll('thead tr').length !== 1) return;
      const rows = Array.from(table.querySelectorAll('tbody tr'));
      if (rows.some(row => Array.from(row.cells).some(cell => cell.rowSpan > 1))) return;
      rows.forEach(row => {
        if (row.cells.length !== headers.length || Array.from(row.cells).some(cell => cell.colSpan > 1)) return;
        Array.from(row.cells).forEach((cell, index) => {
          const label = document.createElement('span');
          label.className = 'ui-table-label';
          label.setAttribute('aria-hidden', 'true');
          label.textContent = headers[index].textContent.trim();
          cell.prepend(label);
        });
      });
      table.classList.add('ui-record-table');
    });
  }
  let printState = [];
  window.addEventListener('beforeprint', () => {
    if (printState.length) return;
    printState = Array.from(document.querySelectorAll('.ui-record:not([hidden])')).map(record => [record, record.open]);
    printState.forEach(([record]) => { record.open = true; });
  });
  window.addEventListener('afterprint', () => {
    printState.forEach(([record, open]) => { record.open = open; });
    printState = [];
  });
})();
