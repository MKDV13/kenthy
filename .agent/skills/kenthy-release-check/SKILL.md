---
name: kenthy-release-check
description: Roteiro determinístico pré-merge e pré-release do Kenthy em Windows CMD cobrindo auditoria de plugins, lint, testes Python/Rust/UI, build, smoke nativo Tauri e limpeza do git.
---

# Kenthy Release Check

Execute este roteiro determinístico **antes de qualquer merge em `main` ou release**.
Todos os comandos abaixo são **Windows CMD** (não use bash ou PowerShell).

## 1. Versões, Auditoria, Lint e Testes Python

```cmd
.venv\Scripts\python.exe scripts\check_versions.py
.venv\Scripts\python.exe scripts\audit_plugin.py
.venv\Scripts\ruff.exe check engine scripts tests
.venv\Scripts\python.exe -m pytest tests -q
```

Para releases com tag, valide também a paridade da tag:

```cmd
.venv\Scripts\python.exe scripts\check_versions.py --tag v<X.Y.Z>
```

Critério de aprovação:
- `check_versions.py` retorna código `0` (mesma versão em `tauri.conf.json`, `Cargo.toml`, `ui/package.json` e `engine/__init__.py`).
- `audit_plugin.py` retorna código `0` (zero violações).
- `ruff` retorna código `0` (zero alertas).
- `pytest` retorna código `0` (todos os testes verdes, isolados em `tmp_path`).

## 1.1 Empacotamento do Sidecar e Integridade do Ícone

```cmd
.venv\Scripts\python.exe scripts\build_sidecar.py
dir src-tauri\binaries\kenthy-engine*.exe
.venv\Scripts\python.exe -c "from pathlib import Path; p=Path('src-tauri/icons/icon.ico'); b=p.read_bytes(); assert b.startswith(b'\x00\x00\x01\x00') and len(b)>0, 'icon.ico invalido'; print('OK icon.ico', len(b), 'bytes')"
```

Critério de aprovação:
- `build_sidecar.py` conclui com código `0` e gera `src-tauri\binaries\kenthy-engine-<target>.exe`.
- `src-tauri\icons\icon.ico` existe, não está vazio e possui assinatura ICO válida (`00 00 01 00`).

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
3. Feche a janela nativa do Kenthy e confirme **`0` processos `python.exe` e `kenthy-engine*.exe` órfãos** deixados pelo sidecar:

```cmd
tasklist /FI "IMAGENAME eq python.exe"
tasklist /FI "IMAGENAME eq kenthy-engine*"
```

## 5. Higiene do Repositório

```cmd
git status --short
```

Critério de aprovação:
- Nenhuma artefato gerado ou temporário rastreado (`.venv\`, `ui\node_modules\`, `ui\dist\`, `src-tauri\target\`, logs, arquivos `.kenthy` temporários).
- `ui\package-lock.json` e `src-tauri\Cargo.lock` permanecem rastreados.
- Apenas arquivos intencionais do escopo aparecem modificados ou prontos para commit.
