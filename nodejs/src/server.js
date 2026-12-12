const { createApp } = require('./app');
const { config: defaultConfig } = require('./config/env');
const defaultLogger = require('./config/logger');

function startServer(config = defaultConfig, logger = defaultLogger) {
  const app = createApp(config, logger);
  const server = app.listen(config.port, config.host);
  server.requestTimeout = 30_000;
  server.headersTimeout = 35_000;
  server.keepAliveTimeout = 5_000;
  let shuttingDown = false;

  function removeSignalHandlers() {
    process.off('SIGINT', shutdown);
    process.off('SIGTERM', shutdown);
  }

  function shutdown(signal) {
    if (shuttingDown) return;
    shuttingDown = true;
    logger.info('shutdown_started', { signal });
    const deadline = setTimeout(() => {
      logger.error('shutdown_timeout');
      server.closeAllConnections();
      process.exitCode = 1;
    }, 5_000);
    deadline.unref();
    server.close((error) => {
      clearTimeout(deadline);
      removeSignalHandlers();
      if (error) {
        logger.error('shutdown_failed');
        process.exitCode = 1;
      } else {
        logger.info('shutdown_completed');
      }
    });
  }

  process.once('SIGINT', shutdown);
  process.once('SIGTERM', shutdown);

  server.once('listening', () => {
    logger.info('server_started', { host: config.host, port: config.port });
  });
  server.once('error', (error) => {
    removeSignalHandlers();
    logger.error('server_start_failed', {
      code: error.code === 'EADDRINUSE' ? 'PORT_IN_USE' : 'LISTEN_FAILED',
      host: config.host,
      port: config.port,
    });
    process.exitCode = 1;
  });
  server.once('close', removeSignalHandlers);
  return server;
}

if (require.main === module) startServer();

module.exports = { startServer };
