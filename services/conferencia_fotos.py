"""Inventário de fotos e referências, sem corrigir ou excluir dados."""
import json
import sqlite3
from pathlib import Path

from brasil import agora_br


def _vinculo(caminho):
    # Python 3.10 da hospedagem não tem Path.is_junction (adicionado em 3.12).
    # No Windows novo, continua recusando junctions; no Linux, symlink basta.
    return caminho.is_symlink() or getattr(caminho, 'is_junction', lambda: False)()


def conferir(banco, uploads):
    banco = Path(banco).resolve()
    pasta = Path(uploads).resolve() / 'diarios'
    referencias, problemas = {}, []

    def registrar(nome, origem):
        if (not isinstance(nome,str) or not nome or nome in ('.','..')
                or any(c in nome for c in '/\\:')
                or any(ord(c)<32 for c in nome)):
            problemas.append({'origem':origem,'problema':'Nome de arquivo inválido ou ausente'})
            return
        referencias.setdefault(nome, set()).add(origem)

    def ler_arquivo(conteudo, origem, lixeira=False):
        try:
            obj = json.loads(conteudo)
            if not isinstance(obj,dict):
                raise ValueError()
            grupo = obj.get('filhos',{}) if lixeira else obj
            if not isinstance(grupo,dict):
                raise ValueError()
            fotos = grupo.get('diario_fotos' if lixeira else 'fotos',[])
            if not isinstance(fotos,list):
                raise ValueError()
            for foto in fotos:
                if not isinstance(foto,dict):
                    raise ValueError()
                registrar(foto.get('arquivo'),origem)
        except (ValueError,TypeError):
            problemas.append({'origem':origem,'problema':'Arquivo de histórico com estrutura inválida'})

    # Uma transação de leitura mantém as três fontes no mesmo estado do banco.
    conn = sqlite3.connect(banco.as_uri()+'?mode=ro',uri=True)
    try:
        conn.execute('BEGIN')
        tabelas = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for tabela in ('diario_fotos','diario_eventos','lixeira'):
            if tabela not in tabelas:
                problemas.append({'origem':tabela,'problema':'Tabela de referências indisponível'})
        if 'diario_fotos' in tabelas:
            for id_,did,nome in conn.execute('SELECT id,diario_id,arquivo FROM diario_fotos'):
                registrar(nome,f'diario:{did}/foto:{id_}')
        if 'diario_eventos' in tabelas:
            for id_,antes,depois in conn.execute('SELECT id,antes_json,depois_json FROM diario_eventos'):
                ler_arquivo(antes,f'evento:{id_}/antes')
                ler_arquivo(depois,f'evento:{id_}/depois')
        if 'lixeira' in tabelas:
            for id_,snapshot in conn.execute("SELECT id,snapshot_json FROM lixeira WHERE tipo='diario'"):
                ler_arquivo(snapshot,f'lixeira:{id_}',True)
    finally:
        conn.close()

    encontrados = {}
    pasta_segura = not _vinculo(pasta)
    if not pasta_segura:
        problemas.append({'origem':'uploads/diarios','problema':'Pasta é vínculo; conteúdo não inspecionado'})
    elif pasta.exists():
        if not pasta.is_dir():
            problemas.append({'origem':'uploads/diarios','problema':'Caminho não é uma pasta'})
        else:
            for item in sorted(pasta.iterdir()):
                if _vinculo(item) or not item.is_file():
                    problemas.append({'origem':item.name,'problema':'Entrada especial ou subpasta não inspecionada'})
                else:
                    encontrados[item.name] = item.stat().st_size
    vinculos = [{'arquivo':nome,'origens':sorted(origens),'presente':nome in encontrados}
               for nome,origens in sorted(referencias.items())]
    return {
        'verificado_em':agora_br().isoformat(timespec='seconds'),
        'somente_leitura':True,
        'referencias_completas':not problemas,
        'observacao':'Fotografia da consulta. Alterações simultâneas no armazenamento podem exigir nova conferência. Arquivos sem vínculo não são autorização para exclusão.',
        'referencias':vinculos,
        'ausentes':[r for r in vinculos if not r['presente']],
        'arquivos_sem_vinculo_identificado':[{'arquivo':n,'bytes':tam} for n,tam in encontrados.items() if n not in referencias],
        'problemas':problemas,
    }
