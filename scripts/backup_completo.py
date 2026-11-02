"""Cria ou verifica um pacote do banco e uploads da instalação configurada."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from runtime_config import DATABASE_PATH, UPLOADS_PATH, ROOT
from brasil import agora_br
from services.backup import criar_pacote, verificar_pacote, restaurar_pacote


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    modo=parser.add_mutually_exclusive_group()
    modo.add_argument('--verificar',type=Path,help='Verifica um pacote existente, sem alterar dados.')
    modo.add_argument('--restaurar',type=Path,help='Recupera um pacote em uma pasta nova.')
    parser.add_argument('--destino',type=Path,help='Novo pacote ZIP ou pasta nova para recuperação.')
    args=parser.parse_args()
    if args.restaurar and not args.destino:
        parser.error('--restaurar exige --destino com uma pasta que ainda não existe.')
    if args.verificar and args.destino:
        parser.error('--verificar não utiliza --destino.')
    if args.verificar:
        manifesto=verificar_pacote(args.verificar)
        print(f"Backup verificado: {len(manifesto['arquivos'])} arquivos.")
    elif args.restaurar:
        print('Dados recuperados e verificados:',restaurar_pacote(args.restaurar,args.destino))
    else:
        destino=args.destino or ROOT/'backups'/('dados_'+agora_br().strftime('%Y%m%d_%H%M%S_%f')+'.zip')
        print('Backup criado e verificado:',criar_pacote(DATABASE_PATH,UPLOADS_PATH,destino))


if __name__=='__main__':
    main()
