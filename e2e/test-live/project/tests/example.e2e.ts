import { test } from '@e2e-dev/web';
import { expect } from 'e2e';

test('the page opens', async ({ app, screen }) => {
  await app.open('/');
  await expect(screen.getByRole('heading')).toContainText('Example Domain');
});

test('a link is there', async ({ app, screen }) => {
  await app.open('/');
  await expect(screen.getByRole('link')).toBeVisible();
});
