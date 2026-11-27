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
