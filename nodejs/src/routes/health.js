const { Router } = require('express');

const router = Router();

router.get('/health', (req, res) => {
  res.json({ service: 'smartstock-nodejs', status: 'ok' });
});

module.exports = router;
