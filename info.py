import requests
import json
import re
import os
import time
import random
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin

class InfomatriculaClient:
    """
    Cliente para API da Infomatricula com cache de token.

    Renovação de token:
    - Proativa: ensure_token() obtém token novo quando não há cache ou está expirado (margem 5 min).
    - Reativa: em check_vehicle(), se a API devolver 401, o token é renovado e o pedido repetido uma vez.
    - Manual: renew_token() força renovação (limpa cache, pede novo token, guarda). Usar quando quiseres
      renovar explicitamente (ex.: antes de muitas consultas ou por timer).
    """
    def __init__(self, cache_file='token_cache.json'):
        """
        Cliente para API da Infomatricula com cache de token
        """
        self.api_url = "https://api.infomatricula.pt"
        self.base_url = "https://infomatricula.pt"
        self.cache_file = cache_file
        self.token_data = self.load_token_cache()
        
        # Headers padrão (simulam um browser normal)
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "pt-PT,pt;q=0.9,en;q=0.8",
            "Origin": self.base_url,
            "Referer": f"{self.base_url}/",
        })
    
    def load_token_cache(self):
        """
        Carrega token do ficheiro de cache se existir e for válido
        """
        if os.path.exists(self.cache_file):
            try:
                with open(self.cache_file, 'r') as f:
                    data = json.load(f)
                
                # Verificar se token ainda é válido (com margem de 5 minutos)
                expiry = datetime.fromisoformat(data['expiry'])
                if datetime.now() < expiry - timedelta(minutes=5):
                    print("✅ Token válido encontrado em cache")
                    return data
                else:
                    print("⏰ Token em cache expirado ou perto de expirar")
            except Exception as e:
                print(f"⚠️ Erro ao ler cache: {e}")
        
        return None
    
    def save_token_cache(self, token):
        """
        Guarda token em cache com tempo de expiração
        """
        # Tokens JWT do Firebase geralmente duram 1 hora
        expiry = datetime.now() + timedelta(hours=1)
        
        data = {
            'token': token,
            'expiry': expiry.isoformat(),
            'created_at': datetime.now().isoformat()
        }
        
        try:
            with open(self.cache_file, 'w') as f:
                json.dump(data, f, indent=2)
            print("💾 Token guardado em cache")
        except Exception as e:
            print(f"⚠️ Erro ao guardar cache: {e}")
        
        self.token_data = data
    
    def get_fresh_token(self):
        """
        Obtém um token novo do site. Tenta vários métodos e devolve o primeiro que funcionar.
        """
        print("🔄 A obter novo token...")
        errors = []

        # 1) Visitar a página principal (cookies/sessão)
        try:
            self.session.get(self.base_url, timeout=10)
        except Exception as e:
            errors.append(f"Página inicial: {e}")

        # 2) Endpoints de auth (POST)
        for endpoint in [
            f"{self.api_url}/auth/token",
            f"{self.api_url}/user/session",
            f"{self.api_url}/api/auth/anonymous",
            f"{self.api_url}/auth/anonymous",
        ]:
            try:
                r = self.session.post(endpoint, json={}, timeout=10)
                if r.status_code == 200:
                    data = r.json() if r.text else {}
                    token = (data.get("token") or data.get("accessToken") or data.get("idToken") or data.get("jwt"))
                    if token:
                        print(f"✅ Token obtido de {endpoint}")
                        return token
                else:
                    errors.append(f"{endpoint} → HTTP {r.status_code}")
            except Exception as e:
                errors.append(f"{endpoint} → {e}")

        # 3) Firebase Auth anónimo — procurar apiKey no HTML e nos scripts da página (SPA)
        html = ""
        try:
            r = self.session.get(self.base_url, timeout=10)
            html = r.text
        except Exception as e:
            errors.append(f"GET base_url: {e}")

        # Procurar em scripts carregados pela página (ex.: /assets/index-xxx.js)
        scripts_content = [html]
        try:
            script_srcs = re.findall(r'<script[^>]+src=["\']([^"\']+)["\']', html, re.I)
            for src in script_srcs[:10]:  # primeiros 10 scripts
                if not src.startswith("http") and not src.startswith("//"):
                    src = urljoin(self.base_url, src)
                if src.startswith("//"):
                    src = "https:" + src
                if self.base_url not in src and "infomatricula" not in src:
                    continue
                try:
                    rj = self.session.get(src, timeout=8)
                    if rj.status_code == 200 and ("apiKey" in rj.text or "eyJ" in rj.text):
                        scripts_content.append(rj.text)
                except Exception:
                    pass
        except Exception as e:
            errors.append(f"Scripts: {e}")

        key_match = None
        for content in scripts_content:
            key_match = re.search(r'apiKey["\']?\s*:\s*["\']([A-Za-z0-9_-]+)["\']', content)
            if not key_match:
                key_match = re.search(r'identitytoolkit\.googleapis\.com[^"\'&]*key=([A-Za-z0-9_-]+)', content)
            if key_match:
                break

        try:
            if key_match:
                api_key = key_match.group(1)
                firebase_url = f"https://identitytoolkit.googleapis.com/v1/accounts:signUp?key={api_key}"
                r2 = self.session.post(
                    firebase_url,
                    json={"returnSecureToken": True},
                    headers={"Content-Type": "application/json"},
                    timeout=10,
                )
                if r2.status_code == 200:
                    data = r2.json()
                    token = data.get("idToken")
                    if token:
                        print("✅ Token obtido via Firebase Auth (anónimo)")
                        return token
                else:
                    errors.append(f"Firebase signUp → HTTP {r2.status_code}: {r2.text[:150]}")
            else:
                errors.append("Firebase: apiKey não encontrada no HTML")
        except Exception as e:
            errors.append(f"Firebase: {e}")

        # 4) Pedir /seguro/fetch sem token (algumas APIs devolvem token no corpo ou em header)
        try:
            r = self.session.get(
                f"{self.api_url}/seguro/fetch",
                params={"plate": "00-00-00"},
                timeout=10,
            )
            if r.status_code == 200:
                data = r.json() if r.text else {}
                token = data.get("token") or data.get("accessToken") or data.get("idToken")
                if token:
                    print("✅ Token obtido de /seguro/fetch")
                    return token
            auth_header = r.headers.get("Authorization") or r.headers.get("authorization")
            if auth_header and auth_header.startswith("Bearer "):
                token = auth_header.replace("Bearer ", "").strip()
                if token:
                    print("✅ Token obtido do header de /seguro/fetch")
                    return token
            if r.status_code != 200:
                errors.append(f"/seguro/fetch → HTTP {r.status_code}")
        except Exception as e:
            errors.append(f"/seguro/fetch: {e}")

        # 5) JWT no HTML e nos scripts já descarregados
        try:
            jwt_pattern = r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
            for content in scripts_content:
                tokens = re.findall(jwt_pattern, content)
                if tokens:
                    print("✅ Token obtido do HTML/JS da página")
                    return tokens[0]
        except Exception as e:
            errors.append(f"JWT no HTML: {e}")

        msg = "Não foi possível obter token. Tentativas: " + "; ".join(errors[-8:])
        msg += ". Sugestão: abre https://infomatricula.pt no browser, F12 > Network > XHR/Fetch, faz uma consulta e vê qual pedido devolve o token (Authorization ou no corpo)."
        raise Exception(msg)
    
    def ensure_token(self):
        """
        Garante que temos um token válido (usa cache se ainda válido, senão obtém novo).
        """
        if self.token_data:
            return self.token_data['token']
        
        # Obter token novo
        token = self.get_fresh_token()
        self.save_token_cache(token)
        return token

    def renew_token(self):
        """
        Força a renovação do token: limpa cache, obtém novo token e guarda.
        Útil para renovar antes de expirar ou após 401 noutro método.
        Devolve o novo token.
        """
        self.token_data = None
        if os.path.exists(self.cache_file):
            try:
                os.remove(self.cache_file)
            except OSError:
                pass
        token = self.get_fresh_token()
        self.save_token_cache(token)
        return token
    
    def check_vehicle(self, plate):
        """
        Verifica informações de um veículo
        """
        try:
            token = self.ensure_token()
            
            headers = {
                "authorization": f"Bearer {token}",
                "accept": "application/json",
            }
            
            response = self.session.get(
                f"{self.api_url}/informacao/fetch",
                params={"plate": plate},
                headers=headers,
                timeout=10
            )
            
            if response.status_code == 200:
                return {
                    'success': True,
                    'data': response.json(),
                    'plate': plate
                }
            
            elif response.status_code == 401:
                # Token inválido, renovar e tentar uma vez
                print("🔑 Token inválido, a renovar...")
                token = self.renew_token()
                headers["authorization"] = f"Bearer {token}"
                response = self.session.get(
                    f"{self.api_url}/informacao/fetch",
                    params={"plate": plate},
                    headers=headers,
                    timeout=10
                )
                
                if response.status_code == 200:
                    return {
                        'success': True,
                        'data': response.json(),
                        'plate': plate
                    }
            
            # Se chegou aqui, algo correu mal
            return {
                'success': False,
                'error': f"HTTP {response.status_code}",
                'details': response.text[:200] if response.text else None,
                'plate': plate
            }
            
        except Exception as e:
            return {
                'success': False,
                'error': str(e),
                'plate': plate
            }
    
    def clear_cache(self):
        """
        Limpa o cache de token
        """
        if os.path.exists(self.cache_file):
            os.remove(self.cache_file)
            self.token_data = None
            print("🗑️ Cache limpo")


# --- Token a partir da PocketBase (para a API FastAPI) ---
try:
    from config import POCKETBASE_URL, POCKETBASE_COLLECTION, PROXY, PROXY_LIST_URL, PROXY_TIMEOUT, MAX_FETCH_ATTEMPTS, TRY_DIRECT_FIRST
except ImportError:
    POCKETBASE_URL = "https://jlsystemsdb.intranetjpma.xyz"
    POCKETBASE_COLLECTION = "token_infomatricula"
    PROXY = None
    PROXY_LIST_URL = None
    PROXY_TIMEOUT = 5
    MAX_FETCH_ATTEMPTS = 15
    TRY_DIRECT_FIRST = True

# Cache da lista de proxies (para não fazer fetch em cada pedido)
_proxy_list_cache = []
_proxy_list_fetched_at = 0
PROXY_CACHE_SECONDS = 300  # refrescar lista a cada 5 min


def _get_proxies():
    """
    Devolve um dict para requests (proxies={"http": "...", "https": "..."}) ou None.
    Se PROXY está definido, usa esse. Senão, se PROXY_LIST_URL está definido, faz fetch da lista
    e escolhe um proxy aleatório (formato da lista: uma linha por proxy, ip:port).
    """
    global _proxy_list_cache, _proxy_list_fetched_at
    if PROXY:
        p = PROXY.strip()
        if p:
            logger.info("[proxy] A usar proxy fixo: %s", p)
            return {"http": p, "https": p}
        return None
    if not PROXY_LIST_URL:
        return None
    now = time.time()
    if not _proxy_list_cache or (now - _proxy_list_fetched_at) > PROXY_CACHE_SECONDS:
        try:
            r = requests.get(PROXY_LIST_URL, timeout=10)
            r.raise_for_status()
            lines = [ln.strip() for ln in r.text.splitlines() if ln.strip() and ":" in ln]
            _proxy_list_cache = [f"http://{ln}" for ln in lines if not ln.startswith(("#", "//"))]
            _proxy_list_fetched_at = now
        except Exception as e:
            logger.warning("Não foi possível obter lista de proxies: %s", e)
            if not _proxy_list_cache:
                return None
    if not _proxy_list_cache:
        return None
    p = random.choice(_proxy_list_cache)
    logger.info("[proxy] A usar proxy da lista: %s", p)
    return {"http": p, "https": p}


def _parse_expira(expira_val):
    """Converte o campo expira da PocketBase para datetime. None se inválido."""
    if not expira_val:
        return None
    s = str(expira_val).replace("T", " ")[:19]
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _save_token_to_pocketbase(token: str, expira: datetime) -> bool:
    """Insere ou atualiza o token na PocketBase (mesma lógica que token_refresh)."""
    base = POCKETBASE_URL.rstrip("/")
    collection = POCKETBASE_COLLECTION
    expira_iso = expira.strftime("%Y-%m-%d %H:%M:%S")
    payload = {"token": token, "expira": expira_iso}
    list_url = f"{base}/api/collections/{collection}/records?perPage=1"
    r = requests.get(list_url, timeout=10)
    r.raise_for_status()
    items = (r.json().get("items") or [])
    if items:
        record_id = items[0]["id"]
        update_url = f"{base}/api/collections/{collection}/records/{record_id}"
        r2 = requests.patch(update_url, json=payload, timeout=10)
        r2.raise_for_status()
        return True
    create_url = f"{base}/api/collections/{collection}/records"
    r2 = requests.post(create_url, json=payload, timeout=10)
    r2.raise_for_status()
    return True


def get_token_from_pocketbase() -> str:
    """
    Obtém o token da PocketBase (primeiro registo).
    Se o token estiver expirado ou a expirar em 5 min, renova (get_fresh_token + atualiza PocketBase) e devolve o novo.
    """
    base = POCKETBASE_URL.rstrip("/")
    url = f"{base}/api/collections/{POCKETBASE_COLLECTION}/records?perPage=1"
    r = requests.get(url, timeout=10)
    r.raise_for_status()
    data = r.json()
    items = data.get("items") or []
    if not items:
        logger.info("[token] Nenhum registo na PocketBase → a obter token novo e criar registo")
        client = InfomatriculaClient()
        token = client.get_fresh_token()
        expira = datetime.now() + timedelta(hours=1)
        _save_token_to_pocketbase(token, expira)
        return token

    record = items[0]
    token = (record.get("token") or "").strip()
    if not token:
        raise Exception("Registo na PocketBase tem token vazio.")

    expira_dt = _parse_expira(record.get("expira"))
    if expira_dt and datetime.now() >= expira_dt - timedelta(minutes=5):
        logger.info("[token] Token expirado ou a expirar → a renovar e atualizar PocketBase")
        client = InfomatriculaClient()
        token = client.get_fresh_token()
        expira = datetime.now() + timedelta(hours=1)
        _save_token_to_pocketbase(token, expira)
    else:
        logger.info("[token] Token válido da PocketBase (sem renovação)")
    return token


# --- FastAPI: um endpoint que chama informacao/fetch e seguro/fetch ---
import logging
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
logger.propagate = False  # evita log duplicado quando o root também tem handler
if not logger.handlers:
    h = logging.StreamHandler()
    h.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", datefmt="%H:%M:%S"))
    logger.addHandler(h)


def create_app():
    from fastapi import FastAPI, HTTPException
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.responses import JSONResponse

    app = FastAPI(
        title="API Infomatricula",
        description="Consulta informacao e seguro por matrícula. Token obtido da PocketBase.",
    )

    # CORS: permitir chamadas de qualquer origem (middleware primeiro na cadeia para cobrir todos os erros)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS", "HEAD"],
        allow_headers=["*"],
        expose_headers=["*"],
    )

    api_url = "https://api.infomatricula.pt"
    base_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://infomatricula.pt",
        "Referer": "https://infomatricula.pt/",
    }

    def do_fetch(plate: str):
        """Faz os dois pedidos (informacao + seguro) e devolve o resultado."""
        plate = (plate or "").strip().upper()
        if not plate:
            raise HTTPException(status_code=400, detail="plate é obrigatório")
        logger.info("[matricula] Pedido recebido: %s", plate)

        try:
            token = get_token_from_pocketbase()
        except Exception as e:
            logger.warning("[token] Falha: %s", e)
            raise HTTPException(status_code=503, detail=f"Token indisponível: {e}")

        headers = {**base_headers, "Authorization": f"Bearer {token}"}
        result = {"plate": plate, "informacao": None, "seguro": None, "errors": {}}

        def do_get(url, endpoint_name, max_retries_429=2):
            """Faz GET. Se TRY_DIRECT_FIRST: tenta primeiro sem proxy (teu IP); só usa proxy se der 429."""
            # 1) Tentar sem proxy primeiro (para testar se o token está associado ao IP)
            if TRY_DIRECT_FIRST:
                try:
                    logger.info("[api] %s → a tentar sem proxy (IP direto)...", endpoint_name)
                    r = requests.get(url, params={"plate": plate}, headers=headers, timeout=15, proxies=None)
                    if r.status_code == 200:
                        logger.info("[api] %s → HTTP 200 OK (sem proxy)", endpoint_name)
                        return r
                    if r.status_code == 429:
                        logger.warning("[api] %s → HTTP 429 sem proxy (rate limit), a usar lista de proxies", endpoint_name)
                    else:
                        logger.warning("[api] %s → HTTP %s (sem proxy)", endpoint_name, r.status_code)
                        return r
                except Exception as e:
                    logger.warning("[api] %s → erro sem proxy: %s", endpoint_name, e)
            # 2) Com proxy (ou se TRY_DIRECT_FIRST deu 429)
            last_err = None
            for attempt in range(max_retries_429 + 1):
                proxies = _get_proxies()
                req_timeout = PROXY_TIMEOUT if proxies else 15
                if not proxies:
                    logger.info("[api] %s → sem proxy", endpoint_name)
                try:
                    r = requests.get(url, params={"plate": plate}, headers=headers, timeout=req_timeout, proxies=proxies)
                    if r.status_code == 200:
                        logger.info("[api] %s → HTTP 200 OK", endpoint_name)
                        return r
                    if r.status_code == 429 and (PROXY_LIST_URL or PROXY) and attempt < max_retries_429:
                        logger.warning("[api] %s → HTTP 429, tentativa %s/%s com outro proxy", endpoint_name, attempt + 1, max_retries_429 + 1)
                        continue
                    logger.warning("[api] %s → HTTP %s", endpoint_name, r.status_code)
                    return r
                except Exception as e:
                    last_err = e
                    logger.warning("[api] %s → erro (tentativa %s): %s", endpoint_name, attempt + 1, e)
                    if attempt < max_retries_429 and proxies:
                        continue
                    raise last_err
            return r  # último 429

        # Tentar até obter os dois (informacao + seguro) ou esgotar MAX_FETCH_ATTEMPTS
        for volta in range(MAX_FETCH_ATTEMPTS):
            result["errors"] = {}

            # GET informacao/fetch (só se ainda não tivermos)
            if result["informacao"] is None:
                try:
                    logger.info("[api] Volta %s/%s — a chamar informacao/fetch...", volta + 1, MAX_FETCH_ATTEMPTS)
                    r_info = do_get(f"{api_url}/informacao/fetch", "informacao/fetch")
                    if r_info.status_code == 200:
                        result["informacao"] = r_info.json()
                    else:
                        result["errors"]["informacao"] = f"HTTP {r_info.status_code}"
                        if r_info.text:
                            result["errors"]["informacao_detail"] = r_info.text[:300]
                except Exception as e:
                    result["errors"]["informacao"] = str(e)
                    logger.warning("[api] informacao/fetch exceção: %s", e)

            # GET seguro/fetch (só se ainda não tivermos)
            if result["seguro"] is None:
                try:
                    logger.info("[api] Volta %s/%s — a chamar seguro/fetch...", volta + 1, MAX_FETCH_ATTEMPTS)
                    r_seguro = do_get(f"{api_url}/seguro/fetch", "seguro/fetch")
                    if r_seguro.status_code == 200:
                        result["seguro"] = r_seguro.json()
                    else:
                        result["errors"]["seguro"] = f"HTTP {r_seguro.status_code}"
                        if r_seguro.text:
                            result["errors"]["seguro_detail"] = r_seguro.text[:300]
                except Exception as e:
                    result["errors"]["seguro"] = str(e)
                    logger.warning("[api] seguro/fetch exceção: %s", e)

            if result["informacao"] is not None and result["seguro"] is not None:
                logger.info("[matricula] %s → 200 OK (informacao + seguro) na volta %s", plate, volta + 1)
                return result
            # Falta pelo menos um; repetir com outro proxy na próxima volta
            logger.info("[matricula] %s → falta informacao ou seguro (volta %s/%s), a tentar de novo", plate, volta + 1, MAX_FETCH_ATTEMPTS)

        # Esgotámos as tentativas
        status = 207 if (result["informacao"] or result["seguro"]) else 502
        if status == 502:
            logger.warning("[matricula] %s → 502 após %s tentativas: %s", plate, MAX_FETCH_ATTEMPTS, result["errors"])
        else:
            logger.warning("[matricula] %s → 207 (parcial após %s tentativas): informacao=%s seguro=%s", plate, MAX_FETCH_ATTEMPTS, result["informacao"] is not None, result["seguro"] is not None)
        return JSONResponse(status_code=status, content=result)

    @app.get("/matricula/{plate}", summary="Consulta por matrícula (path)")
    def fetch_by_path(plate: str):
        """Exemplo: GET /matricula/AV-35-XT"""
        return do_fetch(plate)

    @app.get("/fetch", summary="Consulta por matrícula (query)")
    def fetch_by_query(plate: str):
        """Exemplo: GET /fetch?plate=AV-35-XT"""
        return do_fetch(plate)

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    try:
        from config import PORT, HOST
    except ImportError:
        PORT, HOST = 5000, "0.0.0.0"
    uvicorn.run("info:app", host=HOST, port=PORT, reload=False)
