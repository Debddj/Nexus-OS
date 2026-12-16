# Nexus OS — Git Branching Strategy & Development Workflow (Phase 0)

## Branch Hierarchy

```text
main (protected release baseline)
  └── develop (active integration branch)
        ├── feature/backend-foundation
        ├── feature/model-registry
        ├── feature/agent-orchestration
        ├── feature/memory-system
        └── feature/voice-assistant
```

### Branch Roles
- **`main`**: Always deployable, green tests and builds only. Receives merges from `develop` at milestone boundaries.
- **`develop`**: Integration branch where completed subsystem features converge before promotion to `main`.
- **`feature/<subsystem>`**: Short-lived subsystem branches created from `develop` (e.g., `feature/backend-foundation`, `feature/model-registry`, `feature/agent-orchestration`, `feature/memory-system`, `feature/voice-assistant`).
- **`fix/<issue>`**: Bug-fix branches branched from `develop` (or `main` for hotfixes).

---

## Pre-Merge Quality Gates

Before merging any `feature/*` branch into `develop` (or `develop` into `main`):
1. **Python test suite passes:** `python -m pytest -v tests`
2. **TypeScript type check passes:** `pnpm type-check` (`tsc --noEmit` in `apps/web`)
3. **Linting & build succeed:** `pnpm lint` and `pnpm build`
4. **No secrets committed:** `.env` and credentials stay excluded via `.gitignore`.

---

## Standard Feature Workflow

```bash
# 1. Start from an up-to-date develop branch
git checkout develop
git pull origin develop

# 2. Create a subsystem feature branch
git checkout -b feature/backend-foundation

# 3. Develop, commit atomically, and verify locally
python -m pytest -v tests
pnpm type-check

# 4. Push and open a PR targeting develop
git push -u origin feature/backend-foundation
```
