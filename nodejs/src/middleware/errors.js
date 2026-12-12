class HttpError extends Error {
  constructor(status, code, message) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

function notFound(req, res, next) {
  next(new HttpError(404, 'NOT_FOUND', 'The requested endpoint does not exist.'));
}

function createErrorHandler(logger) {
  return (error, req, res, next) => {
    if (res.headersSent) return next(error);

    let status = 500;
    let code = 'INTERNAL_ERROR';
    let message = 'The integration service could not complete the request.';

    if (error instanceof HttpError) {
      ({ status, code, message } = error);
    } else if (error.type === 'entity.too.large') {
      status = 413;
      code = 'PAYLOAD_TOO_LARGE';
      message = 'The request body exceeds the 100 KB limit.';
    } else if (error.type === 'entity.parse.failed') {
      status = 400;
      code = 'INVALID_JSON';
      message = 'The request body must contain valid JSON.';
    } else if (error.status === 400 || error.status === 415) {
      status = error.status;
      code = 'INVALID_REQUEST';
      message = 'The request body or encoding is unsupported.';
    }

    logger.error('request_failed', { requestId: req.requestId, status, code });
    return res.status(status).json({
      error: { code, message, requestId: req.requestId },
    });
  };
}

module.exports = { HttpError, notFound, createErrorHandler };
