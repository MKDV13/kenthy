# Piso de Qualidade — Kenthy Plugins (Anti-Slop)

Regras objetivas que todo plugin científico ativo em `engine/plugins/<slug>/` e `ui/src/plugins/<slug>/` deve cumprir. A verificação estática é executada por `scripts/audit_plugin.py` e a equivalência numérica por `scripts/oracle_compare.py`.

## 1. Isolamento "Lobo Solitário"

- Cada técnica científica vive em pastas próprias e autossuficientes:
  - Motor: `engine/plugins/<slug>/` (`manifest.json` + `plugin.py`).
  - UI: `ui/src/plugins/<slug>/` (`index.tsx` e arquivos locais da técnica).
- **Zero import cruzado entre plugins:**
  - Python: proibido importar `engine.plugins.<outro_slug>`, `engine.plugins` diretamente ou usar imports relativos que escapem da pasta do plugin.
  - TypeScript/TSX: proibido importar caminhos relativos apontando para outra pasta irmã em `ui/src/plugins/<outro_slug>/`. Apenas `../registry` e módulos compartilhados fora de `ui/src/plugins/` (como `../../core/*`) são permitidos.
- Pastas iniciadas por `_` (ex.: `engine/plugins/_template/`) são ignoradas em runtime e na auditoria.
- `manifest.json["id"]` deve ser estritamente igual ao nome da pasta `<slug>` e válido contra `schemas/plugin.schema.json`.

## 2. Higiene de IPC (`stdin`/`stdout`)

- `stdout` é **100% reservado** para frames JSON-RPC 2.0 em NDJSON.
- **Zero `print()`** em código de produção do plugin. Use `logging.getLogger(__name__)` (redirecionado para `stderr` e `logs/engine.log`).
- **Zero porta TCP/HTTP/WebSocket local** para IPC: imports de `socket`, `http.server`, `flask`, `fastapi`, `uvicorn` e `aiohttp` são proibidos em plugins.
- **Zero `NaN`, `Infinity` ou `-Infinity`** em payloads JSON. Valide resultados numéricos com `math.isfinite()` antes de retornar (a serialização usa `allow_nan=False`).
- Operações longas devem emitir progresso via `emit_progress(percent, message, stage)` e verificar `cancel_event.is_set()` para cancelamento cooperativo.

## 3. Anti-Monólito & Tratamento Explícito de Erros

- Limite máximo de **`250` linhas por função ou método** em código de produção Python dos plugins. Quebre pipelines científicos em funções puras pequenas e coesas.
- **Zero `except:` nu** (bare except).
- **Zero `except Exception: pass` / `continue` / `...` silencioso** (nem `BaseException`). Todo erro deve ser tratado explicitamente, registrado via `logger` ou convertido em `RpcError` com código apropriado.

## 4. Rigor Científico & Oráculo Numérico

- Toda técnica portada do `lab-suite` (ou baseada em referência numérica externa) exige comparação automatizada com `scripts/oracle_compare.py`:
  - Tolerância padrão para cálculos determinísticos: **`rtol=1e-9, atol=1e-12`**.
  - Para ajustes iterativos/estocásticos, documente e justifique explicitamente `--rtol` e `--atol` nos testes do plugin.
- Todos os testes Python em `tests/` devem rodar com `-q` e isolar qualquer escrita em disco dentro de `tmp_path`.

## 5. Interface de Bancada Limpa (Anti-AI-Slop)

- Sem cards decorativos redundantes nem blocos de texto explicativo genérico ("AI filler").
- **Unidades físicas explícitas** em todos os eixos de gráficos, rótulos de controles e métricas exibidas.
- Hierarquia visual objetiva para trabalho científico: controles no inspetor, dados/gráficos em destaque no viewport principal.
- Exportação final de figuras pronta para publicação em **300–600 DPI** (sem recorte de legendas ou eixos).
