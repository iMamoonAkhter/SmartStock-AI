const assert = require('node:assert/strict');
const { once } = require('node:events');
const { test, before, after } = require('node:test');
const { createApp } = require('../src/app');
const { loadConfig } = require('../src/config/env');

let server;
let baseUrl;
const logger = { info() {}, error() {} };

before(async () => {
  server = createApp(loadConfig({ NODE_ENV: 'test' }), logger).listen(0, '127.0.0.1');
  await once(server, 'listening');
  baseUrl = `http://127.0.0.1:${server.address().port}`;
});

after(async () => {
  await new Promise((resolve, reject) => server.close((error) => (error ? reject(error) : resolve())));
});

test('health returns the real integration service response', async () => {
  const response = await fetch(`${baseUrl}/health`);
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), { service: 'smartstock-nodejs', status: 'ok' });
  assert.ok(response.headers.get('x-request-id'));
  assert.equal(response.headers.get('x-powered-by'), null);
});

test('allowed development origin receives exact CORS headers', async () => {
  const response = await fetch(`${baseUrl}/health`, { headers: { Origin: 'http://localhost:5173' } });
  assert.equal(response.status, 200);
  assert.equal(response.headers.get('access-control-allow-origin'), 'http://localhost:5173');
});

test('untrusted origins are rejected without permissive CORS headers', async () => {
  const response = await fetch(`${baseUrl}/health`, { headers: { Origin: 'https://untrusted.example' } });
  assert.equal(response.status, 403);
  assert.equal(response.headers.get('access-control-allow-origin'), null);
  assert.equal((await response.json()).error.code, 'ORIGIN_NOT_ALLOWED');
});

test('CORS preflight succeeds for the frontend health request', async () => {
  const response = await fetch(`${baseUrl}/health`, {
    method: 'OPTIONS',
    headers: { Origin: 'http://127.0.0.1:5173', 'Access-Control-Request-Method': 'GET' },
  });
  assert.equal(response.status, 204);
  assert.equal(response.headers.get('access-control-allow-origin'), 'http://127.0.0.1:5173');
});

test('unknown endpoints return a safe JSON error', async () => {
  const response = await fetch(`${baseUrl}/missing?token=do-not-reflect`);
  assert.equal(response.status, 404);
  const body = await response.json();
  assert.equal(body.error.code, 'NOT_FOUND');
  assert.equal(body.error.requestId, response.headers.get('x-request-id'));
  assert.equal(JSON.stringify(body).includes('do-not-reflect'), false);
  assert.equal(body.error.stack, undefined);
});

test('malformed JSON returns 400 without echoing the body', async () => {
  const response = await fetch(`${baseUrl}/health`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{"secret":"do-not-reflect"',
  });
  assert.equal(response.status, 400);
  const body = await response.json();
  assert.equal(body.error.code, 'INVALID_JSON');
  assert.equal(JSON.stringify(body).includes('do-not-reflect'), false);
});

test('oversized JSON is rejected at the request body limit', async () => {
  const response = await fetch(`${baseUrl}/health`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ payload: 'a'.repeat(101 * 1024) }),
  });
  assert.equal(response.status, 413);
  assert.equal((await response.json()).error.code, 'PAYLOAD_TOO_LARGE');
});

test('configuration validates ports and rejects wildcard CORS without leaking values', () => {
  const config = loadConfig({ NODE_PORT: '4001', CORS_ORIGINS: 'http://localhost:5173' });
  assert.equal(config.port, 4001);
  assert.equal(config.host, '127.0.0.1');
  assert.throws(() => loadConfig({ NODE_PORT: 'invalid-sensitive-value' }), {
    message: 'Invalid integration-service configuration: NODE_PORT',
  });
  assert.throws(() => loadConfig({ CORS_ORIGINS: '*' }), /CORS_ORIGINS/);
});
