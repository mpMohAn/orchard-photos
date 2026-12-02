import { useState } from 'react';
import type { Meta, StoryObj } from '@storybook/react-vite';
import { delay, http, HttpResponse } from 'msw';
import Documents from '../web/src/Documents';
import { artwork, pictures } from './fixtures';

const meta = {
  title: 'Orchard/Documents', component: Documents,
  args: { search: { state: 'ready', indexed: 4, total: 4, downloaded: true }, revision: 0, onOpen: () => {}, onSetUp: async () => {} },
} satisfies Meta<typeof Documents>;
export default meta;
type Story = StoryObj<typeof meta>;
export const Results: Story = { parameters: { msw: { handlers: [artwork,
  http.get('/api/images', () => HttpResponse.json({ items: pictures, total: 4, offset: 0, hasMore: false })),
] } } };
export const Empty: Story = { parameters: { msw: { handlers: [
  http.get('/api/images', () => HttpResponse.json({ items: [], total: 0, offset: 0, hasMore: false })),
] } } };
export const Loading: Story = { parameters: { msw: { handlers: [
  http.get('/api/images', async () => { await delay('infinite'); return new HttpResponse(); }),
] } } };
export const Error: Story = { parameters: { msw: { handlers: [
  http.get('/api/images', () => HttpResponse.json({ error: 'Generated server failure. Retry to test recovery.' }, { status: 503 })),
] } } };
export const Setup: Story = { args: { search: { state: 'idle', indexed: 0, total: 4, downloaded: false } } };
export const Paused: Story = { args: { search: { state: 'paused', indexed: 0, total: 4, downloaded: false } } };
export const PartiallyPaused: Story = { ...Results, args: { search: { state: 'paused', indexed: 4, total: 12, downloaded: true } } };
export const PartiallyFailed: Story = { ...Results, args: { search: { state: 'error', indexed: 4, total: 12, downloaded: true, error: 'Indexing could not continue.' } } };
export const Preparing: Story = { args: { search: { state: 'indexing', indexed: 0, total: 12, downloaded: true } } };
export const SetupFailure: Story = { ...Setup, args: { ...Setup.args, onSetUp: async () => { throw new globalThis.Error('Setup could not start. Please try again.'); } } };
let attempts = 0;
export const Recover: Story = {
  beforeEach() { attempts = 0; },
  parameters: { msw: { handlers: [artwork, http.get('/api/images', async () => {
    attempts += 1;
    if (attempts === 1) return HttpResponse.json({ error: 'Documents could not be loaded.' }, { status: 503 });
    await delay(300);
    return HttpResponse.json({ items: pictures, total: 4, offset: 0, hasMore: false });
  })] } },
};

let emptyLoads = 0;
export const RefreshEmpty: Story = {
  beforeEach() { emptyLoads = 0; },
  render: function Render(args) {
    const [revision, setRevision] = useState(0);
    return <><button className="text-button" onClick={() => setRevision(value => value + 1)}>Simulate index update</button><Documents {...args} revision={revision} /></>;
  },
  parameters: { msw: { handlers: [http.get('/api/images', async () => {
    if (++emptyLoads > 1) await delay(1500);
    return HttpResponse.json({ items: [], total: 0, offset: 0, hasMore: false });
  })] } },
};
