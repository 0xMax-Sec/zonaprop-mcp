#!/usr/bin/env bash
# Instala zonaprop-mcp en .venv, corre los tests offline y prueba la conectividad real.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m venv .venv
. .venv/bin/activate
pip install -q -e ".[dev]"
playwright install chromium   # navegador para los tests del dashboard (~130 MB, una vez)
git rev-parse --git-dir >/dev/null 2>&1 && git config core.hooksPath .githooks   # gate antes de cada push
bash scripts/gate.sh all
echo "--- probe (¿responde el endpoint desde esta máquina?)"
zonaprop probe || { echo "Bloqueado: ver docs/TECNICO.md § Cloudflare"; exit 1; }
echo
echo "Listo. Para registrar el MCP y la skill /zonaprop-asesor en todos tus harnesses (Claude Code, Antigravity, Codex, OpenCode, Copilot, Gemini CLI, Claude Desktop):"
echo "  zonaprop install"
