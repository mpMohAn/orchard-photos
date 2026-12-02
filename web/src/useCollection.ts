import { useEffect, useRef, useState } from 'react';
import { request, type Results } from './types';

/** Keep a browsing snapshot until an explicit refresh; page after an image, not a shifting offset. */
export default function useCollection(params: Record<string, string>, revision: string, refreshKey = 0, enabled = true) {
  const query = new URLSearchParams(params).toString();
  const [data, setData] = useState<Results | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [refreshToken, setRefreshToken] = useState(0);
  const [loadedRevision, setLoadedRevision] = useState(revision);
  const current = useRef(data); current.current = data;
  const revisionRef = useRef(revision); revisionRef.current = revision;
  const scope = useRef('');
  const generation = useRef(0);
  const pageRequest = useRef<Promise<Results | null> | null>(null);
  const pageAbort = useRef<AbortController | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    const changed = scope.current !== query;
    scope.current = query;
    generation.current += 1;
    pageAbort.current?.abort(); pageRequest.current = null;
    setLoadingMore(false); setError('');
    if (changed || !enabled) { current.current = null; setData(null); setSelectedId(null); }
    if (!enabled) { setLoading(false); return () => controller.abort(); }
    const atRevision = revisionRef.current;
    const limit = Math.max(80, current.current?.items.length ?? 0);
    setLoading(true);
    const load = async () => {
      let result = await request<Results>(`/api/images?${query}&limit=${limit}`, { signal: controller.signal });
      // The backend caps each response; retain every previously loaded page even above that cap.
      while (limit > 2500 && result.hasMore && result.items.length && result.items.length < limit) {
        const next = await request<Results>(`/api/images?${query}&limit=${limit - result.items.length}&after=${result.items.at(-1)!.id}`, { signal: controller.signal });
        const seen = new Set(result.items.map(item => item.id));
        const added = next.items.filter(item => !seen.has(item.id));
        if (!added.length) break;
        result = { ...next, items: [...result.items, ...added], offset: 0 };
      }
      if (controller.signal.aborted) return;
      current.current = result; setData(result); setLoadedRevision(atRevision);
      setSelectedId(previous => result.items.some(item => item.id === previous) ? previous : null);
    };
    void load().catch(e => { if (!controller.signal.aborted) setError((e as Error).message); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => { controller.abort(); pageAbort.current?.abort(); generation.current += 1; };
  }, [query, enabled, refreshKey, refreshToken]);
  const loadMore = (): Promise<Results | null> => {
    if (pageRequest.current) return pageRequest.current;
    const previous = current.current;
    if (!previous?.hasMore || !previous.items.length) return Promise.resolve(previous);
    const version = generation.current;
    const controller = new AbortController(); pageAbort.current = controller;
    setLoadingMore(true); setError('');
    const pending = request<Results>(`/api/images?${query}&limit=80&after=${previous.items.at(-1)!.id}`, { signal: controller.signal })
      .then(next => {
        if (version !== generation.current) return null;
        const seen = new Set(previous.items.map(item => item.id));
        const items = [...previous.items, ...next.items.filter(item => !seen.has(item.id))];
        const merged = { ...next, items, offset: 0, total: items.length + Math.max(0, next.total - next.offset - next.items.length) };
        current.current = merged; setData(merged); return merged;
      }).catch(e => { if (version === generation.current && !controller.signal.aborted) setError((e as Error).message); return null; })
      .finally(() => { if (version === generation.current) { pageRequest.current = null; setLoadingMore(false); } });
    pageRequest.current = pending;
    return pending;
  };
  const change = async (index: number) => {
    const version = generation.current;
    let result = current.current;
    if (index >= (result?.items.length ?? 0)) result = await loadMore();
    if (version === generation.current && result?.items[index]) setSelectedId(result.items[index].id);
  };
  return {
    data, error, loading, loadingMore, loadMore, change, selectedId, setSelectedId,
    index: data?.items.findIndex(item => item.id === selectedId) ?? -1,
    pending: data !== null && loadedRevision !== revision,
    refresh: () => setRefreshToken(value => value + 1),
    scope: params,
  };
}
export type Collection = ReturnType<typeof useCollection>;
