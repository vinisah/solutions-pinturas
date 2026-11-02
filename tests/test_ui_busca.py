"""Guarda de fiação da UI de busca (combobox pesquisável + filtro ao vivo).

São verificações de string sobre templates/JS — não testam o comportamento no
navegador (isso foi verificado à mão), mas travam contra remover acidentalmente
a marcação que liga o recurso. Barato e pega regressão de "sumiu o atributo".
"""
import os

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _ler(*p):
    with open(os.path.join(RAIZ, *p), encoding="utf-8") as f:
        return f.read()


class TestComboboxPesquisavel:
    def test_form_movimentacao_marca_select_como_pesquisavel(self):
        html = _ler("templates", "form_movimentacao.html")
        # os DOIS selects de ferramenta (linha inicial + template de nova linha)
        assert html.count('name="ferramenta_ids" class="form-select js-searchable"') == 2

    def test_form_movimentacao_enhance_na_linha_clonada(self):
        html = _ler("templates", "form_movimentacao.html")
        assert "enhanceSearchable(rows.lastElementChild)" in html
        # remover deve disparar change p/ sincronizar o campo do combobox
        assert "dispatchEvent(new Event('change'))" in html

    def test_base_js_define_e_expoe_o_combobox(self):
        js = _ler("static", "js", "base.js")
        assert "function enhanceSearchable(" in js
        assert "window.enhanceSearchable = enhanceSearchable" in js
        # itens do combobox usam textContent (não innerHTML com dado do banco)
        corpo = js.split("function enhanceSearchable(")[1].split("\nfunction ")[0]
        assert "item.textContent = o.textContent.trim()" in corpo


class TestFiltroAoVivo:
    def test_macro_search_bar_suporta_live(self):
        ui = _ler("templates", "macros", "_ui.html")
        assert "live=None" in ui
        assert 'data-live-filter="{{ live }}"' in ui

    def test_ferramentas_liga_filtro_ao_vivo(self, client):
        # A lista atual busca no servidor e devolve o trecho filtrado.
        from contextlib import closing
        import database as db
        with closing(db.get_conn()) as conn:
            db.insert_categoria_ferramenta(conn, 'FerramentaBuscaDinamica')
            primeiro = db.insert_ferramenta(conn, {'tipo':'FerramentaBuscaDinamica','local':'LocalBuscaUm'})
            segundo = db.insert_ferramenta(conn, {'tipo':'FerramentaBuscaDinamica','local':'LocalBuscaDois'})
        response = client.get('/ferramentas?filtro=LocalBuscaUm', headers={'X-Tools-Fragment':'1'})
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert f'data-tool-id="{primeiro}"' in html
        assert f'data-tool-id="{segundo}"' not in html
        assert '<!DOCTYPE' not in html

    def test_base_js_tem_o_filtro_ao_vivo(self):
        js = _ler("static", "js", "base.js")
        assert "function _liveFilter(" in js
        assert "data-live-filter" in js


class TestCacheBustJs:
    def test_base_js_versionado(self):
        # base.js sem ?v= ficava preso no cache de 1 ano — mudança de JS não chegava.
        base = _ler("templates", "base.html")
        assert "js/base.js') }}?v={{ asset_v }}" in base

    def test_asset_version_considera_o_js(self):
        app_py = _ler("app.py")
        # _asset_version deve olhar base.js também (não só o css)
        trecho = app_py.split("def _asset_version(")[1].split("\n\n")[0]
        assert '"base.js"' in trecho or "base.js" in trecho
