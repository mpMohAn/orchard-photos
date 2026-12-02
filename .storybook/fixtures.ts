import { http, HttpResponse } from 'msw';
import type { Picture } from '../web/src/types';

export const pictures: Picture[] = Array.from({ length: 4 }, (_, index) => ({
  id: String(index + 1).padStart(64, '0'), width: 640, height: 420, mime: 'image/png', size: 12000,
  date: '2026-11-26T12:00:00Z', dated: 'taken', path: `sample-${index + 1}.png`, copies: 1,
  group: String(index + 1).padStart(64, '0'), members: 1,
}));

export const artwork = http.get('/api/images/:id/:size', ({ params }) => new HttpResponse(
  `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="420"><rect width="640" height="420" fill="#627e95"/><text x="40" y="70" fill="white" font-size="30">Generated test photo ${String(params.id).slice(-2)}</text></svg>`,
  { headers: { 'Content-Type': 'image/svg+xml' } },
));
export const portrait = http.get('/api/people/face/:id', () => new HttpResponse(
  '<svg xmlns="http://www.w3.org/2000/svg" width="112" height="112"><rect width="112" height="112" fill="#dce8fb"/><circle cx="56" cy="40" r="20" fill="#8094b3"/><ellipse cx="56" cy="99" rx="38" ry="30" fill="#8094b3"/></svg>',
  { headers: { 'Content-Type': 'image/svg+xml' } },
));
