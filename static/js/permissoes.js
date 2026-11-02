(() => {
  'use strict';
  const form = document.getElementById('access-form');
  if (!form) return;
  const inputs = [...form.querySelectorAll('[data-permission]')];
  const panels = [...form.querySelectorAll('[data-panel]')];
  const buttons = [...form.querySelectorAll('[data-module]')];
  const picker = form.querySelector('#access-module-picker');
  const role = form.querySelector('#usuario-role');
  const editor = form.querySelector('[data-permissions-editor]');
  const adminPanel = form.querySelector('.access-admin');
  const status = form.querySelector('[data-change-status]');
  let active = (panels.find(panel => panel.querySelector('input:checked')) || panels[0]).dataset.panel;

  function normalize() {
    // The server supplies the transitive dependencies from its own policy.
    const included = new Set(inputs.filter(input => input.checked)
      .flatMap(input => (input.dataset.inclui || '').split(' ').filter(Boolean)));
    inputs.forEach(input => {
      const required = included.has(input.dataset.permission);
      if (required) input.checked = true;
      input.disabled = required;
      input.closest('label').querySelector('[data-included]').hidden = !required;
    });
  }

  function snapshot() {
    return new Map([...form.elements].filter(field => field.name &&
      !['csrf_token', 'operacao_token', 'versao'].includes(field.name))
      .map(field => [field.name, field.type === 'checkbox' ? field.checked : field.value]));
  }
  normalize();
  const baseline = snapshot();

  function updateStatus() {
    const changes = [...snapshot()].filter(([key, value]) => baseline.get(key) !== value).length;
    status.textContent = changes ? `${changes} ${changes === 1 ? 'alteração pendente' : 'alterações pendentes'}` : 'Nenhuma alteração pendente';
    status.toggleAttribute('data-dirty', changes > 0);
  }

  function updateAccount() {
    const name = form.querySelector('#usuario-nome').value.trim();
    form.querySelector('[data-account-name]').textContent = name || 'Novo usuário';
    form.querySelector('[data-avatar]').textContent = (name[0] || 'U').toLocaleUpperCase('pt-BR');
    form.querySelector('[data-account-status]').textContent = form.querySelector('#usuario-ativo').value === '1' ? 'Ativa' : 'Inativa';
  }

  function render() {
    const admin = role.value === 'admin';
    adminPanel.hidden = !admin;
    editor.hidden = admin;
    panels.forEach(panel => {
      const module = panel.dataset.panel;
      const checks = [...panel.querySelectorAll('[data-permission]')];
      const selected = checks.filter(input => input.checked);
      panel.hidden = module !== active;
      form.querySelector(`[data-count="${module}"]`).textContent = `${selected.length}/${checks.length}`;
      const option = [...picker.options].find(item => item.value === module);
      option.textContent = `${panel.dataset.name} · ${selected.length}/${checks.length}`;
      panel.querySelector('.access-effective').hidden = false;
      panel.querySelector('[data-effective]').textContent = selected.length
        ? selected.map(input => input.getAttribute('aria-label').split(' — ')[0]).join(' · ')
        : 'Nenhuma permissão concedida neste módulo.';
    });
    buttons.forEach(button => button.setAttribute('aria-pressed', String(button.dataset.module === active)));
    picker.value = active;
    updateAccount();
    updateStatus();
  }

  function select(module) {
    if (!panels.some(panel => panel.dataset.panel === module)) return;
    active = module;
    render();
  }
  buttons.forEach(button => button.addEventListener('click', () => select(button.dataset.module)));
  picker.addEventListener('change', () => select(picker.value));
  form.addEventListener('change', event => {
    if (event.target.matches('[data-permission]')) normalize();
    render();
  });
  form.addEventListener('input', () => { updateAccount(); updateStatus(); });
  form.addEventListener('invalid', event => {
    const details = event.target.closest('details');
    if (details) details.open = true;
  }, true);
  // Hidden modules keep their fields. Disabled dependencies are restored by the server.
  form.addEventListener('submit', normalize);
  form.dataset.enhanced = 'true';
  form.querySelector('.access-modules').hidden = false;
  form.querySelector('.access-mobile-picker').hidden = false;
  render();
})();
