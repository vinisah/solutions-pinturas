/* Lists opt in explicitly. Move the existing controls so handlers, tokens and IDs
   stay attached. Opening a record never submits a form or calls an endpoint. */
(() => {
  'use strict';
  const main = document.getElementById('main');
  if (!main) return;
  const node = (tag, cls, text) => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined) el.textContent = text;
    return el;
  };
  const cleanText = element => {
    const copy = element.cloneNode(true);
    copy.querySelectorAll('.ui-table-label,.sr-only,.avatar,script,style,input').forEach(e => e.remove());
    return copy.textContent.replace(/\s+/g, ' ').trim();
  };
  function enhance(table) {
    if (table.dataset.uiReady) return;
    // Form grids and merged/hierarchical rows retain their original structure.
    const headers = Array.from(table.querySelectorAll('thead th'));
    const rows = Array.from(table.querySelectorAll('tbody > tr'));
    if (!headers.length || table.querySelectorAll('thead tr').length !== 1 || !rows.length) return;
    if (table.closest('form') || table.querySelector('input:not([type="hidden"]),select,textarea')) return;
    if (rows.length === 1 && rows[0].cells.length === 1 && rows[0].cells[0].colSpan > 1) {
      const empty = node('div','empty-state');
      const cell = rows[0].cells[0];
      while (cell.firstChild) empty.append(cell.firstChild);
      table.dataset.uiReady = '1';
      table.hidden = true;
      table.classList.add('ui-source-table');
      table.insertAdjacentElement('afterend',empty);
      table.parentElement.removeAttribute('tabindex');
      return;
    }
    if (rows.some(row => row.cells.length !== headers.length || Array.from(row.cells).some(c => c.colSpan !== 1 || c.rowSpan !== 1))) return;
    if (table.querySelector('tbody[id]') && main.querySelector('[data-live-filter]')) return;
    const primary = Number(table.dataset.uiPrimary);
    const meta = Number(table.dataset.uiMeta);
    const status = Number(table.dataset.uiStatus);
    if (!Number.isInteger(primary) || primary < 0 || primary >= headers.length) return;
    const labels = headers.map(h => h.textContent.trim());
    const list = node('div','ui-record-list ui-generated-list');
    const heading = node('div','ui-list-columns');
    heading.setAttribute('aria-hidden','true');
    [labels[primary],labels[meta] || 'Informações',labels[status] || '', ''].forEach(t => heading.append(node('span','',t)));
    list.append(heading);
    rows.forEach(row => {
      const cells = Array.from(row.cells);
      const record = node('details','ui-record');
      const summary = node('summary','ui-record-summary');
      const title = node('span','ui-record-title');
      title.append(node('strong','',cleanText(cells[primary])));
      const subtitle = table.hasAttribute('data-ui-subtitle') ? Number(table.dataset.uiSubtitle) : (primary !== 0 ? 0 : -1);
      if (subtitle >= 0 && cells[subtitle]) title.append(node('small','',`${labels[subtitle]}: ${cleanText(cells[subtitle])}`));
      const metadata = node('span','ui-record-meta');
      if (table.hasAttribute('data-ui-quantity')) metadata.classList.add('ui-quantity');
      if (meta >= 0 && cells[meta]) {
        metadata.append(node('strong','',cleanText(cells[meta])));
        const submeta = table.hasAttribute('data-ui-submeta') ? Number(table.dataset.uiSubmeta) : -1;
        metadata.append(node('small','',submeta >= 0 && cells[submeta] ? `${labels[submeta]}: ${cleanText(cells[submeta])}` : labels[meta]));
      }
      const statusCell = node('span','ui-status-cell');
      if (status >= 0 && cells[status]) {
        const badge = cells[status].querySelector('.bs,.badge-status');
        // Summary contains presentation only: never cloned inputs or buttons.
        if (badge) {
          const displayBadge = node('span',badge.className,cleanText(badge));
          statusCell.append(displayBadge);
        } else statusCell.textContent = cleanText(cells[status]);
      }
      const arrow = node('span','ui-expand');
      const icon = node('i','fa fa-chevron-down');
      icon.setAttribute('aria-hidden','true');
      arrow.append(icon);
      summary.append(title,metadata,statusCell,arrow);
      const body = node('div','ui-record-body');
      const facts = node('dl','ui-facts');
      const actions = node('div','ui-actions');
      cells.forEach((cell,index) => {
        cell.querySelectorAll('.ui-table-label').forEach(label => label.remove());
        const isAction = /aç[õo]es/i.test(labels[index]) || (!labels[index] && cell.querySelector('a,button'));
        const destination = isAction ? actions : node('dd');
        while (cell.firstChild) destination.append(cell.firstChild);
        if (!isAction) {
          const fact = node('div');
          fact.append(node('dt','',labels[index] || 'Informação'),destination);
          facts.append(fact);
        }
      });
      // Add visible names to existing icon-only actions without changing behavior.
      actions.querySelectorAll('a.tbl-action,button.tbl-action').forEach(action => {
        const label = action.getAttribute('title');
        if (label && !action.textContent.trim()) action.append(node('span','ui-action-label',label));
      });
      body.append(facts);
      if (actions.childNodes.length) body.append(actions);
      record.append(summary,body);
      list.append(record);
    });
    table.dataset.uiReady = '1';
    table.hidden = true;
    table.classList.add('ui-source-table');
    table.insertAdjacentElement('afterend',list);
    const wrapper = table.parentElement;
    wrapper.querySelectorAll(':scope > .table-scroll-hint').forEach(hint => { hint.hidden = true; });
    wrapper.removeAttribute('tabindex');
    if (/rolagem|tabela/i.test(wrapper.getAttribute('aria-label') || '')) wrapper.setAttribute('aria-label','Lista com detalhes');
  }
  main.querySelectorAll('table[data-ui-records]').forEach(enhance);
  // Async search may insert a new opt-in list, without reprocessing existing rows.
  const observer = new MutationObserver(changes => {
    changes.forEach(change => change.addedNodes.forEach(added => {
      if (added.nodeType !== Node.ELEMENT_NODE) return;
      if (added.matches('table[data-ui-records]')) enhance(added);
      added.querySelectorAll('table[data-ui-records]').forEach(enhance);
    }));
  });
  observer.observe(main,{childList:true,subtree:true});
})();
