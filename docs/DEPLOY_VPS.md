# Despliegue en VPS (`trl.cracksmity.dev`) y CI/CD

Guía para publicar **Trading Research Lab** como subdominio `https://trl.cracksmity.dev` en tu VPS, reutilizando el proxy compartido (`~/proxy`, red `deploy_espejo-net`) y el certificado wildcard de Cloudflare Origin CA (`/etc/ssl/cloudflare/cracksmity.pem`).

---

## Arquitectura en el VPS

```text
Internet → Cloudflare (Full Strict) → proxy-nginx (80/443, ~/proxy/conf.d/80-trl.conf)
                                            │  red: deploy_espejo-net
                                            ▼
                                        trl-web (nginx:1.29-alpine, React dist + CSP)
                                            │  red interna: trl_default
                                            ▼
                                        trl-api (FastAPI + Uvicorn, volúmenes trl_db / trl_results)
```

- **Seguridad y límites:** `trl-api` (máx. `1024m` RAM / `2.0` CPUs) y `trl-web` (`128m` RAM / `0.5` CPUs) corren con `no-new-privileges:true` y sin puertos expuestos al host.
- **Rate limiting en `80-trl.conf`:** `3 req/min` en `/api/generate_ai_strategy`, `10 req/min` en `/api/backtest` e `/api/ingest`, `20 req/s` en el resto de `/api/`.
- **Certificado TLS:** no requiere Certbot; el Origin Certificate wildcard `*.cracksmity.dev` en `/etc/ssl/cloudflare/` ya cubre `trl.cracksmity.dev`.

---

## Configuración inicial (una sola vez)

### 1. DNS en Cloudflare
Crea un registro **A** en la zona `cracksmity.dev`:
- **Name:** `trl`
- **IPv4 address:** `<VPS_IP>`
- **Proxy status:** Proxied (nube naranja, SSL/TLS en modo **Full (strict)**).

### 2. Clonar el proyecto y crear `.env` en el VPS
```bash
ssh <tu-alias-ssh>
cd ~
git clone https://github.com/Cracksmity/trl_project.git
cd ~/trl_project
cp .env.example .env
nano .env
```

Rellena al menos una clave en `~/trl_project/.env` (nunca se sube a Git):
```env
AI_DEFAULT_MODEL=gemini-4-hydrogen
GEMINI_API_KEY=...
OPENAI_API_KEY=...
TRL_CORS_ORIGINS=https://trl.cracksmity.dev
```

### 3. Levantar los contenedores por primera vez
```bash
cd ~/trl_project
docker compose -f docker-compose.yml -f deploy/docker-compose.vps.yml up -d --build
```

Verifica que respondan internamente:
```bash
docker ps --filter name=trl-
docker exec proxy-nginx wget -qO- http://trl-web:80/api/status
```

### 4. Registrar el subdominio en `~/proxy`
```bash
cp ~/trl_project/deploy/proxy/80-trl.conf ~/proxy/conf.d/80-trl.conf
docker exec proxy-nginx nginx -t && docker exec proxy-nginx nginx -s reload
cd ~/proxy && git add conf.d/80-trl.conf && git commit -m "Add trl.cracksmity.dev proxy config"
```

Prueba en vivo:
```bash
curl -fsS https://trl.cracksmity.dev/api/status
```

### 5. Activar el despliegue automático por GitHub Actions
Instala el script de deploy en `~/bin/`:
```bash
cp ~/trl_project/deploy/vps/deploy-trl.sh ~/bin/deploy-trl.sh
chmod 700 ~/bin/deploy-trl.sh
```

Genera una llave SSH exclusiva para este repositorio (en tu PC o en el VPS):
```bash
ssh-keygen -t ed25519 -C "github-actions-trl" -f ~/.ssh/trl_deploy_ed25519 -N ""
```

Agrega la clave pública (`trl_deploy_ed25519.pub`) en `~/.ssh/authorized_keys` del VPS **restringida con forced command**:
```text
command="/home/<VPS_USER>/bin/deploy-trl.sh",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty ssh-ed25519 AAAA... github-actions-trl
```

En GitHub → **Settings → Environments → `production`** (recomendado restringir **Deployment branches** solo a `main`), añade los 4 secretos:

| Secret | Valor |
| :--- | :--- |
| `DEPLOY_HOST` | `<VPS_IP>` |
| `DEPLOY_USER` | `<VPS_USER>` |
| `DEPLOY_SSH_KEY` | Contenido completo de la llave privada `trl_deploy_ed25519` |
| `DEPLOY_KNOWN_HOSTS` | Salida de `ssh-keyscan -t ed25519 <VPS_IP>` |

> **Nota:** Mientras esos 4 secretos no estén definidos, `Deploy` omitirá el paso de SSH en pushes a `main` con un aviso en vez de fallar el workflow.

---

## Cuidados operativos

- **No uses `--remove-orphans`** al correr `docker compose` en el VPS porque `deploy_espejo-net` es compartida con `proxy-nginx` y otros proyectos.
- **Modo demo público activo por defecto en VPS (`TRL_DEMO_MODE=true`, `TRL_AUTO_SEED=true`):**
  - Al arrancar con base vacía, precarga automáticamente los 4 caches (`BTC`, `ETH`, `AAPL`, `SOL`) y 4 backtests de muestra para que Dashboard, Analytics y Compare Runs luzcan llenos de inmediato.
  - Bloquea ejecución de código Python arbitrario (solo permite plantillas built-in y estrategias IA verificadas por el servidor), bloquea `DELETE` destructivos e ingesta persistente, limita iteraciones de optimización y uploads a 10 MB, y mantiene máximo `60` ejecuciones guardadas (`TRL_DEMO_MAX_RUNS`).
  - Si prefieres uso privado completo (protegido detrás de Cloudflare Access), define `TRL_DEMO_MODE=false` en `~/trl_project/.env` y recrea `trl-api`.
- **Prueba local con Docker:** en tu máquina puedes levantar todo con `docker compose up -d --build` y abrir `http://127.0.0.1:8080`.
