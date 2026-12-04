# AGENTS.md

## 1. Repository Scope

This repository is an independent project.

- Follow the instructions in this file and any applicable instructions within the active project scope.
- Keep all work within the requested scope.
- Do not assume that instructions from unrelated projects or parent directories apply to this repository.
- Preserve the existing architecture, project structure, and behavior unless the task explicitly requires changes.
- Prefer minimal, targeted changes over unnecessary refactoring.
- Never claim that a command, test, or verification step succeeded unless it was actually executed and its result was checked.

## 2. Protected Submodule: `benh_an_sv/`

`benh_an_sv/` is an independent Git submodule with its own workflow and operating instructions.

**Default policy: DO NOT ACCESS.**

Unless the user explicitly requests work involving `benh_an_sv/`:

- Do not enter or inspect the submodule.
- Do not read any files inside it, including its `AGENTS.md` or skill files.
- Do not scan, search, index, analyze, or execute anything inside it.
- Do not modify, create, delete, move, rename, or overwrite any of its files.
- Do not delegate tasks that require access to this submodule.
- Do not treat it as part of the current project's implementation or testing workflow.

Only access `benh_an_sv/` when the user explicitly authorizes a task involving it. Follow the scope of that authorization strictly.

## 3. Terra–Luna Coordination

### Terra — Main Agent

- Owns task planning, implementation, testing, and final reporting.
- Coordinates subagent work when independent analysis provides meaningful value.
- Evaluates and verifies all subagent findings.
- Retains responsibility for all final decisions and deliverables.

### Luna — Subagent

- Use the native Codex custom subagent named `luna`.
- Focus on independent investigation, bug analysis, risk assessment, and code review.
- Do not implement changes or modify repository files.
- Report concrete evidence, severity, affected files, and recommended corrections.
- Clearly distinguish confirmed defects from potential risks.

### Delegation Policy

- Delegate only when independent analysis is useful.
- Do not invoke Luna for trivial or obvious changes.
- Provide a narrow scope and clearly defined expected output.
- Avoid duplicate repository scans, repeated file reads, and unnecessary tool calls.
- Never delegate access to `benh_an_sv/` without explicit user authorization.

### Workflow

1. Terra investigates the task and creates an implementation plan.
2. Luna independently investigates when appropriate.
3. Terra implements the changes.
4. Luna reviews meaningful changes when appropriate.
5. Terra verifies the findings, runs relevant tests, and resolves remaining issues.
6. Terra reports actual changes, verification results, and known limitations.

**Final authority:** Terra owns the implementation and final decisions. Luna provides independent analysis and recommendations.
