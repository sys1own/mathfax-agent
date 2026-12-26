"""Fail-closed exception hierarchy. Every error carries the process exit code it maps to."""

from __future__ import annotations

from mathfax_agent.schemas.exit_codes import MathfaxExitCode


class MathfaxError(Exception):
    exit_code = MathfaxExitCode.RUNTIME_OR_CLI_ERROR
    reason_code = "RUNTIME_ERROR"

    def __init__(self, message: str, reason_code: str | None = None) -> None:
        super().__init__(message)
        if reason_code:
            self.reason_code = reason_code


class PreflightRefused(MathfaxError):
    exit_code = MathfaxExitCode.INCONCLUSIVE_OPEN_BOUNDARY
    reason_code = "PREFLIGHT_REFUSED"


class AutoformalizationRejected(MathfaxError):
    exit_code = MathfaxExitCode.INCONCLUSIVE_OPEN_BOUNDARY
    reason_code = "AUTOFORMALIZATION_REJECTED"


class SpecError(MathfaxError):
    reason_code = "SPEC_INVALID"


class ConfigError(MathfaxError):
    reason_code = "CONFIG_ERROR"


class IntegrityError(MathfaxError):
    exit_code = MathfaxExitCode.FATAL_INTEGRITY_HALT
    reason_code = "FATAL_INTEGRITY_HALT"


class ToolchainError(MathfaxError):
    exit_code = MathfaxExitCode.FATAL_TOOLCHAIN_HALT
    reason_code = "FATAL_TOOLCHAIN_HALT"


class BudgetExhausted(MathfaxError):
    exit_code = MathfaxExitCode.BUDGET_EXHAUSTED_CHECKPOINTED
    reason_code = "BUDGET_EXHAUSTED_CHECKPOINTED"


class SandboxTimeoutError(MathfaxError):
    reason_code = "SOLVER_TIMEOUT"


class ProviderError(MathfaxError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}", reason_code=code)
        self.code = code
