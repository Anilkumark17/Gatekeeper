"""
Evaluator data models for structured reporting.
"""

from dataclasses import dataclass, field, asdict
from typing import List, Dict, Any, Optional


@dataclass
class TestFailure:
    test_id: str
    error_type: str
    message: str
    traceback: str


@dataclass
class TestSummary:
    total_tests: int
    passed: int
    failed: int
    skipped: int
    duration_seconds: float


@dataclass
class EvaluationReport:
    status: str # "PASS" or "FAIL"
    repo: str
    stage_id: str
    summary: TestSummary
    requirements: Dict[str, Any]
    baseline_regressions: List[str]
    failures: List[Dict[str, Any]] = field(default_factory=list)
    suites: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
