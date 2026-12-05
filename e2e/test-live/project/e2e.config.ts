// e2e running here, leasing Chromium from Quiet Robot Sandboxes (test-live/live.mjs runs it).
import type { E2EConfig } from 'e2e';
import { web } from '@e2e-dev/web';
import { quietrobot } from '@quietrobot/e2e';

export default {
  targets: [
    {
      name: 'quietrobot',
      engine: web({ browser: quietrobot({ egress: { mode: 'allowlist', allow: ['example.com'] }, metadata: { purpose: 'e2e-live-check' } }) }),
      app: { url: 'https://example.com' },
    },
  ],
  workers: 2,
} satisfies E2EConfig;
