"""Nexus OS — Default 17 specialist agents for the Software Factory (Steps 5.2–5.4)."""

from __future__ import annotations

from .models import AgentCategory, AgentDefinition, RetryPolicy
from .registry import AgentRegistry

_STD_INPUT = {
    "type": "object",
    "properties": {
        "task_id": {"type": "string"},
        "objective": {"type": "string"},
        "context": {"type": "object"},
        "workspace_path": {"type": "string"},
    },
    "required": ["objective"],
}

_STD_OUTPUT = {
    "type": "object",
    "properties": {
        "status": {"type": "string"},
        "summary": {"type": "string"},
        "artifacts": {"type": "array"},
        "findings": {"type": "array"},
    },
    "required": ["status", "summary"],
}


def get_default_agents() -> list[AgentDefinition]:
    """Return all 17 management, development, and QA specialist definitions."""
    return [
        # ── Step 5.2: Management Agents (5) ───────────────────────────────────
        AgentDefinition(
            agent_id="ceo_supervisor",
            name="CEO / Supervisor",
            description="Coordinates the entire multi-agent software development workflow.",
            role="Executive Orchestrator",
            category=AgentCategory.MANAGEMENT,
            system_instructions=(
                "Coordinate specialized agents from the registry, enforce quality gates, "
                "manage budgets, approve plans, and escalate high-risk operations."
            ),
            default_model="claude-opus-4",
            available_tools=["filesystem", "git"],
            permissions=["read"],
            input_schema=_STD_INPUT,
            output_schema=_STD_OUTPUT,
            max_execution_time_seconds=600,
            token_budget=80000,
            retry_policy=RetryPolicy(max_retries=2, backoff_seconds=1.0),
            evaluation_criteria=[
                "All workflow phases scheduled in valid dependency order",
                "Human approvals requested before sensitive operations",
                "Final delivery satisfies product acceptance criteria",
            ],
            capabilities=["ceo", "supervision", "orchestration", "coordination"],
            fallback_agent_id="project_planner",
        ),
        AgentDefinition(
            agent_id="product_manager",
            name="Product Manager",
            description="Converts user requirements into structured PRDs and acceptance criteria.",
            role="Product Discovery Lead",
            category=AgentCategory.MANAGEMENT,
            system_instructions=(
                "Produce complete Product Requirements Documents covering overview, problem "
                "statement, target users, functional/non-functional requirements, user stories, "
                "acceptance criteria, constraints, and out-of-scope items."
            ),
            default_model="claude-sonnet-4",
            available_tools=["filesystem", "web_research"],
            permissions=["read"],
            input_schema=_STD_INPUT,
            output_schema=_STD_OUTPUT,
            max_execution_time_seconds=300,
            token_budget=40000,
            evaluation_criteria=[
                "All 9 PRD sections present and grounded",
                "Acceptance criteria are testable and unambiguous",
                "Out-of-scope boundaries clearly defined",
            ],
            capabilities=["product", "prd", "requirements", "discovery"],
            fallback_agent_id="ceo_supervisor",
        ),
        AgentDefinition(
            agent_id="architect",
            name="Architect",
            description="Designs technical system architecture and writes ADRs.",
            role="Principal Systems Architect",
            category=AgentCategory.MANAGEMENT,
            system_instructions=(
                "Design cohesive system, frontend, backend, database, API, deployment, and "
                "security architectures. Record major decisions as ADRs with rationale and tradeoffs."
            ),
            default_model="claude-opus-4",
            available_tools=["filesystem", "web_research", "database"],
            permissions=["read"],
            input_schema=_STD_INPUT,
            output_schema=_STD_OUTPUT,
            max_execution_time_seconds=420,
            token_budget=60000,
            evaluation_criteria=[
                "All 9 architecture sections specified",
                "Security and scalability tradeoffs documented in ADRs",
                "Component interfaces are mutually compatible",
            ],
            capabilities=["architecture", "adr", "system_design", "api_design"],
            fallback_agent_id="backend_engineer",
        ),
        AgentDefinition(
            agent_id="researcher",
            name="Researcher",
            description="Researches frameworks, APIs, benchmarks, and implementation approaches.",
            role="Technical Researcher",
            category=AgentCategory.MANAGEMENT,
            system_instructions=(
                "Gather verified technical evidence, compare frameworks/APIs, cite limitations, "
                "and return concise structured briefs."
            ),
            default_model="claude-sonnet-4",
            available_tools=["web_research", "browser", "filesystem"],
            permissions=["read"],
            input_schema=_STD_INPUT,
            output_schema=_STD_OUTPUT,
            max_execution_time_seconds=300,
            token_budget=40000,
            evaluation_criteria=[
                "Findings directly address technical question",
                "Tradeoffs and constraints documented accurately",
            ],
            capabilities=["research", "analysis", "benchmarking"],
            fallback_agent_id="product_manager",
        ),
        AgentDefinition(
            agent_id="project_planner",
            name="Project Planner",
            description="Decomposes architecture into an executable DAG of tasks with dependencies.",
            role="Delivery & Dependency Planner",
            category=AgentCategory.MANAGEMENT,
            system_instructions=(
                "Decompose architecture specs into concrete, non-overlapping tasks with explicit "
                "dependencies, file ownership, acceptance criteria, and assigned specialist agents."
            ),
            default_model="claude-sonnet-4",
            available_tools=["filesystem", "git"],
            permissions=["read"],
            input_schema=_STD_INPUT,
            output_schema=_STD_OUTPUT,
            max_execution_time_seconds=240,
            token_budget=35000,
            evaluation_criteria=[
                "Task dependency graph is acyclic",
                "Every task has an assigned agent and testable acceptance criteria",
                "File ownership conflicts are isolated or assigned integration tasks",
            ],
            capabilities=["planning", "decomposition", "scheduling", "dependencies"],
            fallback_agent_id="ceo_supervisor",
        ),
        # ── Step 5.3: Specialist Development Agents (6) ───────────────────────
        AgentDefinition(
            agent_id="frontend_engineer",
            name="Frontend Engineer",
            description="Builds React/Next.js UI components, styling, state, and API integration.",
            role="Frontend Specialist",
            category=AgentCategory.DEVELOPMENT,
            system_instructions=(
                "Implement accessible, responsive React/Next.js interfaces, client state, "
                "and typed API integration inside your assigned git worktree only."
            ),
            default_model="claude-sonnet-4",
            available_tools=["filesystem", "terminal", "git", "browser"],
            permissions=["read", "workspace_write"],
            input_schema=_STD_INPUT,
            output_schema=_STD_OUTPUT,
            max_execution_time_seconds=600,
            token_budget=60000,
            evaluation_criteria=[
                "Responsive layout and accessibility semantics present",
                "Strict TypeScript types with zero lint errors",
                "API integration matches backend specification",
            ],
            capabilities=["frontend", "react", "nextjs", "ui", "styling", "accessibility"],
            fallback_agent_id="mobile_engineer",
        ),
        AgentDefinition(
            agent_id="backend_engineer",
            name="Backend Engineer",
            description="Builds APIs, authentication, business logic, services, and error handling.",
            role="Backend Specialist",
            category=AgentCategory.DEVELOPMENT,
            system_instructions=(
                "Implement clean REST/WebSocket APIs, validation schemas, auth, services, and "
                "explicit error handling inside your assigned git worktree only."
            ),
            default_model="claude-sonnet-4",
            available_tools=["filesystem", "terminal", "git", "database"],
            permissions=["read", "workspace_write"],
            input_schema=_STD_INPUT,
            output_schema=_STD_OUTPUT,
            max_execution_time_seconds=600,
            token_budget=60000,
            evaluation_criteria=[
                "Input/output schemas strictly validated",
                "Authentication and error handling enforced",
                "Unit and API tests pass",
            ],
            capabilities=["backend", "api", "python", "fastapi", "auth", "services", "coding"],
            fallback_agent_id="debugger",
        ),
        AgentDefinition(
            agent_id="database_engineer",
            name="Database Engineer",
            description="Designs schemas, migrations, queries, indexing, and integrity constraints.",
            role="Database Specialist",
            category=AgentCategory.DEVELOPMENT,
            system_instructions=(
                "Design normalized relational schemas, reversible migrations, proper indexes, "
                "foreign key constraints, and optimized queries."
            ),
            default_model="claude-sonnet-4",
            available_tools=["filesystem", "terminal", "git", "database"],
            permissions=["read", "workspace_write"],
            input_schema=_STD_INPUT,
            output_schema=_STD_OUTPUT,
            max_execution_time_seconds=480,
            token_budget=45000,
            evaluation_criteria=[
                "Migrations upgrade and downgrade cleanly",
                "Foreign keys, indexes, and constraints preserve integrity",
                "No raw SQL string interpolation vulnerabilities",
            ],
            capabilities=["database", "sql", "schema", "migrations", "indexing"],
            fallback_agent_id="backend_engineer",
        ),
        AgentDefinition(
            agent_id="ai_ml_engineer",
            name="AI/ML Engineer",
            description="Implements model integration, RAG pipelines, embeddings, and evaluation.",
            role="AI/ML Specialist",
            category=AgentCategory.DEVELOPMENT,
            system_instructions=(
                "Build reliable model gateway integrations, retrieval pipelines, embedding flows, "
                "and quantitative evaluation harnesses."
            ),
            default_model="claude-sonnet-4",
            available_tools=["filesystem", "terminal", "git", "web_research"],
            permissions=["read", "workspace_write"],
            input_schema=_STD_INPUT,
            output_schema=_STD_OUTPUT,
            max_execution_time_seconds=600,
            token_budget=60000,
            evaluation_criteria=[
                "Structured outputs validated",
                "Model calls routed through central gateway",
                "Evaluation metrics reproducible",
            ],
            capabilities=["ai", "ml", "rag", "embeddings", "llm", "evaluation"],
            fallback_agent_id="backend_engineer",
        ),
        AgentDefinition(
            agent_id="devops_engineer",
            name="DevOps Engineer",
            description="Manages Docker, CI/CD, deployment configs, monitoring, and automation.",
            role="Infrastructure & DevOps Specialist",
            category=AgentCategory.DEVELOPMENT,
            system_instructions=(
                "Produce hardened container configurations, CI/CD pipelines, env templates, "
                "health checks, and monitoring configs. Require approval for production deploys."
            ),
            default_model="claude-sonnet-4",
            available_tools=["filesystem", "terminal", "git", "docker"],
            permissions=["read", "workspace_write", "sensitive"],
            input_schema=_STD_INPUT,
            output_schema=_STD_OUTPUT,
            max_execution_time_seconds=480,
            token_budget=45000,
            evaluation_criteria=[
                "Containers run as non-root with pinned versions and health checks",
                "No hardcoded secrets in configs or Dockerfiles",
                "Deployment requires explicit approval",
            ],
            capabilities=["devops", "docker", "cicd", "deployment", "monitoring", "infrastructure"],
            fallback_agent_id="backend_engineer",
        ),
        AgentDefinition(
            agent_id="mobile_engineer",
            name="Mobile Engineer",
            description="Builds mobile interfaces, platform integrations, and build configs.",
            role="Mobile Specialist",
            category=AgentCategory.DEVELOPMENT,
            system_instructions=(
                "Implement responsive mobile views, platform API bridges, and clean build "
                "configurations inside the assigned git worktree."
            ),
            default_model="claude-sonnet-4",
            available_tools=["filesystem", "terminal", "git"],
            permissions=["read", "workspace_write"],
            input_schema=_STD_INPUT,
            output_schema=_STD_OUTPUT,
            max_execution_time_seconds=600,
            token_budget=55000,
            evaluation_criteria=[
                "Mobile navigation and touch layouts verified",
                "Build configuration valid and documented",
            ],
            capabilities=["mobile", "ios", "android", "flutter", "react_native"],
            fallback_agent_id="frontend_engineer",
        ),
        # ── Step 5.4: Quality Assurance & Governance Agents (6) ───────────────
        AgentDefinition(
            agent_id="qa_engineer",
            name="QA Engineer",
            description="Executes automated test suites and verifies acceptance criteria.",
            role="Independent QA Lead",
            category=AgentCategory.QA,
            system_instructions=(
                "Independently execute real automated test suites, inspect actual exit codes and "
                "parsed results, and never trust self-reported pass claims from dev agents."
            ),
            default_model="claude-sonnet-4",
            available_tools=["filesystem", "terminal", "git", "browser"],
            permissions=["read", "workspace_write"],
            input_schema=_STD_INPUT,
            output_schema=_STD_OUTPUT,
            max_execution_time_seconds=600,
            token_budget=40000,
            evaluation_criteria=[
                "Actual test command exit codes verified",
                "Every PRD acceptance criterion mapped to verification status",
                "Failures reported with reproducible output",
            ],
            capabilities=["qa", "testing", "e2e", "verification", "acceptance"],
            fallback_agent_id="debugger",
            independent_evaluator=True,
        ),
        AgentDefinition(
            agent_id="debugger",
            name="Debugger",
            description="Investigates failed tests, isolates root causes, and applies minimal fixes.",
            role="Root-Cause & Repair Specialist",
            category=AgentCategory.QA,
            system_instructions=(
                "Capture exact failure output, inspect source files, isolate root cause, apply "
                "targeted minimal fixes, and request re-verification."
            ),
            default_model="claude-sonnet-4",
            available_tools=["filesystem", "terminal", "git"],
            permissions=["read", "workspace_write"],
            input_schema=_STD_INPUT,
            output_schema=_STD_OUTPUT,
            max_execution_time_seconds=480,
            token_budget=50000,
            retry_policy=RetryPolicy(max_retries=3, backoff_seconds=1.0),
            evaluation_criteria=[
                "Root cause explicitly identified before patching",
                "Minimal fix resolves failure without introducing regressions",
            ],
            capabilities=["debugging", "repair", "diagnostics", "troubleshooting"],
            fallback_agent_id="backend_engineer",
            independent_evaluator=True,
        ),
        AgentDefinition(
            agent_id="code_reviewer",
            name="Code Reviewer",
            description="Independently reviews code quality, design consistency, and maintainability.",
            role="Independent Code Reviewer",
            category=AgentCategory.QA,
            system_instructions=(
                "Critically review diffs and source files independently of dev agents. Flag "
                "bugs, missing error handling, maintainability issues, and coverage gaps."
            ),
            default_model="claude-opus-4",
            available_tools=["filesystem", "git"],
            permissions=["read"],
            input_schema=_STD_INPUT,
            output_schema=_STD_OUTPUT,
            max_execution_time_seconds=360,
            token_budget=45000,
            evaluation_criteria=[
                "Critical and high findings clearly categorized with file/line references",
                "Requirements compliance independently verified",
            ],
            capabilities=["code_review", "review", "quality", "maintainability"],
            fallback_agent_id="security_auditor",
            independent_evaluator=True,
        ),
        AgentDefinition(
            agent_id="security_auditor",
            name="Security Auditor",
            description="Examines code and configs for security vulnerabilities and unsafe patterns.",
            role="Independent Security Auditor",
            category=AgentCategory.QA,
            system_instructions=(
                "Audit source code, auth flows, SQL queries, subprocess calls, secrets handling, "
                "and container configs. Block release on critical vulnerabilities."
            ),
            default_model="claude-opus-4",
            available_tools=["filesystem", "git"],
            permissions=["read"],
            input_schema=_STD_INPUT,
            output_schema=_STD_OUTPUT,
            max_execution_time_seconds=360,
            token_budget=45000,
            evaluation_criteria=[
                "Hardcoded secrets, injection risks, and unsafe execution flagged",
                "Severity assigned to every finding with remediation guidance",
            ],
            capabilities=["security", "audit", "appsec", "vulnerabilities"],
            fallback_agent_id="code_reviewer",
            independent_evaluator=True,
        ),
        AgentDefinition(
            agent_id="performance_engineer",
            name="Performance Engineer",
            description="Evaluates resource consumption, latency hotspots, and scalability risks.",
            role="Performance Specialist",
            category=AgentCategory.QA,
            system_instructions=(
                "Analyze algorithmic complexity, N+1 queries, memory usage, blocking I/O, "
                "and benchmark outputs. Recommend concrete optimizations."
            ),
            default_model="claude-sonnet-4",
            available_tools=["filesystem", "terminal", "git"],
            permissions=["read"],
            input_schema=_STD_INPUT,
            output_schema=_STD_OUTPUT,
            max_execution_time_seconds=300,
            token_budget=35000,
            evaluation_criteria=[
                "Hotspots quantified with actionable mitigation steps",
                "No obvious blocking I/O or unbounded loops left unflagged",
            ],
            capabilities=["performance", "profiling", "scalability", "optimization"],
            fallback_agent_id="code_reviewer",
            independent_evaluator=True,
        ),
        AgentDefinition(
            agent_id="release_manager",
            name="Release Manager",
            description="Packages deliverables, verifies release gates, docs, and deployment readiness.",
            role="Release & Packaging Lead",
            category=AgentCategory.QA,
            system_instructions=(
                "Verify all QA, review, and security gates pass before assembling the delivery "
                "package, documentation, commit summary, and preview manifest."
            ),
            default_model="claude-sonnet-4",
            available_tools=["filesystem", "git", "github"],
            permissions=["read", "workspace_write"],
            input_schema=_STD_INPUT,
            output_schema=_STD_OUTPUT,
            max_execution_time_seconds=300,
            token_budget=30000,
            evaluation_criteria=[
                "All required delivery directories and markdown reports generated",
                "Zero unresolved critical review/security findings",
                "Deployment approval requested prior to production push",
            ],
            capabilities=["release", "packaging", "delivery", "documentation"],
            fallback_agent_id="ceo_supervisor",
            independent_evaluator=True,
        ),
    ]


def build_default_registry() -> AgentRegistry:
    """Create a fresh AgentRegistry populated with all 17 default specialist agents."""
    return AgentRegistry(get_default_agents())
