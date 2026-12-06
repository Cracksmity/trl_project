#!/usr/bin/env bash
# Despliegue de Trading Research Lab (trl.cracksmity.dev) en el VPS techhub.
# Pensado para copiarse a ~/bin/deploy-trl.sh e invocarse desde GitHub Actions
# vía SSH forced command (ver ~/.ssh/authorized_keys), sin argumentos.
set -euo pipefail
exec 9>/tmp/deploy-trl.lock
flock -w 600 9

cd ~/trl_project
git fetch -q origin main
git reset -q --hard origin/main
echo "→ $(git log --oneline -1)"

export GIT_SHA
GIT_SHA="$(git rev-parse --short HEAD)"

# Importante: NO usar --remove-orphans porque deploy_espejo-net se comparte con proxy-nginx.
docker compose -f docker-compose.yml -f deploy/docker-compose.vps.yml up -d --build --quiet-pull

for i in $(seq 1 30); do
  if docker exec proxy-nginx wget -qO- http://trl-web:80/healthz >/dev/null 2>&1 \
     && docker exec proxy-nginx wget -qO- http://trl-web:80/api/status >/dev/null 2>&1; then
    echo "✓ trl-web y trl-api responden correctamente"
    docker image prune -f --filter label=dev.cracksmity.trl=1 >/dev/null
    exit 0
  fi
  sleep 2
done

echo "✗ trl-web o trl-api no respondieron a tiempo" >&2
docker logs --tail 40 trl-api >&2 || true
docker logs --tail 20 trl-web >&2 || true
exit 1
