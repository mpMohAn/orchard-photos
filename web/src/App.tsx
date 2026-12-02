import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { Search, SlidersHorizontal, Moon, Sun, Info, ChevronDown, X, FolderOpen, Image as ImageIcon } from 'lucide-react';
import Gallery from './Gallery';
import LibrarySidebar from './LibrarySidebar';
import DuplicateReview from './DuplicateReview';
import SearchTools from './SearchTools';
import PhotoActions from './PhotoActions';
import People from './People';
import Documents from './Documents';
import { SORTS, type Sort } from './types';
import type { GalleryHandle } from './Gallery';
import Timeline from './Timeline';
import Embedding from './Embedding';
import Viewer from './Viewer';
import { Progress, useRemaining } from './Progress';
import { Activity } from './Activity';
import { Lockup, Mark } from './Logo';
import { FilterPanel, FolderChooser, FolderPanel, LibraryPanel, SearchMenu } from './Panels';
import { APP_NAME, IMAGE_DRAG, defaults, filterParams, imageUrl, isFiltered, plural, post, rangeLabel, readPreferences, request, savePreferences, searchable, SET_UP, settingUp, typeLabel } from './types';
import type { Picture, Results, SearchMode, Status, Timeline as TimelineData, View } from './types';
const initial = readPreferences();
const IMAGE_ID = /^[a-f0-9]{64}$/;
const droppable = (e: React.DragEvent) => e.dataTransfer.types.includes('Files') || e.dataTransfer.types.includes(IMAGE_DRAG);
const typing = (target: EventTarget | null) => target instanceof HTMLElement && (target.isContentEditable || target.matches('input, textarea, select'));
// An image dropped anywhere across the top of the window, down to this far below the search bar, counts as
// dropped on it.
const DROP_REACH = 96;
// A grid this short fits in a few screens and needs no timeline.
const TIMELINE_MIN = 100;
// PAGE_SIZE and MAX_PAGE on the server.
const PAGE_SIZE = 80;
const MAX_PAGE = 2500;
// UPLOAD_LIMIT on the server.
const UPLOAD_LIMIT = 20 * 1024 * 1024;
type PanelName = 'filters' | 'library' | 'folder' | 'search';
type Asked = 'nothing' | 'name' | 'words' | 'image';
// A search as it was asked: the words and the mode they were asked in, or the image to match.
interface Asking { text: string; mode: SearchMode | null; similar: string; upload: File | null }
const NO_SEARCH: Asking = { text: '', mode: null, similar: '', upload: null };
const sameSearch = (a: Asking, b: Asking) => a.text === b.text && a.mode === b.mode && a.similar === b.similar && a.upload === b.upload;
// The count under the search bar. The map counts the matches it lights.
function countLabel(asked: Asked, mapped: boolean, total: number, lit: number) {
  const count = mapped ? lit : total;
  if (asked === 'nothing') return plural(total, 'image');
  if (!count) return 'No matches';
  if (asked === 'name') return plural(count, 'match', 'matches');
  return plural(count, 'most similar image', 'most similar images');
}
export default function App() {
  const [filters, setFilters] = useState(initial.filters);
  const [theme, setTheme] = useState(initial.theme);
  const [view, setView] = useState<View>(initial.view);
  const [sort, setSort] = useState<Sort>(initial.sort);
  // The folder the filters and grid belong to; a different folder resets what only made sense in the old one.
  const [root, setRoot] = useState(initial.root);
  const [picked, setPicked] = useState<Picture | null>(null);
  const [query, setQuery] = useState(new URLSearchParams(location.search).get('q') || '');
  const [submitted, setSubmitted] = useState(query);
  const [mode, setMode] = useState<SearchMode>('hybrid');
  const [status, setStatus] = useState<Status | null>(null);
  const statusRequest = useRef(0);
  const search = status?.library?.search ?? null;
  const visualReady = !!search && searchable(search);
  // Until visual search can answer, typed queries search file names.
  const effectiveMode: SearchMode = mode === 'hybrid' ? mode : visualReady ? mode : 'name';
  // A query keeps the mode it was asked in, so images being prepared never change its results underneath it.
  const [askedMode, setAskedMode] = useState<SearchMode | null>(null);
  // A failure stays in the status line until Library, which explains it, has been opened, or setup is tried again.
  const [seenError, setSeenError] = useState('');
  const queryMode = submitted ? askedMode ?? effectiveMode : '';
  const [similar, setSimilar] = useState('');
  const [upload, setUpload] = useState<File | null>(null);
  const [items, setItems] = useState<Picture[]>([]);
  const [total, setTotal] = useState(0);
  const [more, setMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState('');
  const [offline, setOffline] = useState(false);
  const [panel, setPanel] = useState<PanelName | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [collectionViewerOpen, setCollectionViewerOpen] = useState(false);
  const [peopleOpen, setPeopleOpen] = useState(false);
  const [documentsOpen, setDocumentsOpen] = useState(false);
  useEffect(() => { setPeopleOpen(false); setDocumentsOpen(false); }, [root]);
  const [duplicatesOpen, setDuplicatesOpen] = useState(false);
  const [selecting, setSelecting] = useState(false);
  const [marked, setMarked] = useState<Set<string>>(new Set());
  const [navigationOpen, setNavigationOpen] = useState(false);
  useEffect(() => { setSelecting(false); setMarked(new Set()); }, [root, filters, submitted, similar, upload, view, sort]);
  const selectionAnchor = useRef<number | null>(null);
  const toggleMarked = useCallback((id: string, range = false) => {
    setSelecting(true);
    const index = items.findIndex(item => item.id === id);
    setMarked(previous => {
      const next = new Set(previous);
      if (range && selectionAnchor.current !== null) {
        const start = Math.min(selectionAnchor.current, index), end = Math.max(selectionAnchor.current, index);
        for (const item of items.slice(start, end + 1)) next.add(item.id);
      } else if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
    if (!range) selectionAnchor.current = index;
  }, [items]);
  useEffect(() => {
    if (!selecting) return;
    const keyboard = (event: KeyboardEvent) => {
      if (typing(event.target) || panel || selected !== null || picked) return;
      if (event.key === 'Escape') { setSelecting(false); setMarked(new Set()); }
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'a') {
        event.preventDefault(); setMarked(new Set(items.map(item => item.id)));
      }
    };
    window.addEventListener('keydown', keyboard);
    return () => window.removeEventListener('keydown', keyboard);
  }, [selecting, items, panel, selected, picked]);
  const [revision, setRevision] = useState(0);
  const [live, setLive] = useState(0);
  const [dragging, setDragging] = useState(false);
  const [overSearch, setOverSearch] = useState(false);
  // An image lifted from the map, drawn under the pointer while it is carried.
  const [carried, setCarried] = useState<{ id: string; x: number; y: number } | null>(null);
  const mapped = view === 'map';
  const folder = status?.folder ?? null;
  const library = status?.library ?? null;
  const ready = !!folder && folder.id === root;
  const searchRef = useRef<HTMLInputElement>(null);
  const headerRef = useRef<HTMLElement>(null);
  const galleryRef = useRef<GalleryHandle>(null);
  // Each panel opens under its own control, whatever opened it.
  const anchors = { search: useRef<HTMLFormElement>(null), filters: useRef<HTMLButtonElement>(null), library: useRef<HTMLButtonElement>(null), folder: useRef<HTMLButtonElement>(null) };
  const anchor = (name: PanelName) => anchors[name].current;
  const nearSearch = (y: number) => {
    const bar = anchors.search.current?.getBoundingClientRect();
    return !!bar && y < bar.bottom + DROP_REACH;
  };
  const uploadRef = useRef<HTMLInputElement>(null);
  const requestId = useRef(0);
  // The request whose first page the list holds. Until the current one's arrives, the list is the last request's,
  // and a page appended to it would mix the two.
  const listed = useRef(0);
  const sentinel = useRef<HTMLDivElement>(null);
  const paging = useRef(false);
  const dragDepth = useRef(0);
  const previousRevision = useRef<string>('');
  const viewerOpen = useRef(false);
  const refreshPending = useRef(false);
  viewerOpen.current = selected !== null || picked !== null || duplicatesOpen || collectionViewerOpen;
  useEffect(() => { if (selected === null && picked === null && !duplicatesOpen && !collectionViewerOpen && refreshPending.current) { refreshPending.current = false; setLive(n => n + 1); } }, [selected, picked, duplicatesOpen, collectionViewerOpen]);
  useEffect(() => { document.documentElement.dataset.theme = theme; savePreferences({ theme, filters, sort, view, root }); }, [theme, filters, sort, view, root]);

  const clearSearch = useCallback(() => { setQuery(''); setSubmitted(''); setAskedMode(null); setSimilar(''); setUpload(null); }, []);
  useEffect(() => { history.replaceState(null, '', submitted ? `?q=${encodeURIComponent(submitted)}` : location.pathname); }, [submitted]);
  // Every change to the search, clearing it included, is a step that Cmd or Ctrl and Z undoes, and with Shift redoes.
  const asking = useMemo<Asking>(() => ({ text: submitted, mode: askedMode, similar, upload }), [submitted, askedMode, similar, upload]);
  const searches = useRef({ past: [] as Asking[], shown: asking, future: [] as Asking[] });
  useEffect(() => {
    const steps = searches.current;
    if (sameSearch(asking, steps.shown)) return;
    steps.past.push(steps.shown); steps.future = []; steps.shown = asking;
  }, [asking]);
  // Returns whether there was a search to go back or forward to. A viewer or panel closes, since it showed the old one.
  const stepSearch = useCallback((back: boolean) => {
    const steps = searches.current;
    const to = (back ? steps.past : steps.future).pop();
    if (!to) return false;
    (back ? steps.future : steps.past).push(steps.shown);
    steps.shown = to;
    setSelected(null); setPicked(null); setPanel(null);
    setQuery(to.text); setSubmitted(to.text); setAskedMode(to.mode); setSimilar(to.similar); setUpload(to.upload);
    return true;
  }, []);
  const applyStatus = useCallback((data: Status) => {
    statusRequest.current += 1;
    setStatus(data); setOffline(false);
    // A scan that committed changes refreshes the grid in place, or once the viewer closes.
    const mark = data.folder && data.library ? `${data.folder.id}:${data.library.revision}` : '';
    if (previousRevision.current && mark && previousRevision.current !== mark && previousRevision.current.split(':')[0] === data.folder!.id) {
      if (viewerOpen.current) refreshPending.current = true; else setLive(n => n + 1);
    }
    previousRevision.current = mark;
  }, []);
  const refreshStatus = useCallback(async () => {
    const version = statusRequest.current;
    try {
      const data = await request<Status>('/api/status');
      if (version === statusRequest.current) applyStatus(data);
    } catch { if (version === statusRequest.current) setOffline(true); }
  }, [applyStatus]);
  // Download the search model if needed and prepare the folder; the status line follows along.
  const setUpSearch = useCallback(async () => {
    setSeenError('');
    try { await post('/api/search/index'); } catch (e) { setError((e as Error).message); }
    void refreshStatus();
  }, [refreshStatus]);
  // Poll quickly while progress is moving, gently otherwise.
  const polling = status?.library?.scan.state === 'scanning' || ['downloading', 'loading', 'indexing'].includes(search?.state ?? '') ? 1000 : 4000;
  useEffect(() => { void refreshStatus(); const timer = setInterval(refreshStatus, polling); return () => clearInterval(timer); }, [refreshStatus, polling]);
  // Another folder was opened, here or from the command line: its subfolders and searches start fresh.
  useEffect(() => {
    if (!status) return;
    const id = status.folder?.id ?? '';
    if (id === root) return;
    if (root) { setFilters(f => ({ ...f, folder: '' })); clearSearch(); searches.current = { past: [], shown: NO_SEARCH, future: [] }; setSelected(null); setPicked(null); window.scrollTo({ top: 0 }); }
    setRoot(id);
  }, [status, root, clearSearch]);

  const fetchResults = useCallback(async (offset: number, signal?: AbortSignal, limit = PAGE_SIZE) => {
    const params = new URLSearchParams({ ...filterParams(filters), sort: similar || upload || (submitted && (queryMode === 'visual' || queryMode === 'hybrid')) ? 'newest' : sort, q: submitted, mode: queryMode, similar, offset: String(offset), limit: String(limit) });
    if (upload) return request<Results>(`/api/search/image?${params}`, { method: 'POST', body: upload, headers: { 'Content-Type': upload.type || 'application/octet-stream' }, signal });
    return request<Results>(`/api/images?${params}`, { signal });
  }, [filters, sort, submitted, queryMode, similar, upload]);
  useEffect(() => {
    if (!ready) return;
    const controller = new AbortController();
    const id = ++requestId.current;
    paging.current = false; setLoading(true); setLoadingMore(false); setError(''); setSelected(null);
    fetchResults(0, controller.signal).then(data => { if (id !== requestId.current) return; listed.current = id; setItems(data.items); setTotal(data.total); setMore(data.hasMore); }).catch(e => { if (e.name !== 'AbortError' && id === requestId.current) { setError(e.message); setItems([]); } }).finally(() => { if (id === requestId.current) setLoading(false); });
    return () => controller.abort();
  }, [fetchResults, revision, ready, root]);
  const loadMore = async () => {
    if (paging.current || listed.current !== requestId.current) return false;
    paging.current = true; const id = requestId.current; setLoadingMore(true); setError('');
    try { const data = await fetchResults(items.length); if (id === requestId.current) { setItems(old => { const seen = new Set(old.map(item => item.id)); return [...old, ...data.items.filter(item => !seen.has(item.id))]; }); setMore(data.hasMore); return true; } } catch (e) { if (id === requestId.current) setError((e as Error).message); } finally { if (id === requestId.current) { paging.current = false; setLoadingMore(false); } }
    return false;
  };
  // Infinite scroll: the next page loads before the end of the grid comes into view.
  const loadMoreRef = useRef(loadMore);
  loadMoreRef.current = loadMore;
  useEffect(() => {
    if (!more || loading || error || mapped || !sentinel.current) return;
    const observer = new IntersectionObserver(entries => { if (entries[0].isIntersecting) void loadMoreRef.current(); }, { rootMargin: '0px 0px 1500px 0px' });
    observer.observe(sentinel.current);
    return () => observer.disconnect();
  }, [more, loading, error, mapped, items.length]);
  // A finished scan refreshes what is loaded in place: no loading state, no jump, viewer untouched.
  const liveRef = useRef({ fetchResults, count: 0 });
  liveRef.current = { fetchResults, count: items.length };
  useEffect(() => {
    if (!live) return;
    const controller = new AbortController(); const id = requestId.current; const { fetchResults: fetchFresh, count } = liveRef.current;
    fetchFresh(0, controller.signal, Math.min(200, Math.max(PAGE_SIZE, count))).then(data => {
      if (id !== requestId.current) return;
      setItems(old => { const fresh = new Set(data.items.map(item => item.id)); const merged = [...data.items, ...old.slice(data.items.length).filter(item => !fresh.has(item.id))]; setMore(data.total > merged.length); return merged; });
      setTotal(data.total);
    }).catch(() => { /* The next scan retries; the loaded grid stays as it was. */ });
    return () => controller.abort();
  }, [live]);
  // A jump down the timeline loads every page above its target, in as few requests as the server allows.
  const loadedRef = useRef({ items, more });
  loadedRef.current = { items, more };
  const reachTarget = useRef(-1);
  const reaching = useRef<Promise<void> | null>(null);
  const loadThrough = useCallback(async () => {
    const id = requestId.current;
    // Holding the paging lock for the whole jump keeps infinite scroll from appending underneath it.
    while (paging.current) await new Promise(done => setTimeout(done, 50));
    if (listed.current !== id) return;
    paging.current = true; setLoadingMore(true); setError('');
    const start = loadedRef.current;
    let { items: list, more: hasMore } = start;
    try {
      while (list.length <= reachTarget.current && hasMore && id === requestId.current) {
        const data = await fetchResults(list.length, undefined, Math.min(MAX_PAGE, reachTarget.current + 1 - list.length + PAGE_SIZE));
        const seen = new Set(list.map(item => item.id));
        list = [...list, ...data.items.filter(item => !seen.has(item.id))];
        hasMore = data.hasMore;
      }
    } catch (e) { if (id === requestId.current) setError((e as Error).message); }
    finally {
      // The grid lays out once, with every page in hand, rather than once per page.
      if (id === requestId.current && list !== start.items) { setItems(list); setMore(hasMore); }
      paging.current = false; setLoadingMore(false);
    }
  }, [fetchResults]);
  // Resolves when the loading it joined has finished, whether or not it reached the index.
  const reach = useCallback((index: number) => {
    reachTarget.current = Math.max(reachTarget.current, index);
    reaching.current ??= loadThrough().finally(() => { reaching.current = null; reachTarget.current = -1; });
    return reaching.current;
  }, [loadThrough]);
  const changeSelected = async (index: number) => { if (index < items.length) setSelected(index); else if (await loadMore()) setSelected(index); };
  const reset = () => { clearSearch(); setFilters(defaults); window.scrollTo({ top: 0 }); };
  useEffect(() => { window.scrollTo({ top: 0 }); }, [filters, submitted, queryMode, similar, upload]);
  // Image searches are answered by a ranked grid, wherever they start.
  const findSimilar = useCallback((id: string) => { setPeopleOpen(false); setDocumentsOpen(false); clearSearch(); setPicked(null); setSelected(null); setView('grid'); setSimilar(id); setMode('visual'); }, [clearSearch]);
  const searchWithImage = useCallback((file: File) => {
    if (!file.type.startsWith('image/') && !/\.(heic|heif)$/i.test(file.name)) { setError('Choose an image file to search.'); return; }
    if (file.size > UPLOAD_LIMIT) { setError(`Choose an image smaller than ${UPLOAD_LIMIT / 1024 / 1024} MB.`); return; }
    setPeopleOpen(false); setDocumentsOpen(false); clearSearch(); setPanel(null); setUpload(file); setMode('visual'); setSelected(null); setPicked(null); setView('grid');
  }, [clearSearch]);
  // A lifted map image follows the pointer until it is let go, and finds similar images if that is on the search bar.
  const carry = (id: string | null, x: number, y: number, dropped: boolean) => {
    const over = !!id && nearSearch(y);
    setDragging(!!id && !dropped); setOverSearch(over && !dropped); setCarried(id && !dropped ? { id, x, y } : null);
    if (over && dropped) findSimilar(id!);
    return over;
  };

  const showFolder = (path: string) => { setPeopleOpen(false); setDocumentsOpen(false); setSelected(null); setPicked(null); clearSearch(); setView('grid'); setFilters(f => ({ ...f, folder: path })); };
  useEffect(() => {
    const paste = (e: ClipboardEvent) => { const file = Array.from(e.clipboardData?.files || []).find(f => f.type.startsWith('image/')); if (file && ready) { e.preventDefault(); searchWithImage(file); } };
    // Slash, or Cmd or Ctrl and K, goes to the search bar from anywhere but a text field. A viewer or panel over it
    // closes first, since searching replaces what it shows; flushSync lets it hand focus back before the bar takes it.
    const keyboard = (e: KeyboardEvent) => {
      const slash = e.key === '/' && !e.metaKey && !e.ctrlKey && !e.altKey && !typing(e.target);
      const command = (e.metaKey || e.ctrlKey) && e.key === 'k';
      const input = searchRef.current;
      // Z undoes typing in a text field, but in the search bar only once it no longer holds the search shown.
      const undo = (e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === 'z';
      const editing = typing(e.target) && !(e.target === input && input?.value === searches.current.shown.text);
      if (undo && !editing && stepSearch(!e.shiftKey)) { e.preventDefault(); return; }
      if (!(slash || command) || !input) return;
      e.preventDefault();
      flushSync(() => { setSelected(null); setPicked(null); setPanel(null); setDuplicatesOpen(false); setPeopleOpen(false); setDocumentsOpen(false); });
      input.focus(); input.select();
    };
    window.addEventListener('paste', paste); window.addEventListener('keydown', keyboard);
    return () => { window.removeEventListener('paste', paste); window.removeEventListener('keydown', keyboard); };
  }, [searchWithImage, stepSearch, ready]);
  const filtered = isFiltered(filters);
  const searching = !!submitted || !!similar || !!upload;
  // An image search that failed because visual search is not set up offers to set it up instead of retrying.
  const offerSetup = searching && !!search && !visualReady && !settingUp(search);
  const [uploadUrl, setUploadUrl] = useState('');
  useEffect(() => { if (!upload) { setUploadUrl(''); return; } const url = URL.createObjectURL(upload); setUploadUrl(url); return () => URL.revokeObjectURL(url); }, [upload]);
  const reference = similar ? imageUrl(similar) : uploadUrl;
  // A dropped HEIC can be searched but not drawn by most browsers; it then shows as a generic image.
  const [referenceFailed, setReferenceFailed] = useState(false);
  useEffect(() => setReferenceFailed(false), [reference]);
  // The timeline belongs to the date-ordered grid; it is kept through live refreshes and dropped when the filters change.
  const [timeline, setTimeline] = useState<{ key: string; data: TimelineData } | null>(null);
  const timelineKey = JSON.stringify({ root, ...filterParams(filters) });
  useEffect(() => {
    if (!ready || mapped || searching) return;
    const controller = new AbortController();
    request<TimelineData>(`/api/timeline?${new URLSearchParams({ ...filterParams(filters), zone: Intl.DateTimeFormat().resolvedOptions().timeZone })}`, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted && data) setTimeline({ key: timelineKey, data }); })
      .catch(e => { if (!controller.signal.aborted && e.name !== 'AbortError') setTimeline(null); });
    return () => controller.abort();
  }, [ready, mapped, searching, timelineKey, revision, live]); // eslint-disable-line react-hooks/exhaustive-deps
  const timelineShown = sort === 'newest' && !!timeline && timeline.key === timelineKey && !mapped && !searching && !!items.length && timeline.data.months.length > 1 && timeline.data.total > TIMELINE_MIN;
  const scan = library?.scan;
  const scanBusy = scan?.state === 'scanning';
  // While new results load, the map keeps lighting the previous matches instead of flashing back to everything.
  const lastHighlight = useRef<string[] | null>(null);
  // The map lights every match, so it loads the pages the grid would only load on scrolling.
  const loadingMatches = mapped && searching && more && !error;
  useEffect(() => { if (loadingMatches && !loading) void reach(total - 1); }, [loadingMatches, loading, total, reach]);
  const highlight = useMemo(() => { if (!searching) lastHighlight.current = null; else if (!loading && !loadingMatches) lastHighlight.current = items.map(item => item.id); return lastHighlight.current; }, [searching, loading, loadingMatches, items]);
  const asked: Asked = similar || upload ? 'image' : queryMode === 'visual' ? 'words' : submitted ? 'name' : 'nothing';
  const subtitle = countLabel(asked, mapped, total, items.length);
  // Visual results only come from prepared images, so while the rest are being prepared the line says how many.
  const partial = queryMode === 'visual' || (queryMode === 'hybrid' && visualReady) || similar || upload ? search && search.indexed < search.total && `${search.indexed.toLocaleString()} of ${search.total.toLocaleString()} prepared` : '';
  const scope = [filters.folder && `in ${filters.folder}`, filters.type && typeLabel(filters.type), rangeLabel(filters), searching && !loading && partial].filter(Boolean).map(part => ` · ${part}`).join('');
  const gathering = scanBusy && !library?.counts.images;
  // Time left is measured here, where the status always arrives, so Library and the map have it the moment they open.
  const scanLeft = useRemaining(scanBusy && scan?.changed ? `scan:${root}` : '', scan?.done ?? 0, scan?.changed ?? 0);
  const searchLeft = useRemaining(search?.state === 'downloading' ? 'download' : search?.state === 'indexing' ? `index:${root}` : '', search?.state === 'downloading' ? search.received ?? 0 : search?.indexed ?? 0, search?.state === 'downloading' ? search.size ?? 0 : search?.total ?? 0);
  useEffect(() => { if (search?.state !== 'error') setSeenError(''); else if (panel === 'library') setSeenError(search.error ?? ''); }, [search?.state, search?.error, panel]);
  const collectionPreview = { rootName: folder?.name ?? '', platform: status?.platform ?? '', filters: defaults, photos: !!folder?.photos, onSimilar: visualReady ? findSimilar : null, onFolder: showFolder, onVisibilityChange: setCollectionViewerOpen };
  return <div data-selecting={selecting || undefined} className={ready ? (mapped ? 'app workspace map-view' : 'app workspace') : 'app'} onDragEnter={e => { if (ready && droppable(e)) { e.preventDefault(); dragDepth.current++; setDragging(true); } }} onDragOver={e => { if (!ready || !droppable(e)) return; e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; setOverSearch(nearSearch(e.clientY)); }} onDragLeave={() => { dragDepth.current--; if (dragDepth.current <= 0) { setDragging(false); setOverSearch(false); } }} onDrop={e => { if (!ready) return; e.preventDefault(); dragDepth.current = 0; setDragging(false); setOverSearch(false); if (!nearSearch(e.clientY)) return; const id = e.dataTransfer.getData(IMAGE_DRAG); const file = e.dataTransfer.files[0]; if (IMAGE_ID.test(id)) findSimilar(id); else if (file) searchWithImage(file); }}>
    {ready && <LibrarySidebar peopleOpen={peopleOpen} documentsOpen={documentsOpen} onDocuments={() => { setPeopleOpen(false); setDocumentsOpen(true); setView('grid'); setSelecting(false); setNavigationOpen(false); setPanel(null); }} onPeople={() => { setDocumentsOpen(false); setPeopleOpen(true); setView('grid'); setSelecting(false); setNavigationOpen(false); }} status={status!} folder={filters.folder} open={navigationOpen} exploring={mapped} onExplore={() => { setPeopleOpen(false); setDocumentsOpen(false); setView('map'); setNavigationOpen(false); }} onSearch={() => { setPeopleOpen(false); setDocumentsOpen(false); setView('grid'); setMode('hybrid'); setNavigationOpen(false); searchRef.current?.focus(); setPanel(null); }} onAll={() => { setPeopleOpen(false); setDocumentsOpen(false); setView('grid'); reset(); setNavigationOpen(false); }} onFolder={path => { showFolder(path); window.scrollTo(0, 0); setNavigationOpen(false); }} onChoose={() => setPanel('folder')} onOpened={applyStatus} onRefresh={refreshStatus} onDuplicates={() => { setDuplicatesOpen(true); setNavigationOpen(false); setPanel(null); }} />}
    <header inert={selecting} ref={headerRef} className="header" data-workspace={ready || undefined}>
      {ready ? <button className="text-button workspace-navigation" aria-expanded={navigationOpen} aria-controls="library-sidebar" onClick={() => setNavigationOpen(value => !value)}>Library</button> : <button className="wordmark" onClick={reset} aria-label={`${APP_NAME}, show every image`}><Lockup /><Mark className="compact-mark" /></button>}
      {ready && <form ref={anchors.search} className="search" data-drop={overSearch ? 'over' : dragging ? 'ready' : undefined} role="search" onSubmit={e => { e.preventDefault(); setPanel(null); setPeopleOpen(false); setDocumentsOpen(false); setSimilar(''); setUpload(null); setAskedMode(effectiveMode); setSubmitted(query.trim()); }}>
        {reference && !referenceFailed ? <img className="search-reference" src={reference} alt="Image you are matching" onError={() => setReferenceFailed(true)} /> : reference ? <ImageIcon aria-label="Image you are matching" /> : <Search />}<label className="sr-only" htmlFor="search">Search images</label><input ref={searchRef} id="search" aria-keyshortcuts="/ Meta+K Control+K" value={query} placeholder={dragging ? 'Drop an image to find similar' : similar || upload ? 'Similar images' : effectiveMode === 'visual' || (effectiveMode === 'hybrid' && visualReady) ? 'Search photos by description or filename' : 'Search file names'} onChange={e => setQuery(e.target.value)} />
        {(query || searching) && <button className="icon-button" type="button" aria-label="Clear search" onClick={clearSearch}><X /></button>}
        <button className="icon-button" type="button" aria-label="Search options" title="Search options" aria-haspopup="dialog" aria-expanded={panel === 'search'} onClick={() => setPanel('search')}><ChevronDown /></button>
        <button className="icon-button image-search-button" type="button" aria-label="Search by image" title="Search by image" disabled={!visualReady} onClick={() => uploadRef.current?.click()}><ImageIcon /></button>
      </form>}
      <div className="header-actions">{ready && mapped && <button className="text-button" onClick={() => setView('grid')}>Back to photos</button>}{ready && <><button ref={anchors.filters} className={filtered ? 'text-button filter-on' : 'text-button'} aria-label={filtered ? 'Filters, on' : 'Filters'} title={filtered ? 'Filters are on' : 'Filters'} aria-expanded={panel === 'filters'} onClick={() => setPanel('filters')}><SlidersHorizontal /><span>Filter</span></button></>}{ready && <button ref={anchors.library} className="icon-button" aria-label="Info" title="Info" aria-expanded={panel === 'library'} onClick={() => setPanel('library')}><Info /></button>}<button className="icon-button" aria-label={theme === 'light' ? 'Switch to dark mode' : 'Switch to light mode'} title={theme === 'light' ? 'Dark mode' : 'Light mode'} onClick={() => setTheme(theme === 'light' ? 'dark' : 'light')}>{theme === 'light' ? <Moon /> : <Sun />}</button></div>
    </header>
    {ready && !peopleOpen && !documentsOpen && <div className="workspace-title"><h1>{mapped ? 'Visual Explore' : searching ? 'Search results' : filters.folder || 'All photos'}</h1>{!mapped && <div className="selection-tools"><SearchTools key={root} root={root} query={query} mode={effectiveMode} filters={filters} sort={sort} canSave={!similar && !upload && (!!query.trim() || filtered)} onSearch={text => { clearSearch(); setQuery(text); setSubmitted(text); setAskedMode(effectiveMode); }} onRestore={saved => { clearSearch(); setQuery(saved.query); setSubmitted(saved.query); setAskedMode(saved.mode); setMode(saved.mode); setFilters(saved.filters); setSort(saved.sort); }} /><label className="workspace-sort"><span className="sr-only">Sort images</span><select value={similar || upload || (submitted && (queryMode === 'visual' || queryMode === 'hybrid')) ? 'relevance' : sort} disabled={mapped || !!similar || !!upload || (!!submitted && (queryMode === 'visual' || queryMode === 'hybrid'))} onChange={event => { setSort(event.target.value as Sort); window.scrollTo(0, 0); }}>{(similar || upload || (submitted && (queryMode === 'visual' || queryMode === 'hybrid'))) && <option value="relevance">Relevance</option>}{SORTS.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}</select></label>{selecting && <><span role="status">{marked.size} selected</span><button className="text-button" onClick={() => setMarked(new Set(items.map(item => item.id)))}>Select loaded</button><button className="text-button" disabled={!marked.size} onClick={() => setMarked(new Set())}>Clear</button></>}<PhotoActions onFolderSelection={ids => { setMarked(new Set(ids)); setSelecting(ids.length > 0); }} key={`${root}:${filters.folder}`} folder={filters.folder} items={items} marked={marked} selecting={selecting} available={status?.platform === 'darwin' && !folder?.photos} onChanged={() => { setMarked(new Set()); setRevision(value => value + 1); refreshStatus(); }} /><button className="text-button secondary" aria-pressed={selecting} onClick={() => { setSelecting(value => !value); setMarked(new Set()); }}>{selecting ? 'Done selecting' : 'Select'}</button></div>}</div>}
    {ready && mapped && <p className="explore-intro">Discover photos that look alike. Scroll to zoom, drag to explore, or select a photo to open it.</p>}
    {ready && !peopleOpen && !documentsOpen && <div className="library-meta"><p aria-live="polite">{loading || loadingMatches ? 'Finding images…' : error && !items.length ? 'No results' : subtitle}{scope}</p>{library && <Activity library={library} gathering={!!gathering} hideError={!!seenError && seenError === search?.error} onOpen={() => setPanel('library')} />}<button ref={anchors.folder} className="text-button folder-button" title={`${folder!.path}. Choose another folder`} aria-expanded={panel === 'folder'} onClick={() => setPanel('folder')}><FolderOpen /><span>{folder!.name}</span></button></div>}
    <main aria-busy={loading} data-timeline={timelineShown || undefined}>
      {offline && <div className="notice error" role="alert"><span>{APP_NAME} is not responding. If you quit it or closed its Terminal window, start it again.</span><button className="text-button secondary" onClick={refreshStatus}>Retry</button></div>}
      {status && !folder ? <div className="empty welcome"><Mark className="welcome-mark" /><h1>Choose a folder of images</h1><p>{APP_NAME} shows every image inside it, including subfolders, and keeps its own cache. Your files are never changed.</p>{status.platform === 'darwin' && !status.photos && <p>Apple Photos libraries are skipped. Export photos to a folder to include them.</p>}<FolderChooser status={status} offerSetup={!status.model.present} onOpened={applyStatus} onSetUp={setUpSearch} /></div>
      : !ready ? <div className="skeleton" aria-label="Loading images">{Array.from({ length: 5 }, (_, i) => <span key={i} />)}</div>
      : peopleOpen ? <People key={root} revision={library!.revision} preview={collectionPreview} /> : documentsOpen ? <Documents key={root} search={library!.search} revision={library!.revision} preview={collectionPreview} onSetUp={async () => { await post('/api/search/index'); void refreshStatus(); }} /> : mapped ? <Embedding key={root} root={root} filters={filters} highlight={highlight} search={library!.search} model={status!.model} scanning={!!scanBusy} revision={revision + live} filtered={filtered} searching={searching} onOpen={setPicked} onSimilar={findSimilar} onCarry={carry} left={searchLeft} onSetUp={setUpSearch} onReset={reset} /> : <>
      {scan?.state === 'error' && <div className="notice error" role="alert"><span>{scan.error}{library!.counts.images ? ' Showing the images from the last scan.' : ''}</span><button className="text-button secondary" onClick={() => setPanel('folder')}>Choose folder</button></div>}
      {error && <div className="notice error" role="alert"><span>{error}</span>{offerSetup ? <button className="text-button secondary" onClick={() => { clearSearch(); setError(''); void setUpSearch(); }}>{SET_UP}</button> : <button className="text-button secondary" onClick={() => setRevision(r => r + 1)}>Retry</button>}</div>}
      {loading && !items.length ? <div className="skeleton" aria-label="Loading images">{Array.from({ length: 5 }, (_, i) => <span key={i} />)}</div>
      : !items.length && !error ? (queryMode === 'name' && search && !visualReady ? <div className="empty"><h1>No file names match</h1><p>{settingUp(search) ? 'Searching by description works once visual search is ready. Its progress shows above.' : `${SET_UP} to find images by describing them.`}</p>{settingUp(search) ? <button className="text-button secondary" onClick={clearSearch}>Clear search</button> : <button className="text-button primary" onClick={() => { clearSearch(); void setUpSearch(); }}>{SET_UP}</button>}</div>
        : searching || filtered ? <div className="empty"><h1>No images here</h1><p>Try another search, or widen the folder, type or date filters.</p><button className="text-button secondary" onClick={reset}>Clear search and filters</button></div>
        : gathering ? <div className="empty"><h1>Gathering your images</h1><p>{scan?.changed ? `Reading ${scan.done?.toLocaleString()} of ${plural(scan.changed, 'file')} in ${folder!.name}. Images appear as they are found.` : scan?.found ? `Looking through ${folder!.name}. ${plural(scan.found, 'image file')} found so far.` : `Looking through ${folder!.name} and its subfolders.`}</p>{scanLeft && <p>{scanLeft}</p>}<div className="empty-progress"><Progress value={scan?.changed ? (scan.done ?? 0) / scan.changed : null} label="Reading images" /></div></div>
        : <div className="empty"><h1>No images in this folder</h1><p>{folder!.name} has no JPEG, PNG, HEIC, WebP, GIF, TIFF, BMP or AVIF files. Hidden folders are skipped.</p><button className="text-button secondary" onClick={() => setPanel('folder')}>Choose another folder</button></div>)
      : <Gallery ref={galleryRef} items={items} sections={!searching && sort === 'newest'} onOpen={setSelected} selecting={selecting} marked={marked} onToggle={toggleMarked} />}
      {timelineShown && <Timeline data={timeline.data} loaded={items.length} gallery={galleryRef} header={headerRef} onReach={reach} />}
      {more && !loading && <div className="load-more" ref={sentinel} aria-live="polite">{loadingMore ? 'Loading…' : ''}</div>}
      </>}
    </main>
    {duplicatesOpen && ready && <DuplicateReview key={root} root={root} onClose={() => setDuplicatesOpen(false)} onRefresh={refreshStatus} />}
    {panel === 'filters' && <FilterPanel filters={filters} anchor={anchor('filters')} onApply={setFilters} onClose={() => setPanel(null)} />}
    {panel === 'library' && status?.library && <LibraryPanel status={status} scanLeft={scanLeft} searchLeft={searchLeft} onSetUp={setUpSearch} shown={filtered && !searching && !loading ? total : null} narrowed={filtered || searching} anchor={anchor('library')} onClose={() => setPanel(null)} onRefresh={refreshStatus} />}
    {panel === 'folder' && status && <FolderPanel status={status} anchor={anchor('folder')} onOpened={applyStatus} onClose={() => setPanel(null)} />}
    {panel === 'search' && status && <SearchMenu mode={effectiveMode} search={search} model={status.model} anchor={anchor('search')} onMode={next => { setMode(next); if (submitted) setAskedMode(next); }} onSetUp={() => { setMode('visual'); void setUpSearch(); }} onUpload={() => uploadRef.current?.click()} onClose={() => setPanel(null)} />}
    {selected !== null && items[selected] && <Viewer items={items} index={selected} onChange={changeSelected} total={total} hasMore={more} loadingMore={loadingMore} pageError={error} rootName={folder?.name ?? ''} platform={status?.platform ?? ''} filters={filters} photos={!!folder?.photos} onClose={() => setSelected(null)} onSimilar={visualReady ? findSimilar : null} onFolder={showFolder} />}
    {picked && <Viewer items={[picked]} index={0} onChange={() => {}} total={1} hasMore={false} loadingMore={false} pageError="" rootName={folder?.name ?? ''} platform={status?.platform ?? ''} filters={filters} photos={!!folder?.photos} onClose={() => setPicked(null)} onSimilar={visualReady ? findSimilar : null} onFolder={showFolder} />}
    {carried && <img className="carried" src={imageUrl(carried.id)} alt="" style={{ left: carried.x, top: carried.y }} />}
    <input className="sr-only" ref={uploadRef} type="file" accept="image/*,.heic,.heif" aria-label="Image to match" tabIndex={-1} onChange={e => { if (e.target.files?.[0]) searchWithImage(e.target.files[0]); e.target.value = ''; }} />
  </div>;
}
