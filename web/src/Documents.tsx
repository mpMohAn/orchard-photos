import { useEffect, useRef, useState } from 'react';
import Gallery from './Gallery';
import { request, type Picture, type Results, type SearchStatus } from './types';

export default function Documents({ search, revision, onOpen, onSetUp }: {
  search: SearchStatus; revision: number; onOpen: (picture: Picture) => void; onSetUp: () => Promise<void>;
}) {
  const [result, setResult] = useState<Results | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [retry, setRetry] = useState(0);
  const generation = useRef(0);
  const [moreBusy, setMoreBusy] = useState(false);
  const [starting, setStarting] = useState(false);
  const start = async () => {
    setStarting(true); setError('');
    try { await onSetUp(); } catch (e) { setError((e as Error).message); }
    finally { setStarting(false); }
  };
  useEffect(() => {
    const controller = new AbortController();
    generation.current += 1;
    setResult(null); setError(''); setMoreBusy(false);
    if (!search.indexed) return () => controller.abort();
    setLoading(true);
    request<Results>('/api/images?category=documents&limit=80', { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setResult(data); })
      .catch(e => { if (!controller.signal.aborted) setError((e as Error).message); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [search.indexed, revision, retry]);
  const loadMore = async () => {
    const version = generation.current;
    setMoreBusy(true); setError('');
    try {
      const next = await request<Results>(`/api/images?category=documents&limit=80&offset=${result?.items.length ?? 0}`);
      if (version === generation.current) setResult(previous => previous && ({ ...next, items: [...previous.items, ...next.items] }));
    } catch (e) { if (version === generation.current) setError((e as Error).message); }
    finally { if (version === generation.current) setMoreBusy(false); }
  };
  const preparing = ['downloading', 'loading', 'indexing'].includes(search.state);
  return <section className="people-page" aria-label="Documents">
    <header className="people-heading"><div><h1>Documents</h1><p className="muted">Photos of receipts, certificates, IDs, letters and other paperwork, identified on this Mac.</p></div></header>
    {!search.indexed ? <div className="empty"><h2>{preparing ? 'Preparing Documents…' : 'Find paperwork in your photos'}</h2><p>Documents uses the same local index as visual search.</p>{(search.error || error) && <p role="alert">{error || search.error}</p>}{search.state === 'paused' && <p>Resume indexing from Background activity to continue.</p>}{!preparing && search.state !== 'paused' && <button className="text-button secondary" disabled={starting} onClick={() => void start()}>{starting ? 'Starting…' : 'Set up Documents'}</button>}</div> : <>
      <p role="status">{loading ? 'Finding documents…' : result ? `${result.total.toLocaleString()} ${result.total === 1 ? 'document' : 'documents'}` : ''}{search.indexed < search.total ? ` · ${search.indexed.toLocaleString()} of ${search.total.toLocaleString()} photos indexed` : ''}</p>
      {error && <p role="alert">{error} <button className="text-button" onClick={() => setRetry(value => value + 1)}>Retry</button></p>}
      {result && !result.total && <p>No paperwork identified yet. Results update as photos are indexed.</p>}
      {!!result?.total && <><p className="muted">Automatically identified photos. Some documents may be missed.</p><Gallery items={result.items} sections onOpen={index => onOpen(result.items[index])} /></>}
      {result?.hasMore && <button className="text-button secondary" disabled={moreBusy} onClick={() => void loadMore()}>{moreBusy ? 'Loading…' : 'Load more documents'}</button>}
    </>}
  </section>;
}
