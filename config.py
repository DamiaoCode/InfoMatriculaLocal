# config.py
CACHE_FILE = 'token_cache.json'
PORT = 5000
HOST = '0.0.0.0'  # Cuidado com exposição pública
DEBUG = False

# Script de renovação de token (token_refresh.py): intervalo entre renovações, em minutos
REFRESH_INTERVAL_MINUTES = 50  # renovar antes de 1h para manter token válido

# PocketBase: guardar token Infomatricula (token_refresh.py)
POCKETBASE_URL = "https://jlsystemsdb.intranetjpma.xyz"  # sem /_/
POCKETBASE_COLLECTION = "token_infomatricula"

# Proxy para pedidos à API Infomatricula (evitar 429 rate limit). Opcional.
# Um único proxy: PROXY = "http://ip:port"
# Lista remota (escolhe um aleatório por pedido): PROXY_LIST_URL = "https://..."
PROXY = None  # ex.: "http://95.183.140.94:80"
PROXY_LIST_URL = "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt"
# Se True: tenta primeiro SEM proxy (pedido direto do teu IP). Só usa proxy se der 429.
# Útil para testar se o token está associado ao IP (com proxy = outro IP pode dar 403).
TRY_DIRECT_FIRST = True
# Timeout (segundos) quando se usa proxy; sem proxy usa 15s.
PROXY_TIMEOUT = 2.5
# Número máximo de voltas a tentar até obter informacao e seguro.
MAX_FETCH_ATTEMPTS = 15
