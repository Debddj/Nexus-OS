# Deployment Infrastructure

Production app images and orchestrator manifests are not yet provided.
`infrastructure/docker/docker-compose.prod.yml` provisions backing services only
(PostgreSQL, Redis, LiteLLM, and optional Ollama).

See `docs/phase-0/development-environment.md` for the current production
deployment procedure, host-access override, required environment variables, and
application launch steps.
