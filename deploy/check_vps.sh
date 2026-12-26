#!/usr/bin/env bash
# Script 100% SOMENTE-LEITURA para auditar a VPS antes de instalar o Vade Mecum
# sem alterar nenhum site, proxy ou container existente.

set -euo pipefail

echo "============================================================"
echo "  Auditoria Segura de VPS — Vade Mecum Legal GraphRAG"
echo "  (Nenhuma alteração será feita neste comando)"
echo "============================================================"

echo ""
echo "[1/6] Ferramentas instaladas:"
command -v git >/dev/null 2>&1 && echo "  OK  git: $(git --version)" || echo "  FALTA git -> instale com: sudo apt update && sudo apt install -y git"
command -v docker >/dev/null 2>&1 && echo "  OK  docker: $(docker --version)" || echo "  FALTA docker"

if docker compose version >/dev/null 2>&1; then
  echo "  OK  docker compose (v2): $(docker compose version)"
elif command -v docker-compose >/dev/null 2>&1; then
  echo "  OK  docker-compose (v1): $(docker-compose --version)"
else
  echo "  FALTA docker compose -> instale com: sudo apt update && sudo apt install -y docker-compose-plugin"
fi

echo ""
echo "[2/6] Recursos disponíveis (RAM e Disco):"
free -h | sed 's/^/  /'
df -h / | sed 's/^/  /'

echo ""
echo "[3/6] Proxy reverso / painel web detectado na VPS:"
for svc in nginx apache2 httpd caddy traefik bt; do
  if systemctl is-active --quiet "$svc" 2>/dev/null; then
    echo "  ATIVO: $svc"
  fi
done
if [ -d /www/server/panel/vhost/nginx ]; then
  echo "  DETECTADO: aaPanel Nginx vhosts em /www/server/panel/vhost/nginx/"
  ls -1 /www/server/panel/vhost/nginx/*projetos* 2>/dev/null | sed 's/^/    vhost: /' || true
fi
if [ -d /etc/nginx/sites-enabled ]; then
  ls -1 /etc/nginx/sites-enabled/*projetos* 2>/dev/null | sed 's/^/    vhost: /' || true
fi

echo ""
echo "[4/6] Containers Docker atualmente rodando (NÃO serão tocados):"
docker ps --format "  - {{.Names}} ({{.Image}}) -> {{.Ports}}" 2>/dev/null || echo "  (sem permissão para docker ps sem sudo)"

echo ""
echo "[5/6] Checagem de conflito nas portas isoladas (18080, 17474, 17687):"
for p in 18080 17474 17687; do
  if ss -tln 2>/dev/null | grep -q ":${p} "; then
    echo "  OCUPADA: porta $p (altere VADE_MECUM_*_PORT no .env antes de subir!)"
  else
    echo "  LIVRE:   porta $p"
  fi
done

echo ""
echo "[6/6] Diretório alvo /opt/vade-mecum:"
if [ -d /opt/vade-mecum ]; then
  echo "  EXISTE: /opt/vade-mecum"
else
  echo "  PRONTO PARA CRIAR: /opt/vade-mecum"
fi

echo ""
echo "Auditoria concluída com segurança."
