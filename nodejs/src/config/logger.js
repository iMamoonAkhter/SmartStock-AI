const allowedFields = new Set([
  'requestId', 'method', 'status', 'durationMs', 'host', 'port', 'signal', 'code',
]);

function log(level, event, fields = {}) {
  const safeFields = Object.fromEntries(
    Object.entries(fields).filter(([key]) => allowedFields.has(key)),
  );
  const entry = JSON.stringify({
    timestamp: new Date().toISOString(),
    level,
    service: 'smartstock-nodejs',
    event,
    ...safeFields,
  });
  const stream = level === 'error' ? process.stderr : process.stdout;
  stream.write(`${entry}\n`);
}

module.exports = {
  info: (event, fields) => log('info', event, fields),
  error: (event, fields) => log('error', event, fields),
};
