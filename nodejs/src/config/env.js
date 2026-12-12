const path = require('node:path');
const dotenv = require('dotenv');
const { z } = require('zod');

// Resolve against this file so launching from the project root also works.
dotenv.config({ path: path.resolve(__dirname, '../../.env'), quiet: true });

const origin = z.string().refine((value) => {
  try {
    const url = new URL(value);
    return ['http:', 'https:'].includes(url.protocol)
      && url.origin === value
      && !url.username
      && !url.password;
  } catch {
    return false;
  }
}, 'Must be an exact HTTP(S) origin without a trailing slash');

const schema = z.object({
  NODE_ENV: z.enum(['development', 'test', 'production']).default('development'),
  DEPLOYMENT_MODE: z.enum(['local', 'production']).default('local'),
  NODE_HOST: z.string().trim().min(1).default('127.0.0.1'),
  NODE_PORT: z.coerce.number().int().min(1).max(65535).default(3001),
  CORS_ORIGINS: z.string()
    .default('http://localhost:5173,http://127.0.0.1:5173')
    .transform((value) => value.split(',').map((item) => item.trim()).filter(Boolean))
    .pipe(z.array(origin).min(1)),
});

function loadConfig(environment = process.env) {
  const result = schema.safeParse(environment);
  if (!result.success) {
    const fields = [...new Set(result.error.issues.map((issue) => issue.path[0]))];
    // Never include environment values in startup errors.
    throw new Error(`Invalid integration-service configuration: ${fields.join(', ')}`);
  }
  return Object.freeze({
    nodeEnv: result.data.NODE_ENV,
    deploymentMode: result.data.DEPLOYMENT_MODE,
    host: result.data.NODE_HOST,
    port: result.data.NODE_PORT,
    corsOrigins: Object.freeze(result.data.CORS_ORIGINS),
  });
}

module.exports = { config: loadConfig(), loadConfig };
