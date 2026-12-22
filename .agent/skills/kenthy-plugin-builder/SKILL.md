---
name: kenthy-plugin-builder
description: Fluxo operacional em 3 paradas obrigatórias para criar ou evoluir plugins científicos isolados no Kenthy (contrato, motor Python com oráculo numérico e UI React/TS com validação nativa Windows).
---

# Kenthy Plugin Builder

Use esta skill sempre que criar ou evoluir uma técnica científica em `engine/plugins/<slug>/` e `ui/src/plugins/<slug>/`.
Todo plugin deve cumprir integralmente o [piso de qualidade](references/piso-qualidade.md) e as regras globais de `AGENTS.md`.

Todos os comandos abaixo são **Windows CMD** (não use sintaxe bash ou PowerShell).

---

## Parada 1 — Contrato & Escopo

Antes de escrever qualquer código de plugin:

1. Leia `AGENTS.md`, `schemas/plugin.schema.json`, `schemas/rpc.schema.json`, `schemas/dataset.schema.json` e `references/piso-qualidade.md`.
2. Defina explicitamente com o usuário (sem inventar escopo fora da técnica pedida):
   - `slug` (regex `^[a-z][a-z0-9_-]{1,47}$`, idêntico ao nome das pastas e a `manifest.json["id"]`).
   - `order` (inteiro único de ordenação no trilho de plugins).
   - `extensions` suportadas (ex.: `[".csv", ".txt"]`).
   - Lista de `actions` JSON-RPC (`name`, `label`, `description`, `supports_progress`, `supports_cancel`).
   - Formato exato do payload de resposta, incluindo unidades físicas explícitas de todas as séries e métricas.
   - Módulo oráculo no `lab-suite` (quando a técnica for portada ou tiver referência numérica externa), com tolerância esperada (`rtol=1e-9, atol=1e-12` por padrão para cálculos determinísticos; tolerância justificada para ajustes iterativos).

**Gate da Parada 1:** não avance para código enquanto `slug`, `actions`, payload de resposta (com unidades) e referência oráculo (se aplicável) não estiverem fechados.

---

## Parada 2 — Motor Python + Oráculo Numérico

1. Gere a estrutura oficial do plugin (motor e UI) a partir de `engine\plugins\_template\` e `ui\src\plugins\_template\` usando exclusivamente `scripts\new_plugin.py`:

```cmd
.venv\Scripts\python.exe scripts\new_plugin.py <slug>
```

   O gerador cria `engine\plugins\<slug>\` (`manifest.json`, `plugin.py`, `parser.py`, `analysis.py`, `plotting.py`) e `ui\src\plugins\<slug>\` sem sobrescrever arquivos existentes e sem registrar automaticamente a UI.

2. Ajuste `engine/plugins/<slug>/manifest.json` para cumprir `schemas/plugin.schema.json` e garantir `manifest["id"] == "<slug>"`.
3. Implemente em `engine/plugins/<slug>/` (`plugin.py`, `parser.py`, `analysis.py`, `plotting.py`):
   - **Reúso de núcleo:** reutilize os utilitários compartilhados de `engine.core.*` (`engine.core.plotting`, `engine.core.export_bundle`, `engine.core.json_safe`, `engine.core.tabular`, `engine.core.style`, `engine.core.batch`) em vez de duplicar lógica local.
   - **Imports pesados 100% lazy:** mantenha `numpy`, `pandas`, `scipy`, `matplotlib` e `xlrd` fora do topo do módulo (importados apenas dentro de funções ou sob `if TYPE_CHECKING:`).
   - **Camada 1 pura** (funções científicas determinísticas sem I/O de rede, sem estado global mutável, fáceis de testar isoladamente).
   - **Camada 2 RPC** (`handle_action(action, params, emit_progress, cancel_event) -> dict[str, Any]`):
     - Emita progresso real com `emit_progress(percent, message, stage)`.
     - Respeite `cancel_event.is_set()` levantando `CancelledError`.
     - Use `logging.getLogger(__name__)`; **nunca** use `print()` nem escreva diretamente em `stdout`.
     - Valide entradas e retorne apenas números finitos (`math.isfinite` / `sanitize_json_value`), sem `NaN` ou `Infinity`.
     - Mantenha toda função/método com no máximo `250` linhas e zero `except:` nu ou `except Exception: pass`/`continue` silencioso.
4. Crie testes unitários isolados em `tmp_path` dentro de `tests/test_plugin_<slug>.py`.
5. Execute os gates da Parada 2:

```cmd
.venv\Scripts\python.exe scripts\audit_plugin.py
.venv\Scripts\ruff.exe check engine scripts tests
.venv\Scripts\python.exe -m pytest tests\test_plugin_<slug>.py tests\test_schemas.py -q
```

6. Quando houver módulo oráculo no `lab-suite`, gere os JSONs `actual.json` e `expected.json` em diretório temporário e compare:

```cmd
.venv\Scripts\python.exe scripts\oracle_compare.py actual.json expected.json --rtol 1e-9 --atol 1e-12
```

**Gate da Parada 2:** zero violações no `audit_plugin.py`, zero alertas no `ruff`, testes passando e divergência `0` no `oracle_compare.py` (quando aplicável).

---

## Parada 3 — UI React/TS Interativa + Validação Nativa

1. Confirme o esqueleto `ui\src\plugins\<slug>\index.tsx` já criado por `scripts\new_plugin.py <slug>` a partir de `ui\src\plugins\_template\`.

2. Registre **apenas** a entrada do novo plugin em `ui/src/plugins/registry.ts` (zero imports cruzados para outros plugins).
3. Implemente a visualização interativa e o inspetor seguindo `references/piso-qualidade.md`:
   - Tipagem estrita compatível com `ui/src/core/types.ts` e `ui/src/plugins/registry.ts`.
   - Unidades físicas explícitas em todos os eixos e métricas.
   - Interface de bancada limpa (sem cards decorativos redundantes nem texto genérico explicativo).
   - Exportação final pronta para publicação em 300–600 DPI quando a técnica produzir gráficos.
4. Execute os gates estáticos e de build:

```cmd
.venv\Scripts\python.exe scripts\audit_plugin.py
npm --prefix ui run typecheck
npm --prefix ui test
npm --prefix ui run build
```

5. Faça o smoke nativo no Windows com o aplicativo Tauri:

```cmd
ui\node_modules\.bin\tauri.cmd dev
```

   - Confirme que a janela abre, o plugin aparece sem erros em `plugin_errors`, a ação principal executa e exibe resultados com unidades corretas.
   - Feche a janela e confirme `0` processos `python.exe` órfãos do sidecar:

```cmd
tasklist /FI "IMAGENAME eq python.exe"
```

**Gate da Parada 3:** `audit_plugin.py` limpo, `typecheck`/`test`/`build` verdes, smoke nativo validado e `0` processos `python.exe` órfãos após encerrar o app.
