---
name: kenthy-release-check
description: Roteiro determinístico pré-merge e pré-release do Kenthy em Windows CMD cobrindo auditoria de plugins, lint, testes Python/Rust/UI, build, smoke nativo Tauri e limpeza do git.
---

# Kenthy Release Check

Execute este roteiro determinístico **antes de qualquer merge em `main` ou release**.
Todos os comandos abaixo são **Windows CMD** (não use bash ou PowerShell).

## 1. Auditoria de Plugins, Lint e Testes Python

```cmd
.venv\Scripts\python.exe scripts\audit_plugin.py
.venv\Scripts\ruff.exe check engine scripts tests
.venv\Scripts\python.exe -m pytest tests -q
```

Critério de aprovação:
- `audit_plugin.py` retorna código `0` (zero violações).
- `ruff` retorna código `0` (zero alertas).
- `pytest` retorna código `0` (todos os testes verdes, isolados em `tmp_path`).

## 2. Testes e Lint do Shell Nativo Rust (Tauri)

```cmd
cargo test --manifest-path src-tauri\Cargo.toml
cargo clippy --manifest-path src-tauri\Cargo.toml --all-targets -- -D warnings
```

Critério de aprovação: código `0` em ambos, sem warnings.

## 3. Typecheck, Testes e Build da UI (React/TypeScript)

```cmd
npm --prefix ui run typecheck
npm --prefix ui test
npm --prefix ui run build
```

Critério de aprovação: código `0` em `typecheck`, `vitest` e `vite build`.

## 4. Smoke Nativo Tauri (Windows)

Inicie o shell desktop a partir da raiz do repositório:

```cmd
ui\node_modules\.bin\tauri.cmd dev
```

Verificações obrigatórias:
1. Confirme que a janela nativa abre e o indicador de conexão do motor mostra `system.health` saudável (`status: ok`, `plugin_errors: []` ou apenas erros esperados).
2. Inspecione os logs em `<data_dir>\logs\app.log` e `<data_dir>\logs\engine.log` (via botão de abrir pasta de logs na UI) e confirme ausência de tracebacks inesperados ou frames corrompidos em `stdout`.
3. Feche a janela nativa do Kenthy e confirme **`0` processos `python.exe` órfãos** deixados pelo sidecar:

```cmd
tasklist /FI "IMAGENAME eq python.exe"
```

## 5. Higiene do Repositório

```cmd
git status --short
```

Critério de aprovação:
- Nenhuma artefato gerado ou temporário rastreado (`.venv\`, `ui\node_modules\`, `ui\dist\`, `src-tauri\target\`, logs, arquivos `.kth` temporários).
- `ui\package-lock.json` e `src-tauri\Cargo.lock` permanecem rastreados.
- Apenas arquivos intencionais do escopo aparecem modificados ou prontos para commit.
