"""Nexus OS — Intent classifier for Central Intelligence (Phase 4 Step 4.2)."""

from __future__ import annotations

import re

from apps.worker.graphs.state import AutonomyLevel, IntentCategory, IntentResult

_RULES: list[tuple[IntentCategory, list[str], AutonomyLevel, str, bool]] = [
    (
        IntentCategory.SYSTEM_CONTROL,
        [
            r"\bdeploy\b",
            r"\bpush\s+(to\s+)?(prod|production|main|protected)\b",
            r"\bdelete\s+(external|database|table|bucket|server|cluster)\b",
            r"\breboot\b",
            r"\brestart\s+(server|cluster|service|docker)\b",
            r"\bdrop\s+table\b",
            r"\binstall\s+(system|global)\b",
            r"\bkube(ctl)?\s+(apply|delete)\b",
            r"\bterraform\s+(apply|destroy)\b",
            r"\brm\s+-rf\b",
        ],
        AutonomyLevel.SUPERVISED,
        "sensitive",
        True,
    ),
    (
        IntentCategory.DEBUGGING,
        [
            r"\bdebug\b",
            r"\bfix\s+(the\s+)?(bug|error|crash|failure|issue|test)\b",
            r"\btraceback\b",
            r"\bexception\b",
            r"\bstack\s*trace\b",
            r"\bfailing\s+test",
            r"\bwhy\s+is\s+.+\s+failing\b",
            r"\bbroken\b",
        ],
        AutonomyLevel.AUTONOMOUS,
        "workspace_write",
        False,
    ),
    (
        IntentCategory.SOFTWARE_DEVELOPMENT,
        [
            r"\b(create|build|implement|write|add|scaffold|refactor|generate)\b.*\b(api|endpoint|backend|frontend|app|application|service|module|component|feature|dockerfile|kubernetes|deployment|schema|migration|test|code|class|function)\b",
            r"\bsoftware\b",
            r"\bfastapi\b",
            r"\bnext\.?js\b",
            r"\breact\b",
            r"\bpython\s+script\b",
            r"\bunit\s+tests?\b",
        ],
        AutonomyLevel.AUTONOMOUS,
        "workspace_write",
        False,
    ),
    (
        IntentCategory.AUTOMATION,
        [
            r"\bautomate\b",
            r"\bschedule\b",
            r"\bcron\b",
            r"\bevery\s+(day|hour|week|morning|night)\b",
            r"\bwebhook\b",
            r"\btrigger\s+when\b",
            r"\bworkflow\b",
            r"\bpipeline\b",
        ],
        AutonomyLevel.ASSISTED,
        "workspace_write",
        False,
    ),
    (
        IntentCategory.FILE_OPERATION,
        [
            r"\b(read|list|copy|move|rename|delete|search|create|update|edit)\s+(the\s+)?(file|files|folder|directory|directories|dir)\b",
            r"\bproject\s+structure\b",
            r"\bfind\s+files?\b",
        ],
        AutonomyLevel.ASSISTED,
        "workspace_write",
        False,
    ),
    (
        IntentCategory.CONTENT_GENERATION,
        [
            r"\b(generate|create|write|draft|design|edit)\s+(an?\s+)?(image|video|audio|voiceover|podcast|poster|banner|blog|article|email|report|presentation|slides|readme|documentation)\b",
        ],
        AutonomyLevel.ASSISTED,
        "workspace_write",
        False,
    ),
    (
        IntentCategory.PROJECT_MANAGEMENT,
        [
            r"\b(create|update|list|assign|track|prioritize|close)\s+(a\s+)?(project|task|sprint|milestone|ticket|backlog|roadmap)\b",
            r"\bproject\s+status\b",
        ],
        AutonomyLevel.ASSISTED,
        "workspace_write",
        False,
    ),
    (
        IntentCategory.RESEARCH,
        [
            r"\bresearch\b",
            r"\bcompare\b",
            r"\binvestigate\b",
            r"\bbenchmark\b",
            r"\bfind\s+out\b",
            r"\blook\s+up\b",
            r"\bsurvey\b",
            r"\bsources?\b",
        ],
        AutonomyLevel.ASSISTED,
        "read",
        False,
    ),
]


class IntentClassifier:
    """Deterministic intent classifier identifying category, autonomy, and permissions."""

    def classify(self, text: str) -> IntentResult:
        normalized = (text or "").strip().lower()
        if not normalized:
            return IntentResult(
                category=IntentCategory.CHAT,
                autonomy_level=AutonomyLevel.CONVERSATIONAL,
                required_permission="read",
                requires_approval=False,
                confidence=0.5,
                rationale="Empty request defaults to conversational intent.",
                signals=[],
            )

        # Conversational explanation guard for "explain how X works" / "what is X"
        conversational_prefix = re.match(
            r"^(explain|what\s+is|what\s+are|how\s+does|how\s+do|why\s+does|tell\s+me\s+about|summarize)\b",
            normalized,
        )
        if conversational_prefix and not re.search(
            r"\b(deploy|delete|drop|install|create|build|implement|fix|refactor|write|push)\b",
            normalized,
        ):
            return IntentResult(
                category=IntentCategory.CHAT,
                autonomy_level=AutonomyLevel.CONVERSATIONAL,
                required_permission="read",
                requires_approval=False,
                confidence=0.92,
                rationale="Informational question requires conversational response only.",
                signals=[conversational_prefix.group(0)],
            )

        best_match: tuple[IntentCategory, AutonomyLevel, str, bool, list[str]] | None = None
        best_count = 0

        for category, patterns, autonomy, permission, approval in _RULES:
            matched: list[str] = []
            for pat in patterns:
                hit = re.search(pat, normalized)
                if hit:
                    matched.append(hit.group(0))
            if matched and len(matched) > best_count:
                best_count = len(matched)
                best_match = (category, autonomy, permission, approval, matched)

        if best_match is None:
            return IntentResult(
                category=IntentCategory.CHAT,
                autonomy_level=AutonomyLevel.CONVERSATIONAL,
                required_permission="read",
                requires_approval=False,
                confidence=0.75,
                rationale="No action workflow patterns matched; treating as conversational chat.",
                signals=[],
            )

        category, autonomy, permission, approval, signals = best_match

        # File read/list/search stays READ permission instead of WORKSPACE_WRITE
        if category == IntentCategory.FILE_OPERATION and re.search(
            r"\b(read|list|search|find|inspect|show|view)\b", normalized
        ) and not re.search(r"\b(create|update|edit|write|delete|copy|move|rename)\b", normalized):
            permission = "read"
            autonomy = AutonomyLevel.CONVERSATIONAL

        # Project list/status stays READ
        if category == IntentCategory.PROJECT_MANAGEMENT and re.search(
            r"\b(list|status|show|view|inspect)\b", normalized
        ) and not re.search(r"\b(create|update|assign|close|delete)\b", normalized):
            permission = "read"

        confidence = min(0.98, 0.72 + 0.08 * len(signals))
        return IntentResult(
            category=category,
            autonomy_level=autonomy,
            required_permission=permission,
            requires_approval=approval,
            confidence=round(confidence, 2),
            rationale=(
                f"Classified as {category.value} ({autonomy.value}) "
                f"requiring '{permission}' permission."
            ),
            signals=signals[:5],
        )
