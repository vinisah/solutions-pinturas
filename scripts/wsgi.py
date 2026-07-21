import sys, os

path = '/home/solutionspinturas/solutionspinturas'
if path not in sys.path:
    sys.path.insert(0, path)

os.environ['FLASK_ENV'] = 'production'
# SEC-07: garante ProxyFix (IP real do cliente p/ rate-limit de login) e cookies
# Secure, sem depender do painel. setdefault não sobrescreve se já definido no env.
os.environ.setdefault('BEHIND_PROXY', '1')
os.environ.setdefault('FLASK_FORCE_HTTPS', '1')

from app import app as application
