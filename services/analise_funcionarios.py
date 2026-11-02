"""Indicadores de consulta; dados incompletos não significam ausência de ocorrência."""
import json
import math

from brasil import parse_numero


def ocorrencias_devolucao(conteudo):
    """Lê somente quantidades explícitas. None exige conferência da retirada."""
    try:
        itens = json.loads(conteudo)
        if not isinstance(itens, list) or not itens:
            return None
        parcelas = []
        for item in itens:
            if not isinstance(item, dict):
                return None
            for campo in ('qtd_faltou', 'qtd_quebrou', 'qtd_perdeu'):
                quantidade = parse_numero(item.get(campo))
                if quantidade < 0:
                    return None
                parcelas.append(quantidade)
        total = math.fsum(parcelas)
        return total if math.isfinite(total) else None
    except (ValueError, TypeError, OverflowError):
        return None


def resumo_kits_por_responsavel(conn):
    resultados = {}
    for row in conn.execute('SELECT responsavel_id,status,devolucao_json FROM kit_retiradas'):
        if row['responsavel_id'] is None:
            continue
        resumo = resultados.setdefault(row['responsavel_id'], {
            'ocorrencias': 0.0, 'a_conferir': 0, 'aguardando_aprovacao': 0,
            'em_campo': 0, 'devolvidos': 0,
        })
        if row['status'] == 'Em Campo':
            resumo['em_campo'] += 1
        elif row['status'] == 'Aguardando Aprovação':
            resumo['aguardando_aprovacao'] += 1
        elif row['status'] == 'Devolvido':
            resumo['devolvidos'] += 1
            total = ocorrencias_devolucao(row['devolucao_json'])
            if total is None or not math.isfinite(resumo['ocorrencias'] + total):
                resumo['a_conferir'] += 1
            else:
                resumo['ocorrencias'] += total
        else:
            resumo['a_conferir'] += 1
    return resultados
