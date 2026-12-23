"""Nexus OS — Model Registry, Discovery, Health Monitoring, and Routing package."""

from packages.model_registry.discovery import ModelDiscoveryService
from packages.model_registry.health import HealthMonitor
from packages.model_registry.models import (
    HealthStatus,
    ModelConfig,
    ModelEntry,
    ModelHealthState,
    normalize_capability,
)
from packages.model_registry.registry import ModelRegistry
from packages.model_registry.router import (
    BudgetChecker,
    BudgetCheckResult,
    BudgetExceededError,
    ModelRouter,
    NoAvailableModelError,
    RoutingConstraints,
    RoutingDecision,
    RoutingError,
    TaskClassification,
    TaskClassifier,
)

__all__ = [
    "BudgetCheckResult",
    "BudgetChecker",
    "BudgetExceededError",
    "HealthMonitor",
    "HealthStatus",
    "ModelConfig",
    "ModelDiscoveryService",
    "ModelEntry",
    "ModelHealthState",
    "ModelRegistry",
    "ModelRouter",
    "NoAvailableModelError",
    "RoutingConstraints",
    "RoutingDecision",
    "RoutingError",
    "TaskClassification",
    "TaskClassifier",
    "normalize_capability",
]
