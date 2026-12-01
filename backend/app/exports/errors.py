"""Export errors (Module 16). Each has a stable code, a safe message and an audit reason."""

from app.core.exceptions import AppError, ConflictError, InvalidInputError, NotFoundError, PermissionDeniedError


class ExportDeniedError(PermissionDeniedError):
    """Base class for refusals that are audited as ``export_denied`` / ``download_denied``."""

    reason = "not_permitted"


class ExportPermissionDeniedError(ExportDeniedError):
    code = "EXPORT_PERMISSION_DENIED"
    message = "You do not have permission to export this content."
    reason = "missing_permission"


class ExportDataNotPermittedError(ExportDeniedError):
    code = "EXPORT_DATA_NOT_PERMITTED"
    message = "Your data permissions allow you to view this result but not to export it."
    reason = "data_export_not_allowed"


class ExportAccessRevokedError(ExportDeniedError):
    code = "EXPORT_ACCESS_REVOKED"
    message = ("Your data permissions changed after this export was created, so it can no longer be downloaded. Run the "
               "query again and create a new export.")
    reason = "access_revoked"


class ExportSourceNotFoundError(NotFoundError):
    code = "EXPORT_SOURCE_NOT_FOUND"
    message = "The content to export was not found."
    reason = "source_not_found"


class ExportNotFoundError(NotFoundError):
    code = "EXPORT_NOT_FOUND"
    message = "The export was not found."


class ExportSourceUnavailableError(ConflictError):
    code = "EXPORT_SOURCE_UNAVAILABLE"
    message = "This content has no result that can be exported. Run the query again."
    reason = "source_unavailable"


class ExportResultExpiredError(ConflictError):
    code = "EXPORT_RESULT_EXPIRED"
    message = "The result rows are no longer kept. Run the query again, then export it."
    reason = "result_expired"


class ExportSourceWithheldError(ConflictError):
    code = "EXPORT_SOURCE_WITHHELD"
    message = ("This result is withheld because your data permissions or the query's context changed after it ran. "
               "Run the query again to export current data.")
    reason = "result_withheld"


class ExportIntegrityError(ConflictError):
    code = "EXPORT_SOURCE_INTEGRITY"
    message = "The stored result could not be verified, so it was not exported. Run the query again."
    reason = "integrity_failed"


class ExportFormatNotSupportedError(InvalidInputError):
    code = "EXPORT_FORMAT_NOT_SUPPORTED"
    message = "This content cannot be exported in that format."
    reason = "format_not_supported"


class ExportFormatDisabledError(InvalidInputError):
    code = "EXPORT_FORMAT_DISABLED"
    message = "This export format is turned off by your administrator."
    reason = "format_disabled"


class ExportTooLargeError(InvalidInputError):
    code = "EXPORT_TOO_MANY_ROWS"
    message = "The result has more rows than this installation allows in one export."
    reason = "too_many_rows"


class ExportActiveLimitError(AppError):
    status_code = 429
    code = "EXPORT_ACTIVE_LIMIT"
    message = "You already have as many exports in progress as allowed. Wait for one to finish."
    reason = "active_limit"

    def __init__(self) -> None:
        super().__init__(headers={"Retry-After": "5"})


class ExportNotReadyError(ConflictError):
    code = "EXPORT_NOT_READY"
    message = "This export is not ready to download."


class ExportExpiredError(AppError):
    status_code = 410
    code = "EXPORT_EXPIRED"
    message = "This export has expired and its file was deleted. Create the export again."


class ExportFileMissingError(AppError):
    status_code = 410
    code = "EXPORT_FILE_UNAVAILABLE"
    message = "The export file is no longer available. Create the export again."


class ExportNotCancellableError(ConflictError):
    code = "EXPORT_NOT_CANCELLABLE"
    message = "Only an export that is still waiting or being generated can be cancelled."


class ExportStorageUnavailableError(AppError):
    status_code = 503
    code = "EXPORT_STORAGE_UNAVAILABLE"
    message = "Export files cannot be stored right now. Try again later."
