/* Melhorias locais: o formulário inteiro também funciona sem JavaScript. */
(() => {
  'use strict';
  const form = document.getElementById('epi-delivery-form');
  if (!form) return;
  const query = document.getElementById('epi-picker-query');
  const rows = [...form.querySelectorAll('[data-picker-row]')];
  const amounts = [...form.querySelectorAll('[data-delivery-quantity]')];
  const count = document.getElementById('epi-selected-count');
  const normalize = value => value.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  if (query) {
    form.querySelector('[data-picker-search]').hidden = false;
    query.addEventListener('input', () => {
      const terms = normalize(query.value).split(/\s+/).filter(Boolean);
      rows.forEach(row => { row.hidden = !terms.every(t => normalize(row.dataset.search).includes(t)); });
    });
  }
  if (count) {
    const update = () => { count.textContent = amounts.filter(i => Number(i.value) > 0).length + ' tipo(s) selecionado(s), incluindo itens fora da busca.'; };
    amounts.forEach(input => input.addEventListener('input', update));
    update();
  }
})();
