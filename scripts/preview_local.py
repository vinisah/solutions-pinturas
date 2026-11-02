"""Prévia descartável para revisão visual, sem usar cadastros operacionais.

Execute com o Python deste projeto. Porta 5002; usuário admin. A senha é
solicitada no terminal, sem eco. Os dados fictícios desaparecem ao encerrar.
"""
from pathlib import Path
import os
import secrets
from getpass import getpass
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    sys.path.insert(0, str(ROOT))
    with tempfile.TemporaryDirectory(prefix="autonomo_preview_") as folder:
        os.environ['AUTONOMO_DATABASE'] = str(Path(folder) / 'data.db')
        os.environ['AUTONOMO_UPLOADS'] = str(Path(folder) / 'uploads')
        os.environ['SECRET_KEY'] = secrets.token_hex(32)
        password = os.environ.get('PREVIEW_ADMIN_PASSWORD') or getpass('Senha da prévia local: ')
        if not password:
            raise SystemExit('Defina uma senha para iniciar a prévia.')
        os.environ['ADMIN_PASSWORD'] = password
        for key in ('BEHIND_PROXY', 'FLASK_FORCE_HTTPS', 'FLASK_ENV'):
            os.environ.pop(key, None)
        import database as db
        db.init_db(seed=True)
        from services.estoque import tipo_item
        from contextlib import closing
        with closing(db.get_conn()) as conn:
            materiais = [item for item in db.get_estoque(conn) if tipo_item(item) == 'Estoque'][:2]
            db.insert_kit(conn, {'codigo': 'DEMO-01', 'nome': 'Kit de demonstração'},
                          [{'tipo': 'Estoque', 'item_id': item['id'], 'item_nome': item['produto'], 'quantidade': 2}
                           for item in materiais] +
                          [{'tipo': 'Avulso', 'item_id': None, 'item_nome': nome, 'quantidade': 1}
                           for nome in ('Pincel de demonstração', 'Balde de demonstração')])
            kit = next(k for k in db.get_kits(conn) if k['codigo'] == 'DEMO-01')
            pessoa = db.get_funcionarios(conn, status='Ativo')[0]
            obra = db.get_obras(conn)[0]
            rid, _ = db.retirar_kit(conn, kit['id'], pessoa['id'], pessoa['nome'],
                                   'Conferente de demonstração', obra_id=obra['id'])
            itens = db._agrupa_itens_por_id(db.get_kit_retirada(conn, rid)['itens'])
            db.registrar_devolucao_kit(conn, rid,
                [{'item_id': i.get('item_id'), 'item_ref': i.get('item_ref', i.get('item_id')),
                  'qtd_ok': i['quantidade']} for i in itens], 'Conferente de demonstração')
            from brasil import hoje_br
            from services.movimentacoes import retirar_lote, marcar_pendencia
            ferramentas = db.get_ferramentas(conn, status='Disponível')[:2]
            if len(ferramentas) == 2:
                mids, _ = retirar_lote(conn, [f['id'] for f in ferramentas], {
                    'responsavel_id': pessoa['id'], 'destino': obra['nome'],
                    'data': hoje_br().isoformat(), 'motivo': 'Conferência visual com dados fictícios',
                }, 'Conferente de demonstração')
                lote_id = conn.execute('SELECT lote_id FROM movimentacoes WHERE id=?', (mids[0],)).fetchone()[0]
                db.editar_lote(conn, lote_id, corrigir=[mids[1]], quem='Conferente de demonstração',
                               justificativa='Segundo item incluído por engano na demonstração')
                marcar_pendencia(conn, ferramentas[0]['id'], True, quem='Conferente de demonstração',
                                  justificativa='Conferência de pendência em ambiente fictício')
            from services.funcionarios import recuperar_desligado
            epi = db.insert_estoque(conn,{'produto':'EPI de demonstração','tipo_item':'EPI','ca':'DEMO','quantidade':4})
            for indice,nome in enumerate(('Pessoa desligada de demonstração','Pessoa recuperada de demonstração')):
                fid = db.insert_funcionario(conn,{'nome':nome,'funcao':'Técnico de acabamento','data_admissao':'18/09/2026'})
                ok,mensagem = db.registrar_saida_estoque(conn,epi,1,'EPI','','Conferente fictício',funcionario_id=fid)
                if not ok:
                    raise RuntimeError(mensagem)
                db.delete_funcionario(conn,fid,'Conferente fictício')
                if indice:
                    recuperar_desligado(conn,fid,'Exclusão acidental na demonstração.\nCadastro conferido para recuperação.','Administrador fictício')
            db.create_diario(conn,{'obra_id':obra['id'],'data':hoje_br().isoformat(),
                'resumo':'Diário fictício para conferência de fotos.'},'Conferente fictício')
            obra_custo = db.insert_obra(conn,{'nome':'Obra fictícia de conferência de custos','cliente':'Cliente fictício','status':'Em Andamento'})
            material_custo = db.insert_estoque(conn,{'produto':'Material fictício para custos','quantidade':200,
                'unidade':'L','preco_unit':10,'tipo_item':'Estoque'})
            for indice in range(55):
                ok,mensagem = db.registrar_saida_estoque(conn,material_custo,1.5,'Demonstração',
                    f'Lançamento fictício {indice+1:02d}','Conferente fictício',obra_id=obra_custo)
                if not ok:
                    raise RuntimeError(mensagem)
            # Um legado incompleto explícito, somente nesta base descartável.
            conn.execute('UPDATE estoque_movimentos SET valor_total=NULL WHERE obra_id=? AND id=(SELECT MIN(id) FROM estoque_movimentos WHERE obra_id=?)',
                         (obra_custo,obra_custo))
            ano = hoje_br().year
            for nome, situacao, data, retorno in (
                ('Ferramenta fictícia sem situação', None, f'{ano}-01-10', None),
                ('Ferramenta fictícia com situação antiga', 'Legado', f'{ano}-01-10', None),
                ('Retorno fictício entre meses', 'Concluída', f'{ano}-01-10', f'{ano}-02-03T10:00:00'),
                ('Retorno fictício sem data', 'Concluída', f'{ano}-01-10', None),
            ):
                conn.execute('''INSERT INTO movimentacoes
                    (ferramenta_desc,origem,destino,data,status,devolvido_em)
                    VALUES (?,'Depósito fictício','Obra fictícia',?,?,?)''',
                    (nome,data,situacao,retorno))
            conn.execute('''INSERT INTO kit_relatorios(kit_nome,data_saida,itens_json,timestamp)
                VALUES ('Relatório fictício legado',?, ?,?)''',
                (hoje_br().isoformat(), '[{"item_nome":"Tinta fictícia","quantidade":"1,5"},{"nome":"Rolo fictício","quantidade":null}]',
                 f'{ano}-09-18T10:00:00'))
            setor_demo = db.insert_setor(conn,obra['id'],{'nome':'Setor fictício de conferência','descricao':'Registro de demonstração para revisar histórico e recuperação.'},quem='Conferente fictício')
            db.delete_setor(conn,setor_demo,'Administrador fictício')
            arquivo_setor = next(r for r in db.get_lixeira(conn,tipo='setor') if r['ref_id']==setor_demo)
            db.restaurar_lixeira(conn,arquivo_setor['id'],quem='Administrador fictício')
            conn.commit()
        from app import app
        app.config['SESSION_COOKIE_NAME'] = 'autonomo_preview_session'
        app.jinja_env.auto_reload = True
        from waitress import serve
        print('Prévia fictícia: http://127.0.0.1:5002 — usuário admin; senha definida localmente.', flush=True)
        serve(app, host='127.0.0.1', port=5002, threads=4)


if __name__ == '__main__':
    main()
