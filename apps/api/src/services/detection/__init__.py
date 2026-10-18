"""Detection services (WS-3): per-project monitor loop over live telemetry."""
from .monitor_loop import evaluate_project, run_detection_loop

__all__ = ["evaluate_project", "run_detection_loop"]
