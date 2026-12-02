import type { Preview } from '@storybook/react-vite';
import { mswLoader } from 'msw-storybook-addon/csf3';
import { setupWorker } from 'msw/browser';
import '../web/src/styles.css';

const preview: Preview = {
  loaders: [mswLoader(async () => {
    const worker = setupWorker();
    await worker.start({ onUnhandledRequest(request, print) {
      if (new URL(request.url).pathname.startsWith('/api/')) print.error();
    } });
    return worker;
  })],
  parameters: { layout: 'fullscreen', a11y: { test: 'error' } },
  decorators: [Story => <main style={{ padding: 24 }}><Story /></main>],
};
export default preview;
