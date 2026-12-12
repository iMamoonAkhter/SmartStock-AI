export const services = [
  {
    id: 'fastapi', name: 'Python FastAPI', kind: 'Primary backend', icon: 'server',
    endpoint: '/api/health', expectedService: 'smartstock-fastapi', port: '8000',
    description: 'The foundation for inventory, sales, and demand forecasting.',
  },
  {
    id: 'database', name: 'MySQL', kind: 'Business database', icon: 'database',
    endpoint: '/api/health/database', expectedService: 'smartstock-mysql', port: '23306',
    description: 'Persistent business data, managed by the primary backend.',
  },
  {
    id: 'redis', name: 'Redis', kind: 'Cache & task broker', icon: 'layers',
    endpoint: '/api/health/redis', expectedService: 'smartstock-redis', port: '6379',
    description: 'Ready to support caching and future background processing.',
  },
  {
    id: 'nodejs', name: 'Node.js', kind: 'Integration service', icon: 'plug',
    endpoint: '/integrations/health', expectedService: 'smartstock-nodejs', port: '3001',
    description: 'A dedicated connection point for future external systems.',
  },
]
