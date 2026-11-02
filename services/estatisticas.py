"""Eventos mensais por data efetiva, sem inferir devoluções antigas."""
from datetime import datetime
from brasil import FUSO, data_iso


def _dia(valor):
    try:
        return datetime.fromisoformat(data_iso(valor)).date()
    except (ValueError, TypeError):
        try:
            instante = datetime.fromisoformat(str(valor).strip().replace('Z', '+00:00'))
            if instante.tzinfo:
                instante = instante.astimezone(FUSO)
            return instante.date()
        except (ValueError, TypeError, OverflowError):
            return None


def movimentacoes_mensais(conn, ano):
    meses = [{'mes': m, 'saidas': 0, 'retornos': 0} for m in range(1, 13)]
    sem_data = 0
    for row in conn.execute('SELECT data,devolvido_em,status FROM movimentacoes'):
        if row['status'] == 'Corrigida':
            continue
        saida = _dia(row['data'])
        if saida and saida.year == ano:
            meses[saida.month - 1]['saidas'] += 1
        if row['status'] == 'Concluída':
            retorno = _dia(row['devolvido_em'])
            if retorno is None:
                sem_data += 1
            elif retorno.year == ano:
                meses[retorno.month - 1]['retornos'] += 1
    return meses, sem_data
