from datetime import datetime


class CourseNotFoundError(Exception):
    """The requested course does not exist."""


class AssignmentNotFoundError(Exception):
    """The requested assignment does not exist."""


class SubmissionNotFoundError(Exception):
    """The requested submission does not exist."""


class WebhookResultNotApplicableError(Exception):
    """The webhook operation is not pending or processing for this entity."""


class ReviewNotFoundError(Exception):
    """The requested review does not exist."""


class ReviewAlreadyExistsError(Exception):
    """The submission already has a review of this type."""


class AutomaticReviewReadOnlyError(Exception):
    """Automatic reviews cannot be edited through the API."""


class SubmissionAttemptsLimitExceededError(Exception):
    """A submission would exceed the assignment attempt limit."""


class ApplicationNotConfiguredError(RuntimeError):
    """The web application has no configured composition root."""


class IntegrationRequestError(Exception):
    """Base error exposed by an integration handler port."""


class RetryableIntegrationRequestError(IntegrationRequestError):
    def __init__(
        self,
        message: str,
        *,
        retry_after_at: datetime | None = None,
        status_code: int | None = None,
    ) -> None:
        self.retry_after_at = retry_after_at
        self.status_code = status_code
        super().__init__(message)


class PermanentIntegrationRequestError(IntegrationRequestError):
    """An integration request failed in a way that should not be retried."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        self.status_code = status_code
        super().__init__(message)
