---
inclusion: always
---

# Documentation Policy — Project Override (Homeflix)

This file extends the shared baseline located at `~/.ai/policies/documentation-policy.md`. It defines project-specific overrides that take strict precedence over global defaults.

## Language Rules
- **Project Documentation & Artifacts**: All generated documentation, markdown files, comments, and docstrings in this repository MUST be written in **Italian**.
- **Internal Reasoning & Chat**: Use **English** for internal reasoning, tool planning, and user chat responses (unless requested otherwise) to maximize token efficiency and reasoning accuracy.

## Project Role-to-File Mapping
- **STATUS & DECISIONS**: `docs/wiki/todo.md` (stato corrente) + `docs/wiki/roadmap.md` (storico decisioni, append-only)
- **TECHNICAL DOCUMENTATION**: `docs/wiki/architecture.md` + `docs/wiki/network-security.md` (più commenti/docstring nel codice)
- **USER / SETUP GUIDE**: `README.md` + `docs/wiki/setup.md` (manuali operativi: `docs/ADMIN_MANUAL.md`, `docs/DISASTER_RECOVERY.md`)
- **CONTEXT FOR AI**: `CONTEXT.md` (radice, in italiano per override)
- **Hub documentazione**: `docs/wiki/index.md`