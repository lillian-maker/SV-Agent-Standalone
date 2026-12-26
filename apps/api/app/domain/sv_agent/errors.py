class InvalidRunTransition(Exception):
    code = "RUN_TRANSITION_INVALID"


class InvalidReplicationAxis(Exception):
    code = "REPLICATION_AXIS_INVALID"


class InvalidTaskRevision(Exception):
    code = "TASK_REVISION_INVALID"


class InvalidTaskBrief(Exception):
    code = "TASK_BRIEF_INVALID"


class InvalidRunRevision(Exception):
    code = "RUN_REVISION_INVALID"


class InvalidRunPlan(Exception):
    code = "RUN_PLAN_INVALID"


class TaskNotFound(Exception):
    code = "TASK_NOT_FOUND"


class TaskRevisionConflict(Exception):
    code = "TASK_REVISION_CONFLICT"


class RunRevisionConflict(Exception):
    code = "RUN_REVISION_CONFLICT"


class RunNotFound(Exception):
    code = "RUN_NOT_FOUND"


class ToolRunNotFound(Exception):
    code = "TOOL_RUN_NOT_FOUND"


class ToolRunRevisionConflict(Exception):
    code = "TOOL_RUN_REVISION_CONFLICT"


class IdempotencyConflict(Exception):
    code = "IDEMPOTENCY_CONFLICT"


class ApprovalStale(Exception):
    code = "APPROVAL_STALE"


class ApprovalAlreadyDecided(Exception):
    code = "APPROVAL_ALREADY_DECIDED"


class HumanActorRequired(Exception):
    code = "HUMAN_ACTOR_REQUIRED"


class ActorUnauthorized(Exception):
    code = "ACTOR_UNAUTHORIZED"


class AuthorizationUnavailable(Exception):
    code = "AUTHORIZATION_UNAVAILABLE"


class EventSchemaUnsupported(Exception):
    code = "EVENT_SCHEMA_UNSUPPORTED"


class EventDigestMismatch(Exception):
    code = "EVENT_DIGEST_MISMATCH"


class JournalIntegrityError(Exception):
    code = "JOURNAL_INTEGRITY_ERROR"


class InvalidOperatingScope(Exception):
    code = "INVALID_OPERATING_SCOPE"


class RunAlreadySuperseded(Exception):
    code = "RUN_ALREADY_SUPERSEDED"


class SeparationOfDutiesViolation(Exception):
    code = "SEPARATION_OF_DUTIES_VIOLATION"


class SignoffActorInvalid(Exception):
    code = "SIGNOFF_ACTOR_INVALID"


class SignoffNotFound(Exception):
    code = "SIGNOFF_NOT_FOUND"

