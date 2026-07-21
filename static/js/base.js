// ── Escape de dados dinâmicos antes de innerHTML ─────────
// Dados do banco (produto, nome, etc.) podem conter HTML; sem escape
// um valor tipo <img src=x onerror=...> executaria (stored XSS).
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, function(c) {
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
  });
}

// ── Mobile sidebar ───────────────────────────────────────
function toggleSidebar() {
  document.querySelector('.sidebar').classList.toggle('open');
  document.getElementById('sb-overlay').classList.toggle('open');
}
function closeSidebar() {
  document.querySelector('.sidebar').classList.remove('open');
  document.getElementById('sb-overlay').classList.remove('open');
}
document.addEventListener('DOMContentLoaded', function() {
  var ham = document.getElementById('hamburger-btn');
  if (ham && !ham._bound) {
    ham._bound = true;
    ham.addEventListener('click', function(e) {
      e.preventDefault();
      toggleSidebar();
    });
    ham.addEventListener('touchstart', function(e) {
      e.preventDefault();
      toggleSidebar();
    }, { passive: false });
  }
});
document.querySelectorAll('.sb-link').forEach(function(el) {
  el.addEventListener('click', function() {
    if (window.innerWidth <= 768) closeSidebar();
  });
});

// ── Topbar date ──────────────────────────────────────────
(function() {
  const today = new Date();
  const dias  = ['Domingo','Segunda-feira','Terça-feira','Quarta-feira','Quinta-feira','Sexta-feira','Sábado'];
  const meses = ['janeiro','fevereiro','março','abril','maio','junho','julho','agosto','setembro','outubro','novembro','dezembro'];
  const el = document.getElementById('topbar-date');
  if (el) el.textContent = dias[today.getDay()] + ', ' + today.getDate() + ' de ' + meses[today.getMonth()] + ' de ' + today.getFullYear();
})();

// ── Delete modal (dupla confirmação) ─────────────────────
var deleteUrl      = '';
var deleteItemName = '';

function confirmarExclusao(url, nome, titulo) {
  if (!url || !nome) { console.warn('confirmarExclusao: url ou nome ausente'); return; }
  deleteUrl      = url;
  deleteItemName = nome;
  document.getElementById('del-modal-title').textContent = titulo || 'Excluir item?';
  document.getElementById('del-modal-sub').textContent   = 'Tem certeza que deseja excluir "' + nome + '"?';
  document.getElementById('del-modal').classList.add('open');
}
function delStep2() {
  document.getElementById('del-modal').classList.remove('open');
  document.getElementById('del-modal-2-sub').textContent = '"' + deleteItemName + '" será removido permanentemente.';
  document.getElementById('del-form').action = deleteUrl;
  document.getElementById('del-modal-2').classList.add('open');
}
(function() {
  const m1 = document.getElementById('del-modal');
  if (m1) m1.addEventListener('click', function(e) {
    if (e.target === this) this.classList.remove('open');
  });
  const m2 = document.getElementById('del-modal-2');
  if (m2) m2.addEventListener('click', function(e) {
    if (e.target === this) this.classList.remove('open');
  });
})();

// ── Contexto da página (injetado pelo Flask via window.PAGE_ENDPOINT) ───
const PAGE_ENDPOINT = window.PAGE_ENDPOINT || '';

// ── PANELS — abrir/fechar dropdowns da topbar ────────────
let currentOpenPanel = null;

function togglePanel(panelId, anchorEl) {
  const panel = document.getElementById(panelId);
  if (!panel) { console.warn('togglePanel: panel ' + panelId + ' não encontrado'); return; }
  if (currentOpenPanel && currentOpenPanel !== panel) {
    currentOpenPanel.style.display = 'none';
    currentOpenPanel = null;
  }
  if (panel.style.display === 'none' || !panel.style.display) {
    const rect = anchorEl.getBoundingClientRect();
    panel.style.right = (window.innerWidth - rect.right) + 'px';
    if (panelId === 'novo-panel')         fillNovoPanel(panel);
    else if (panelId === 'filters-panel') fillFiltersPanel(panel);
    else if (panelId === 'bell-panel')    fillBellPanel(panel);
    panel.style.display = 'block';
    currentOpenPanel = panel;
  } else {
    panel.style.display = 'none';
    currentOpenPanel = null;
  }
}

document.addEventListener('click', function(e) {
  if (!currentOpenPanel) return;
  const triggers = ['filters-btn','novo-btn','bell-btn'];
  const clickedTrigger = triggers.some(id => {
    const el = document.getElementById(id);
    return el && el.contains(e.target);
  });
  if (!clickedTrigger && !currentOpenPanel.contains(e.target)) {
    currentOpenPanel.style.display = 'none';
    currentOpenPanel = null;
  }
});

// ── FILTROS — dropdown contextual ────────────────────────
const FILTERS_CFG = {
  ferramentas: {
    groups: [{
      label: 'Status', param: 'status',
      opts: [{v:'',l:'Todos'},{v:'Disponível',l:'Disponível'},{v:'Em Uso',l:'Em Uso'},{v:'Manutenção',l:'Manutenção'}]
    }]
  },
  obras: {
    groups: [{
      label: 'Status', param: 'status',
      opts: [{v:'',l:'Todas'},{v:'Orçamento',l:'Orçamento'},{v:'Em Andamento',l:'Em Andamento'},{v:'Concluída',l:'Concluída'},{v:'Cancelada',l:'Cancelada'}]
    }]
  },
  movimentacoes: {
    groups: [{
      label: 'Status', param: 'status',
      opts: [{v:'',l:'Todas'},{v:'Ativa',l:'Ativa'},{v:'Concluída',l:'Concluída'}]
    }]
  },
  funcionarios: {
    groups: [{
      label: 'Status', param: 'filtro',
      opts: [{v:'',l:'Todos'},{v:'Ativo',l:'Ativo'},{v:'Férias',l:'Férias'},{v:'Afastado',l:'Afastado'},{v:'Inativo',l:'Inativo'}]
    }]
  },
  kits: {
    groups: [{
      label: 'Status', param: 'status',
      opts: [{v:'',l:'Todos'},{v:'Disponível',l:'Disponível'},{v:'Em Campo',l:'Em Campo'}]
    }]
  }
};

function _urlParam(p) { return new URLSearchParams(location.search).get(p) || ''; }
function _buildUrl(param, value) {
  const u = new URL(location.href);
  if (value) u.searchParams.set(param, value); else u.searchParams.delete(param);
  return u.pathname + u.search;
}

function fillFiltersPanel(panel) {
  const cfg = FILTERS_CFG[PAGE_ENDPOINT];
  if (!cfg) {
    panel.innerHTML = '<div class="search-empty" style="padding:16px">Sem filtros para esta página.</div>';
    return;
  }
  let html = '<div class="td-header">Filtros</div>';
  cfg.groups.forEach(function(g) {
    const cur = _urlParam(g.param);
    html += '<div class="td-filter-group"><span class="td-filter-label">' + g.label + '</span><div class="td-filter-chips">';
    g.opts.forEach(function(opt) {
      const active = cur === opt.v ? ' active' : '';
      html += '<a href="' + _buildUrl(g.param, opt.v) + '" class="td-chip' + active + '">' + opt.l + '</a>';
    });
    html += '</div></div>';
  });
  panel.innerHTML = html;
  const anyActive = cfg.groups.some(g => _urlParam(g.param) !== '');
  const badge = document.getElementById('filters-active-badge');
  if (badge) badge.style.display = anyActive ? 'inline-flex' : 'none';
}

document.addEventListener('DOMContentLoaded', function() {
  const cfg = FILTERS_CFG[PAGE_ENDPOINT];
  if (cfg) {
    const anyActive = cfg.groups.some(g => _urlParam(g.param) !== '');
    const badge = document.getElementById('filters-active-badge');
    if (badge && anyActive) badge.style.display = 'inline-flex';
  }
});

// ── + NOVO — dropdown de cadastros ───────────────────────
const NOVO_ACTIONS = [
  {l:'Novo Pedido',        ic:'fa-cart-shopping',  url:'/pedidos/novo',       ep:'pedidos'},
  {l:'Nova Ferramenta',    ic:'fa-wrench',         url:'/ferramentas/nova',   ep:'ferramentas'},
  {l:'Nova Movimentação',  ic:'fa-right-left',     url:'/movimentacoes/nova', ep:'movimentacoes'},
  {l:'Novo Kit',           ic:'fa-box-open',       url:'/kits/novo',          ep:'kits'},
  {l:'Novo Item Estoque',  ic:'fa-warehouse',      url:'/estoque/novo',       ep:'estoque'},
  {l:'Nova Obra',          ic:'fa-hard-hat',       url:'/obras/nova',         ep:'obras'},
  {l:'Novo Funcionário',   ic:'fa-user-plus',      url:'/funcionarios/novo',  ep:'funcionarios'},
];

function fillNovoPanel(panel) {
  let html = '<div class="td-header">Criar Novo</div>';
  NOVO_ACTIONS.forEach(function(a) {
    const isCtx = PAGE_ENDPOINT === a.ep;
    html += '<a href="' + a.url + '" class="td-item">'
          + '<i class="fa ' + a.ic + '"></i>'
          + '<span style="flex:1">' + a.l + '</span>'
          + (isCtx ? '<span style="font-size:9.5px;background:var(--amber);color:#000;padding:1px 7px;border-radius:10px;font-weight:700">AQUI</span>' : '')
          + '</a>';
  });
  panel.innerHTML = html;
}

// ── BELL — central de notificações ───────────────────────
let _bellLoaded = false;

function fillBellPanel(panel) {
  if (!_bellLoaded) {
    panel.innerHTML = '<div class="td-header">Notificações</div>'
      + '<div class="search-loading"><i class="fa fa-spinner fa-spin"></i> Carregando...</div>';
  }
  fetch('/api/notificacoes')
    .then(function(response) {
      if (!response.ok) throw new Error('HTTP ' + response.status);
      return response.json();
    })
    .then(function(data) {
      _bellLoaded = true;
      const notifs = data.notificacoes || [];
      if (notifs.length === 0) {
        panel.innerHTML = '<div class="td-header">Notificações</div>'
          + '<div class="search-empty"><i class="fa fa-circle-check" style="color:var(--green)"></i>Tudo em dia!</div>';
      } else {
        let html = '<div class="td-header">Notificações '
          + '<span style="background:var(--red);color:#fff;border-radius:10px;padding:1px 7px;font-size:10px;margin-left:6px">' + notifs.length + '</span></div>';
        notifs.forEach(function(notif) {
          html += '<div class="td-notif"><div class="td-notif-icon ' + esc(notif.color) + '"><i class="fa ' + esc(notif.icon) + '"></i></div>'
            + '<div class="td-notif-msg">' + esc(notif.msg) + '</div></div>';
        });
        panel.innerHTML = html;
      }
    })
    .catch(function(err) {
      console.error('Erro ao carregar notificações:', err);
      panel.innerHTML = '<div class="td-header">Notificações</div>'
        + '<div class="search-empty">Erro ao carregar notificações. Tente novamente.</div>';
    });
}

function _loadBellBadge() {
  fetch('/api/notificacoes')
    .then(function(response) {
      if (!response.ok) throw new Error('HTTP ' + response.status);
      return response.json();
    })
    .then(function(data) {
      const n = (data.notificacoes || []).length;
      const badge = document.getElementById('bell-badge');
      if (badge && n > 0) {
        badge.textContent = n > 9 ? '9+' : n;
        badge.style.display = 'inline-flex';
      }
    })
    .catch(function(err) { console.error('Erro ao carregar badge de notificações:', err); });
}

// ── SEARCH — busca global ─────────────────────────────────
const SEARCH_DICA = '<div class="search-empty"><i class="fa fa-magnifying-glass"></i>Digite pelo menos 2 caracteres para buscar</div>';

function openSearch() {
  document.getElementById('search-overlay').classList.add('open');
  setTimeout(function() { document.getElementById('search-input').focus(); }, 40);
}

function closeSearch() {
  document.getElementById('search-overlay').classList.remove('open');
  document.getElementById('search-input').value = '';
  document.getElementById('search-results').innerHTML = SEARCH_DICA;
  _searchIdx = -1;
}

const TYPE_LABELS = {
  ferramenta: 'Ferramentas', estoque: 'Estoque', obra: 'Obras',
  funcionario: 'Funcionários', diario: 'Diários de Obra'
};
let _searchTimer;
let _searchAbort = null;   // cancela o fetch anterior
let _searchSeq   = 0;      // ignora resposta que chega fora de ordem
let _searchIdx   = -1;     // item ativo na navegação por teclado

// Mesma quebra em palavras do backend (_fts_query): \w do JS é só ASCII, então
// vai de \p{L}\p{N} para não picotar "João" no acento.
function _searchTokens(q) {
  return (q || '').split(/[^\p{L}\p{N}_]+/u).filter(Boolean);
}

function _fold(s) {
  return s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
}

// Destaca o trecho casado sem depender de acento/caixa: dobra o texto e guarda
// o índice de origem de cada caractere dobrado, para recortar o ORIGINAL depois
// (dobrar direto devolveria "Joao" na tela no lugar de "João").
function _highlight(texto, tokens) {
  const s = String(texto == null ? '' : texto);
  if (!s) return '';
  let folded = '';
  const mapa = [];
  for (let i = 0; i < s.length; i++) {
    const f = _fold(s[i]);
    for (let j = 0; j < f.length; j++) mapa.push(i);
    folded += f;
  }
  const faixas = [];
  tokens.forEach(function(t) {
    const ft = _fold(t);
    if (!ft) return;
    let de = 0, at;
    while ((at = folded.indexOf(ft, de)) !== -1) {
      faixas.push([mapa[at], mapa[at + ft.length - 1] + 1]);
      de = at + ft.length;
    }
  });
  if (!faixas.length) return esc(s);
  faixas.sort(function(a, b) { return a[0] - b[0]; });
  const juntas = [];
  faixas.forEach(function(f) {
    const ult = juntas[juntas.length - 1];
    if (ult && f[0] <= ult[1]) ult[1] = Math.max(ult[1], f[1]);
    else juntas.push([f[0], f[1]]);
  });
  let html = '', pos = 0;
  juntas.forEach(function(f) {
    html += esc(s.slice(pos, f[0])) + '<mark>' + esc(s.slice(f[0], f[1])) + '</mark>';
    pos = f[1];
  });
  return html + esc(s.slice(pos));
}

function _searchItens() {
  return document.querySelectorAll('#search-results .search-item');
}

function _searchMove(delta) {
  const itens = _searchItens();
  if (!itens.length) return;
  _searchIdx = (_searchIdx + delta + itens.length) % itens.length;
  itens.forEach(function(el, i) {
    const ativo = (i === _searchIdx);
    el.classList.toggle('is-active', ativo);
    el.setAttribute('aria-selected', ativo ? 'true' : 'false');
  });
  itens[_searchIdx].scrollIntoView({block: 'nearest'});
}

function _searchAbrirAtivo() {
  const itens = _searchItens();
  if (!itens.length) return false;
  itens[_searchIdx >= 0 ? _searchIdx : 0].click();
  return true;
}

function _doSearch(q) {
  // Sem isso, digitando rápido a resposta de "fura" pode chegar depois da de
  // "furad" e sobrescrever o resultado mais novo. O debounce disfarça, não cura.
  if (_searchAbort) _searchAbort.abort();
  _searchAbort = new AbortController();
  const seq = ++_searchSeq;
  fetch('/api/search?q=' + encodeURIComponent(q), {signal: _searchAbort.signal})
    .then(function(response) {
      if (!response.ok) throw new Error('HTTP ' + response.status);
      return response.json();
    })
    .then(function(data) {
      if (seq !== _searchSeq) return;   // chegou atrasada — descarta
      const results = data.results || [];
      const alvo = document.getElementById('search-results');
      if (results.length === 0) {
        alvo.innerHTML =
          '<div class="search-empty"><i class="fa fa-magnifying-glass"></i>Nenhum resultado para <strong>"' + esc(q) + '"</strong></div>';
        _searchIdx = -1;
        return;
      }
      // Se houve correção de digitação, destaca pelo termo CORRIGIDO — senão o
      // trecho casado ("acrilica") não bate com o que a pessoa digitou ("acrilca").
      const tokens = _searchTokens(data.correcao ? data.correcao.para : q);
      const groups = {};
      results.forEach(function(row) {
        if (!groups[row.type]) groups[row.type] = [];
        groups[row.type].push(row);
      });
      let html = '';
      if (data.correcao) {
        html += '<div class="search-correcao">Nenhum resultado para <strong>"' + esc(data.correcao.de)
          + '"</strong> — mostrando <strong>"' + esc(data.correcao.para) + '"</strong></div>';
      }
      Object.entries(groups).forEach(function(entry) {
        const type = entry[0], items = entry[1];
        html += '<div class="search-category">' + (TYPE_LABELS[type] || esc(type)) + '</div>';
        items.forEach(function(item) {
          html += '<a href="' + esc(item.url) + '" class="search-item" role="option" aria-selected="false" onclick="closeSearch()">'
            + '<i class="fa ' + esc(item.icon) + '"></i>'
            + '<div><div class="search-item-label">' + _highlight(item.label, tokens) + '</div>'
            + (item.sub ? '<div class="search-item-sub">' + _highlight(item.sub, tokens) + '</div>' : '')
            + '</div></a>';
        });
      });
      // O corte era silencioso: 20 resultados e nenhum aviso de que havia mais.
      const total = data.total || results.length;
      if (total > results.length) {
        html += '<div class="search-more">Mostrando ' + results.length + ' de ' + total
          + ' resultados — refine a busca para ver os demais</div>';
      }
      alvo.innerHTML = html;
      _searchIdx = -1;
      _searchMove(1);   // já deixa o primeiro ativo: Enter direto navega
    })
    .catch(function(err) {
      if (err.name === 'AbortError') return;   // cancelada pela tecla seguinte
      console.error('Erro na busca:', err);
      document.getElementById('search-results').innerHTML =
        '<div class="search-empty">Erro na busca. Tente novamente.</div>';
    });
}

document.addEventListener('DOMContentLoaded', function() {
  _loadBellBadge();

  var inp = document.getElementById('search-input');
  if (inp) {
    inp.addEventListener('input', function() {
      clearTimeout(_searchTimer);
      var q = this.value.trim();
      if (q.length < 2) {
        if (_searchAbort) _searchAbort.abort();
        _searchSeq++;   // invalida resposta em voo
        document.getElementById('search-results').innerHTML = SEARCH_DICA;
        _searchIdx = -1;
        return;
      }
      document.getElementById('search-results').innerHTML =
        '<div class="search-loading"><i class="fa fa-spinner fa-spin"></i> Buscando...</div>';
      _searchTimer = setTimeout(function() { _doSearch(q); }, 300);
    });
    // Ctrl+K abre a barra, mas até aqui só dava para clicar no resultado —
    // teclado é o ponto do atalho.
    inp.addEventListener('keydown', function(e) {
      if (e.key === 'Escape')          { closeSearch(); return; }
      if (e.key === 'ArrowDown')       { e.preventDefault(); _searchMove(1);  return; }
      if (e.key === 'ArrowUp')         { e.preventDefault(); _searchMove(-1); return; }
      if (e.key === 'Enter')           { if (_searchAbrirAtivo()) e.preventDefault(); }
    });
  }
});

// ── COMBOBOX PESQUISÁVEL (select.js-searchable) ──────────
// <select> nativo só pula pela 1ª letra — achar "Lixadeira 9" numa lista longa
// obriga rolar de 1 a 9. Isto vira o select num campo que FILTRA em tempo real
// por qualquer parte do texto ("lix", "9", "deposito"), sem acento importar.
// O <select> continua no DOM (escondido) como fonte da verdade: o form envia o
// valor e o código existente que lê select.value segue funcionando.
function enhanceSearchable(root) {
  (root || document).querySelectorAll('select.js-searchable:not([data-ss])').forEach(function(sel) {
    sel.setAttribute('data-ss', '1');
    sel.style.display = 'none';

    var wrap = document.createElement('div');
    wrap.className = 'ss-wrap';
    var input = document.createElement('input');
    input.type = 'text';
    input.className = 'form-control ss-input';
    input.setAttribute('autocomplete', 'off');
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-expanded', 'false');
    input.placeholder = sel.getAttribute('data-placeholder') || 'Digite para filtrar...';
    var list = document.createElement('div');
    list.className = 'ss-list';
    list.style.display = 'none';
    wrap.appendChild(input);
    wrap.appendChild(list);
    sel.parentNode.insertBefore(wrap, sel.nextSibling);

    var opts = Array.from(sel.options).filter(function(o) { return o.value !== ''; });
    var idx = -1;

    function fecha() {
      if (list.style.display === 'none') return;
      list.style.display = 'none';
      input.setAttribute('aria-expanded', 'false');
      sincroniza();   // Escape/clique fora sem escolher: reverte o campo ao valor real
    }
    function sincroniza() {
      var o = sel.options[sel.selectedIndex];
      input.value = (o && o.value) ? o.textContent.trim() : '';
    }
    function escolhe(o) {
      sel.value = o.value;
      sel.dispatchEvent(new Event('change', {bubbles: true}));
      sincroniza();
      fecha();
    }
    function render(filtro) {
      var q = _fold(filtro.trim());
      list.innerHTML = '';
      var achados = opts.filter(function(o) { return !q || _fold(o.textContent).indexOf(q) !== -1; });
      if (!achados.length) {
        list.innerHTML = '<div class="ss-empty">Nada encontrado</div>';
      } else {
        achados.forEach(function(o) {
          var item = document.createElement('div');
          item.className = 'ss-item' + (o.disabled ? ' ss-disabled' : '');
          item.textContent = o.textContent.trim();
          if (!o.disabled) {
            item.addEventListener('mousedown', function(e) { e.preventDefault(); escolhe(o); });
          }
          list.appendChild(item);
        });
      }
      list.style.display = 'block';
      input.setAttribute('aria-expanded', 'true');
      idx = -1;
    }
    function ativos() { return Array.from(list.querySelectorAll('.ss-item:not(.ss-disabled)')); }
    function marca(items) { items.forEach(function(el, i) { el.classList.toggle('ss-active', i === idx); });
                            if (items[idx]) items[idx].scrollIntoView({block: 'nearest'}); }

    input.addEventListener('focus', function() { render(''); });
    input.addEventListener('input', function() { render(this.value); });
    input.addEventListener('keydown', function(e) {
      var items = ativos();
      if (e.key === 'Escape') { fecha(); return; }
      if (e.key === 'ArrowDown') { e.preventDefault(); if (list.style.display === 'none') render(input.value); idx = Math.min(idx + 1, items.length - 1); marca(items); return; }
      if (e.key === 'ArrowUp')   { e.preventDefault(); idx = Math.max(idx - 1, 0); marca(items); return; }
      if (e.key === 'Enter') {
        // Lista aberta: Enter ESCOLHE (o item ativo, ou o 1º se nenhum) — nunca
        // deixa o Enter borbulhar e submeter o form prematuramente.
        if (list.style.display !== 'none') {
          e.preventDefault();
          var alvo = items[idx] || items[0];
          if (alvo) alvo.dispatchEvent(new Event('mousedown'));
        }
        return;
      }
    });
    wrap._ssClose = fecha;   // um listener global (abaixo) fecha os abertos — não 1 por select
    // Se o value mudar por fora (ex.: botão remover zera o select), reflete no campo.
    sel.addEventListener('change', sincroniza);
    sincroniza();
  });
}
window.enhanceSearchable = enhanceSearchable;

// UM listener de clique-fora para TODAS as comboboxes (antes era 1 por select,
// que vazava a cada linha adicionada/removida). fecha() é idempotente.
document.addEventListener('click', function(e) {
  document.querySelectorAll('.ss-wrap').forEach(function(w) {
    if (w._ssClose && !w.contains(e.target)) w._ssClose();
  });
});

// ── FILTRO AO VIVO (lista de módulo) ─────────────────────
// A barra de busca menor da tela (ex.: Ferramentas) filtra as linhas da tabela
// conforme se digita — sem recarregar a página. Insensível a acento. Linhas de
// cabeçalho de grupo (data-group-header) somem quando o grupo fica vazio.
function _liveFilter(input) {
  var tbody = document.querySelector(input.getAttribute('data-live-filter'));
  if (!tbody) return;
  var q = _fold(input.value.trim());
  var rows = Array.from(tbody.children);
  var header = null, visiveisNoGrupo = 0, totalVisiveis = 0;
  rows.forEach(function(tr) {
    if (tr.hasAttribute('data-group-header')) {
      if (header) header.style.display = visiveisNoGrupo ? '' : 'none';
      header = tr; visiveisNoGrupo = 0; return;
    }
    if (tr.hasAttribute('data-nores')) { return; }
    var ok = !q || _fold(tr.textContent).indexOf(q) !== -1;
    tr.style.display = ok ? '' : 'none';
    if (ok) { visiveisNoGrupo++; totalVisiveis++; }
  });
  if (header) header.style.display = visiveisNoGrupo ? '' : 'none';
  // linha "nenhum resultado" (cria uma vez, reaproveita)
  var nores = tbody.querySelector('tr[data-nores]');
  if (!nores) {
    var cols = (tbody.previousElementSibling && tbody.previousElementSibling.querySelectorAll('th').length) || 1;
    nores = document.createElement('tr');
    nores.setAttribute('data-nores', '1');
    nores.innerHTML = '<td colspan="' + cols + '" style="text-align:center;padding:22px;color:var(--gray-400);font-size:13px">Nenhum resultado para o filtro.</td>';
    tbody.appendChild(nores);
  }
  nores.style.display = (q && totalVisiveis === 0) ? '' : 'none';
}

document.addEventListener('DOMContentLoaded', function() {
  enhanceSearchable(document);
  document.querySelectorAll('input[data-live-filter]').forEach(function(input) {
    input.setAttribute('autocomplete', 'off');
    input.addEventListener('input', function() { _liveFilter(input); });
    // Enter não recarrega: o filtro ao vivo é a experiência inteira.
    var form = input.closest('form');
    if (form) form.addEventListener('submit', function(e) { e.preventDefault(); });
    if (input.value) _liveFilter(input);
  });
});

// ── THEME TOGGLE ─────────────────────────────────────────
function toggleTheme() {
  var html = document.documentElement;
  var next = (html.getAttribute('data-theme') === 'dark') ? 'light' : 'dark';
  html.setAttribute('data-theme', next);
  localStorage.setItem('sp-theme', next);
  _updateThemeIcon();
}
function _updateThemeIcon() {
  var isDark = document.documentElement.getAttribute('data-theme') === 'dark';
  var icon = document.getElementById('theme-icon');
  if (icon) icon.className = isDark ? 'fa fa-sun' : 'fa fa-moon';
  var btn = document.getElementById('theme-toggle-btn');
  if (btn) btn.title = isDark ? 'Escuro — clique para tema claro' : 'Claro — clique para tema escuro';
}
document.addEventListener('DOMContentLoaded', _updateThemeIcon);
_updateThemeIcon();

// Ctrl+K / Cmd+K abre busca global
document.addEventListener('keydown', function(e) {
  if ((e.ctrlKey || e.metaKey) && e.key === 'k') {
    e.preventDefault();
    openSearch();
  }
  if (e.key === 'Escape' && currentOpenPanel) {
    currentOpenPanel.style.display = 'none';
    currentOpenPanel = null;
  }
});

// ── ANTI DUPLO-SUBMIT GLOBAL ─────────────────────────────
// Conexão lenta + clique duplo no botão = registro duplicado.
// Desabilita o submit do form após envio válido; setTimeout(0) garante
// que o valor do botão ainda entre no POST.
document.addEventListener('submit', function(e) {
  if (e.defaultPrevented) return;
  // button sem type também submete (default = submit)
  var btns = e.target.querySelectorAll(
    'button:not([type=button]):not([type=reset]), input[type=submit]');
  setTimeout(function() {
    btns.forEach(function(b) { b.disabled = true; });
  }, 0);
});

// Reabilita ao voltar pelo histórico (bfcache mantém o DOM desabilitado)
window.addEventListener('pageshow', function(e) {
  if (e.persisted) {
    document.querySelectorAll(
      'form button:not([type=button]):not([type=reset]):disabled, form input[type=submit]:disabled'
    ).forEach(function(b) { b.disabled = false; });
  }
});

// ── HEARTBEAT — presença online (ping /api/ping a cada 60s) ─────
(function() {
  function getCsrfToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    if (meta && meta.content) return meta.content;
    var inp = document.querySelector('input[name="csrf_token"]');
    return inp ? inp.value : '';
  }
  function ping() {
    fetch('/api/ping', {
      method: 'POST',
      headers: {'X-CSRF-Token': getCsrfToken()},
      credentials: 'same-origin'
    }).catch(function() { /* falha silenciosa */ });
  }
  // Ping imediato + a cada 60s
  ping();
  setInterval(ping, 60000);
})();

