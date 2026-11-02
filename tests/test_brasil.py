from tests.forms import post_form
import csv
import datetime as dt
import io

import pytest
import brasil
import database as db
from exceptions import ValidationError


@pytest.mark.parametrize('raw,expected', [
    ('1.234,56', 1234.56), ('10,50', 10.5), ('R$ 2.345,67', 2345.67),
    ('1234.56', 1234.56), ('1.234', 1.234), ('0', 0), ('-2,5', -2.5), ('1e3', 1000),
])
def test_accepts_brazilian_and_html_numbers(raw, expected):
    assert brasil.parse_numero(raw) == expected


@pytest.mark.parametrize('raw', ['1.23,45', '1,2,3', 'texto', '', 'nan', 'inf', '1e999', True])
def test_invalid_number_is_not_silently_zero(raw):
    with pytest.raises(ValueError):
        brasil.parse_numero(raw)


@pytest.mark.parametrize('raw,expected', [('18/09/2026', '2026-09-18'),
                                         ('2024-02-29', '2024-02-29'), ('', '')])
def test_dates_saved_in_iso(raw, expected):
    assert brasil.data_iso(raw) == expected


@pytest.mark.parametrize('raw', ['31/02/2026', '2026-02-29', '2026-13-01', '09/18/2026'])
def test_calendar_rejects_impossible_dates(raw):
    with pytest.raises(ValueError):
        brasil.data_iso(raw)


def test_money_and_timestamp_display():
    assert brasil.moeda_br(1234.5) == 'R$ 1.234,50'
    assert brasil.data_hora_br('2026-09-19T01:30:00+00:00') == '18/09/2026 22:30'
    assert brasil.data_br('2026-09-18') == '18/09/2026'


def test_business_clock_uses_brasilia_near_midnight(monkeypatch):
    instant = dt.datetime(2026, 9, 19, 1, 30, tzinfo=dt.timezone.utc)
    class FrozenDateTime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz)
    monkeypatch.setattr(brasil.dt, 'datetime', FrozenDateTime)
    assert brasil.hoje_br().isoformat() == '2026-09-18'


def test_invalid_work_dates_do_not_create_record(conn):
    before = conn.execute('SELECT COUNT(*) FROM obras').fetchone()[0]
    with pytest.raises(ValidationError, match='anterior'):
        db.insert_obra(conn, {'nome': 'Obra inválida', 'data_inicio': '20/09/2026',
                              'data_fim': '18/09/2026'})
    assert conn.execute('SELECT COUNT(*) FROM obras').fetchone()[0] == before


def test_work_and_employee_dates_normalized_in_database(conn):
    db.insert_obra(conn, {'nome': 'Obra Brasil', 'cliente': 'Cliente Brasil', 'data_inicio': '18/09/2026', 'valor': '1.234,56'})
    row = conn.execute("SELECT data_inicio,valor FROM obras WHERE nome='Obra Brasil'").fetchone()
    assert tuple(row) == ('2026-09-18', 1234.56)
    db.insert_funcionario(conn, {'nome': 'Pessoa Brasil', 'data_admissao': '18/09/2026'})
    assert conn.execute("SELECT data_admissao FROM funcionarios WHERE nome='Pessoa Brasil'").fetchone()[0] == '2026-09-18'


def test_invalid_work_post_preserves_other_fields(client, csrf_token):
    response = post_form(client, '/obras/nova', data={'csrf_token': csrf_token,
        'nome': 'Nome preservado', 'cliente': 'Cliente preservado',
        'data_inicio': '2026-09-20', 'data_fim': '2026-09-18'})
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'não pode ser anterior' in html
    assert 'Nome preservado' in html and 'Cliente preservado' in html


def test_invalid_employee_post_preserves_other_fields(client, csrf_token):
    response = post_form(client, '/funcionarios/novo', data={'csrf_token': csrf_token,
        'nome': 'Nome preservado', 'telefone': '(11) 99999-9999', 'data_admissao': '2026-02-31'})
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'data válida' in html and 'Nome preservado' in html and '(11) 99999-9999' in html


def test_csv_excel_brazil_roundtrip_and_formula_safety(client):
    from helpers import _csv_response
    with client.application.test_request_context():
        response = _csv_response('teste.csv', ['Produto', 'Valor'], [['Ação', 1234.56], ['=1+1', -2.5]])
    assert response.data.startswith(b'\xef\xbb\xbf')
    rows = list(csv.reader(io.StringIO(response.data.decode('utf-8-sig')), delimiter=';'))
    assert rows == [['Produto', 'Valor'], ['Ação', '1234,56'], ["'=1+1", '-2,5']]
