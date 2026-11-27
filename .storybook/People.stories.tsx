import type { Meta, StoryObj } from '@storybook/react-vite';
import { http, HttpResponse } from 'msw';
import People from '../web/src/People';
import { artwork, pictures, portrait } from './fixtures';

const initial = [
  { id: 'amy', name: 'Amy', photos: 1, cover: 'face-1' },
  { id: 'unnamed', name: '', photos: 1, cover: 'face-2' },
];
let people = structuredClone(initial);
let rejected = false;
const state = () => ({ enabled: true, paused: false, state: 'ready', error: '', processed: 4, total: 4, people });
const handlers = [artwork, portrait,
  http.get('/api/people', () => HttpResponse.json(state())),
  http.get('/api/people/members', ({ request }) => {
    const person = new URL(request.url).searchParams.get('person');
    const group = people.find(item => item.id === person);
    return HttpResponse.json(pictures.slice(0, group?.photos ?? 0).map((photo, index) => ({ id: `face-${index + 1}`, image_id: photo.id, box: '[0,0,1,1]', person, name: group?.name })));
  }),
  http.get('/api/images', ({ request }) => {
    const person = new URL(request.url).searchParams.get('person');
    const items = pictures.slice(0, people.find(item => item.id === person)?.photos ?? 0);
    return HttpResponse.json({ items, total: items.length, offset: 0, hasMore: false });
  }),
  http.get('/api/people/suggestions', () => {
    const available = !rejected && people.some(item => item.id === 'unnamed');
    return HttpResponse.json({ items: available ? [{ id: 'unnamed', photos: 1, cover: 'face-2', faces: ['face-2'], score: .8 }] : [], total: available ? 1 : 0 });
  }),
  http.post('/api/people', async ({ request }) => {
    const action = await request.json() as { action: string };
    if (action.action === 'match') people = [{ ...initial[0], photos: 2 }];
    if (action.action === 'reject') rejected = true;
    if (!['match', 'reject'].includes(action.action)) return HttpResponse.json({ error: 'This generated scenario supports Add selected and Different person. Use the real-backend workflows for other actions.' }, { status: 400 });
    return HttpResponse.json({ ...state(), selectedPerson: 'amy' });
  }),
];
const meta = {
  title: 'Orchard/People', component: People, args: { onOpen: () => {} },
  beforeEach() { people = structuredClone(initial); rejected = false; },
  parameters: { msw: { handlers } },
} satisfies Meta<typeof People>;
export default meta;
type Story = StoryObj<typeof meta>;
export const NamedAndUnnamed: Story = {};
export const NoFaces: Story = { beforeEach() { people = []; } };

let stateAttempts = 0;
export const RecoverLoading: Story = {
  beforeEach() { stateAttempts = 0; },
  parameters: { msw: { handlers: [http.get('/api/people', () => ++stateAttempts === 1
    ? HttpResponse.json({ error: 'People could not be loaded.' }, { status: 503 })
    : HttpResponse.json(state())), ...handlers.filter(handler => handler.info.path !== '/api/people')] } },
};
let matchAttempts = 0;
export const RecoverMatches: Story = {
  beforeEach() { matchAttempts = 0; },
  parameters: { msw: { handlers: [http.get('/api/people/suggestions', () => ++matchAttempts === 1
    ? HttpResponse.json({ error: 'Matches could not be loaded.' }, { status: 503 })
    : HttpResponse.json({ items: [{ id: 'unnamed', photos: 1, cover: 'face-2', faces: ['face-2'], score: .8 }], total: 1 })), ...handlers.filter(handler => !handler.info.path.toString().includes('suggestions'))] } },
};
