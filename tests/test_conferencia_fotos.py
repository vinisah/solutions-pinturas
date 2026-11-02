import json
import sqlite3
import pytest
from services.conferencia_fotos import conferir


def preparar(tmp_path):
    banco = tmp_path/'dados.db'
    conn = sqlite3.connect(banco)
    conn.executescript('''
        CREATE TABLE diario_fotos(id INTEGER,diario_id INTEGER,arquivo TEXT);
        CREATE TABLE diario_eventos(id INTEGER,antes_json TEXT,depois_json TEXT);
        CREATE TABLE lixeira(id INTEGER,tipo TEXT,snapshot_json TEXT);
    ''')
    pasta = tmp_path/'uploads'/'diarios'
    pasta.mkdir(parents=True)
    return conn,banco,pasta


def test_cruza_diario_historico_e_lixeira_sem_modificar(tmp_path):
    conn,banco,pasta = preparar(tmp_path)
    conn.execute("INSERT INTO diario_fotos VALUES (1,1,'ativa.png')")
    conn.execute('INSERT INTO diario_eventos VALUES (1,?,?)',
                 (json.dumps({'fotos':[{'arquivo':'historica.png'}]}),'{}'))
    conn.execute('INSERT INTO lixeira VALUES (1,\'diario\',?)',
                 (json.dumps({'filhos':{'diario_fotos':[{'arquivo':'arquivada.png'},{'arquivo':'ausente.png'}]}}),))
    conn.commit()
    conn.close()
    for nome in ('ativa.png','historica.png','arquivada.png','solta.png'):
        (pasta/nome).write_bytes(b'teste')
    antes = banco.read_bytes()
    arquivos = {p.name:p.read_bytes() for p in pasta.iterdir()}
    resultado = conferir(banco,pasta.parent)
    assert resultado['referencias_completas']
    assert [r['arquivo'] for r in resultado['ausentes']]==['ausente.png']
    assert resultado['arquivos_sem_vinculo_identificado']==[{'arquivo':'solta.png','bytes':5}]
    assert len(resultado['referencias'])==4
    assert banco.read_bytes()==antes
    assert {p.name:p.read_bytes() for p in pasta.iterdir()}==arquivos


@pytest.mark.parametrize('conteudo',['{ruim','[]','{"fotos": [3]}','{"fotos": null}'])
def test_historico_invalido_marca_consulta_incompleta(tmp_path,conteudo):
    conn,banco,pasta = preparar(tmp_path)
    conn.execute('INSERT INTO diario_eventos VALUES (1,?,?)',(conteudo,'{}'))
    conn.commit(); conn.close()
    resultado = conferir(banco,pasta.parent)
    assert not resultado['referencias_completas']
    assert resultado['problemas'][0]['origem']=='evento:1/antes'


def test_caminho_invalido_e_subpasta_nao_sao_seguidos(tmp_path):
    conn,banco,pasta = preparar(tmp_path)
    conn.execute("INSERT INTO diario_fotos VALUES (1,1,'../fora.png')")
    conn.commit(); conn.close()
    (pasta/'subpasta').mkdir()
    (pasta/'subpasta'/'ignorada.png').write_bytes(b'teste')
    resultado = conferir(banco,pasta.parent)
    assert not resultado['referencias_completas']
    assert len(resultado['problemas'])==2
    assert not resultado['arquivos_sem_vinculo_identificado']


def test_banco_inexistente_nao_e_criado(tmp_path):
    banco = tmp_path/'inexistente.db'
    with pytest.raises(sqlite3.OperationalError):
        conferir(banco,tmp_path/'uploads')
    assert not banco.exists()
