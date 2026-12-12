const { randomUUID } = require('node:crypto');
const express = require('express');
const cors = require('cors');
const { config: defaultConfig } = require('./config/env');
const defaultLogger = require('./config/logger');
const healthRouter = require('./routes/health');
const { HttpError, notFound, createErrorHandler } = require('./middleware/errors');

function createApp(config = defaultConfig, logger = defaultLogger) {
  const app = express();
  app.disable('x-powered-by');

  app.use((req, res, next) => {
    req.requestId = randomUUID();
    res.setHeader('X-Request-ID', req.requestId);
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Cache-Control', 'no-store');
    const started = process.hrtime.bigint();
    res.on('finish', () => {
      logger.info('request_completed', {
        requestId: req.requestId,
        method: req.method,
        status: res.statusCode,
        durationMs: Number(process.hrtime.bigint() - started) / 1e6,
      });
    });
    next();
  });

  app.use(cors({
    origin(requestOrigin, callback) {
      // CLI checks and same-origin Vite proxy requests need no Origin header.
      if (!requestOrigin || config.corsOrigins.includes(requestOrigin)) {
        return callback(null, true);
      }
      return callback(new HttpError(403, 'ORIGIN_NOT_ALLOWED', 'This request origin is not allowed.'));
    },
    methods: ['GET', 'HEAD', 'OPTIONS'],
    credentials: false,
  }));
  app.use(express.json({ limit: '100kb', strict: true }));
  app.use(healthRouter);
  app.use(notFound);
  app.use(createErrorHandler(logger));
  return app;
}

module.exports = { createApp };
