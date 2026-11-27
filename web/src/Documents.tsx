import { useState } from 'react';
import CollectionGallery from './CollectionGallery';
import type { CollectionPreview } from './CollectionGallery';
import useCollection from './useCollection';
import { type Picture, type SearchStatus } from './types';

export default function Documents({ search, revision, onOpen, onSetUp, preview }: {
  search: SearchStatus; revision: number; onOpen?: (picture: Picture) => void; preview?: CollectionPreview; onSetUp: () => Promise<void>;
}) {
  const collection = useCollection({ category: 'documents' }, `${search.indexed}:${revision}`, 0, search.indexed > 0);
  const { data: result, loading, loadingMore: moreBusy, error: loadError } = collection;
  const [error, setError] = useState('');
  const [starting, setStarting] = useState(false);
  const start = async () => {
    setStarting(true); setError('');
    try { await onSetUp(); } catch (e) { setError((e as Error).message); }
    finally { setStarting(false); }
  };
  const preparing = ['downloading', 'loading', 'indexing'].includes(search.state);
  return <section className="people-page" aria-label="Documents">
    <header className="people-heading"><div><h1>Documents</h1><p className="muted">Photos of receipts, certificates, IDs, letters and other paperwork, identified on this Mac.</p></div></header>
    {!search.indexed ? <div className="empty"><h2>{preparing ? 'Preparing Documents…' : 'Find paperwork in your photos'}</h2><p>Documents uses the same local index as visual search.</p>{(search.error || error) && <p role="alert">{error || search.error}</p>}{search.state === 'paused' && <p>Resume indexing from Background activity to continue.</p>}{!preparing && search.state !== 'paused' && <button className="text-button secondary" disabled={starting} onClick={() => void start()}>{starting ? 'Starting…' : 'Set up Documents'}</button>}</div> : <>
      <p role="status">{loading ? 'Finding documents…' : result ? `${result.total.toLocaleString()} ${result.total === 1 ? 'document' : 'documents'}` : ''}{search.indexed < search.total ? ` · ${search.indexed.toLocaleString()} of ${search.total.toLocaleString()} photos indexed` : ''}</p>
      {search.state === 'paused' && <p className="muted" role="status">Indexing is paused. These are the documents found so far. Resume indexing from Background activity to check the remaining photos.</p>}
      {search.error && <p role="alert">{search.error} Existing documents are still available. Retry indexing from Background activity.</p>}
      {loadError && <p role="alert">{loadError} <button className="text-button" onClick={collection.refresh}>Retry</button></p>}
      {result && !result.total && !loading && !loadError && <p>No paperwork identified in these photos.</p>}
      {collection.pending && <p className="collection-update" role="status">New or updated photos are available. <button className="text-button secondary" onClick={collection.refresh}>Refresh documents</button></p>}
      {!!result?.total && <><p className="muted">Automatically identified photos. Some documents may be missed.</p><CollectionGallery collection={collection} preview={preview} onOpen={onOpen} /></>}
      {result?.hasMore && <button className="text-button secondary" disabled={moreBusy} onClick={() => void collection.loadMore()}>{moreBusy ? 'Loading…' : 'Load more documents'}</button>}
    </>}
  </section>;
}
