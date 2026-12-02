import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, Check, Users } from 'lucide-react';
import CollectionGallery from './CollectionGallery';
import type { CollectionPreview } from './CollectionGallery';
import useCollection from './useCollection';
import { post, request, type Picture } from './types';

interface Person { id: string; name: string; photos: number; cover: string }
interface Face { id: string; image_id: string; box: string; person?: string; name?: string; decision?: string }
interface Candidate { id: string; photos: number; cover: string; faces: string[]; score: number }
interface Suggestions { items: Candidate[]; total: number }
interface State { enabled: boolean; paused: boolean; state: string; error: string; processed: number; total: number; people: Person[]; selectedPerson?: string; undo?: { id: number; action: string } | null; autoUndo?: { id: number; action: string } | null }

const personNames = new Intl.Collator(undefined, { sensitivity: 'base', numeric: true });

export default function People({ onOpen, preview, revision = 0 }: { onOpen?: (picture: Picture) => void; preview?: CollectionPreview; revision?: number }) {
  const [state, setState] = useState<State | null>(null);
  const [person, setPerson] = useState('');
  const [faces, setFaces] = useState<Face[]>([]);
  const [memberRevision, setMemberRevision] = useState(0);
  const [name, setName] = useState('');
  const [picker, setPicker] = useState<string | null>(null);
  const [expandedPerson, setExpandedPerson] = useState('');
  const [savedSuggestions, setSuggestions] = useState<Suggestions | null>(null);
  const [chosenMatches, setMatches] = useState<Set<string>>(new Set());
  const [suggestionRevision, setSuggestionRevision] = useState(0);
  const [feedback, setFeedback] = useState('');
  const [reviewedBatch, setReviewedBatch] = useState(false);
  const [newName, setNewName] = useState('');
  const [applyGroup, setApplyGroup] = useState(false);
  const pickerDialog = useRef<HTMLDialogElement>(null);
  const [consent, setConsent] = useState(false);
  const [clearConfirmed, setClearConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [stateError, setStateError] = useState('');
  const [suggestionsError, setSuggestionsError] = useState('');
  const stateRequest = useRef(0);
  const suggestionRequest = useRef(0);
  const people = useMemo(() => [...(state?.people ?? [])].sort((left, right) => {
    const leftNamed = !!left.name.trim();
    const rightNamed = !!right.name.trim();
    if (leftNamed !== rightNamed) return leftNamed ? -1 : 1;
    if (leftNamed) return personNames.compare(left.name, right.name) || left.id.localeCompare(right.id);
    return right.photos - left.photos || left.id.localeCompare(right.id);
  }), [state?.people]);
  const remainingSuggestions = savedSuggestions?.items.filter(item => people.some(group => group.id === item.id && !group.name.trim())) ?? [];
  const suggestions = savedSuggestions && { ...savedSuggestions, items: remainingSuggestions,
    total: Math.max(0, savedSuggestions.total - (savedSuggestions.items.length - remainingSuggestions.length)) };
  const matches = new Set([...chosenMatches].filter(id => remainingSuggestions.some(item => item.id === id)));
  const selected = people.find(item => item.id === person);
  const collection = useCollection({ person }, `${revision}:${selected?.photos}:${selected?.name}`, memberRevision, !!person);
  const faceScope = useRef('');
  const mergeTargets = people.filter(item => item.id !== person && !!item.name.trim());
  const pickerFace = faces.find(face => face.id === picker);
  const assignedPerson = pickerFace?.person ?? person;
  const refresh = async () => {
    const version = stateRequest.current;
    try {
      const result = await request<State>('/api/people');
      if (version === stateRequest.current) { setState(result); setStateError(''); }
    }
    catch (e) { if (version === stateRequest.current) setStateError((e as Error).message); }
  };
  useEffect(() => {
    const controller = new AbortController();
    const load = () => {
      const version = stateRequest.current;
      return request<State>('/api/people', { signal: controller.signal }).then(data => {
        if (!controller.signal.aborted && version === stateRequest.current) { setState(data); setStateError(''); }
      }, e => { if (!controller.signal.aborted && version === stateRequest.current) setStateError((e as Error).message); });
    };
    void load(); const timer = setInterval(() => void load(), 2500);
    return () => { controller.abort(); clearInterval(timer); };
  }, []);
  useEffect(() => {
    setName(selected?.name ?? '');
    setFeedback('');
  }, [person, selected?.name]);
  useEffect(() => {
    const controller = new AbortController();
    if (faceScope.current !== person) { setFaces([]); faceScope.current = person; }
    if (!person) return () => controller.abort();
    request<Face[]>(`/api/people/members?person=${person}`, { signal: controller.signal }).then(data => { if (!controller.signal.aborted) setFaces(data); }, e => { if (!controller.signal.aborted) setError((e as Error).message); });

    return () => controller.abort();
  }, [person, state?.processed, selected?.photos, selected?.name, memberRevision]);
  useEffect(() => {
    const controller = new AbortController();
    const version = ++suggestionRequest.current;
    setSuggestions(null); setSuggestionsError(''); setMatches(new Set()); setReviewedBatch(false);
    if (!person || !selected?.name) return () => controller.abort();
    request<Suggestions>(`/api/people/suggestions?person=${person}`, { signal: controller.signal }).then(data => {
      if (!controller.signal.aborted && version === suggestionRequest.current) setSuggestions(data);
    }, e => { if (!controller.signal.aborted && version === suggestionRequest.current) setSuggestionsError((e as Error).message); });
    return () => controller.abort();
  }, [person, selected?.name, suggestionRevision]);
  const update = async (values: Record<string, unknown>) => {
    stateRequest.current += 1;
    suggestionRequest.current += 1;
    setBusy(true); setError(''); setFeedback('');
    try {
      const result = await post<State>('/api/people', values);
      stateRequest.current += 1;
      setState(result);
      if (values.action === 'match' || values.action === 'reject' || values.action === 'defer') {
        const removed = new Set(values.sources as string[]);
        setSuggestions(previous => previous && ({
          items: previous.items.filter(item => !removed.has(item.id)),
          total: Math.max(0, previous.total - removed.size),
        }));
        setMatches(new Set());
        setReviewedBatch(true);
        const destination = result.people.find(item => item.id === result.selectedPerson);
        setFeedback(values.action === 'match'
          ? `Added ${removed.size} ${removed.size === 1 ? 'match' : 'matches'} to ${destination?.name}. Now ${destination?.photos.toLocaleString()} photos.`
          : values.action === 'defer' ? 'Set aside for now. These groups will be reconsidered when their face evidence changes.' : `Dismissed ${removed.size} possible ${removed.size === 1 ? 'match' : 'matches'}.`);
      } else setSuggestionRevision(value => value + 1);
      const resolved = result.selectedPerson ?? person;
      if (resolved && !result.people.some(item => item.id === resolved)) {
        setPerson(''); setFaces([]);
      } else if (resolved) {
        setPerson(resolved);
        if (result.selectedPerson && values.action !== 'match' && values.action !== 'reject') setExpandedPerson(resolved);
        setMemberRevision(value => value + 1);
      }
      return true;
    } catch (e) { setError((e as Error).message); setMemberRevision(value => value + 1); setSuggestionRevision(value => value + 1); return false; }
    finally { stateRequest.current += 1; setBusy(false); }
  };
  useEffect(() => {
    const dialog = pickerDialog.current;
    if (picker && dialog && !dialog.open) {
      setNewName(''); setApplyGroup(!selected?.name); dialog.showModal();
    } else if (!picker) dialog?.close();
  }, [picker, selected?.name]);
  const choosePerson = async (target?: string) => {
    const success = await update(picker === 'merge'
      ? { action: 'merge', source: person, target }
      : { action: 'assign', face: picker, person: target, name: newName, scope: applyGroup ? 'group' : 'face' });
    if (success) setPicker(null);
  };
  return <section className="people-page" aria-label="People">
    <header className="people-heading"><div>{person && <button className="text-button" onClick={() => setPerson('')}><ArrowLeft />People</button>}<h1>{selected ? selected.name || 'Unnamed person' : 'People'}</h1></div>
      {state?.enabled && <div className="people-progress"><span role="status">{state.processed.toLocaleString()} of {state.total.toLocaleString()} photos checked{state.paused ? ' · Paused' : state.state === 'loading' ? ' · Setting up' : state.state === 'indexing' ? ' · Processing' : state.state === 'grouping' ? ' · Grouping similar faces' : state.state === 'waiting' ? ' · Waiting for processing time' : ''}</span><button className="text-button" disabled={busy} onClick={() => void update({ action: state.paused ? 'resume' : 'pause' })}>{state.paused ? 'Resume' : 'Pause'}</button>{state.state === 'error' && <button className="text-button" disabled={busy} onClick={() => void update({ action: 'resume' })}>Retry</button>}</div>}
    </header>
    {state?.undo && <p><button className="text-button secondary" disabled={busy} onClick={() => void update({ action: 'undo', id: state.undo?.id })}>Undo last correction</button><span className="muted"> Names, matches and corrections are saved on this Mac.</span></p>}
    {state?.autoUndo && <p><button className="text-button secondary" disabled={busy || state.state === 'grouping'} onClick={() => void update({ action: 'undo', automatic: true, id: state.autoUndo?.id })}>Undo last automatic grouping</button></p>}
    {stateError && <p className="error-copy" role="alert">{stateError} <button className="text-button" onClick={() => void refresh()}>Retry People</button></p>}
    {error || state?.error ? <p className="error-copy" role="alert">{error || state?.error}</p> : null}
    {!state ? !stateError && <p role="status">Loading People…</p> : !state.enabled ? <div className="people-setup"><Users /><h2>Find the people in your photos</h2><p>Group similar faces on this Mac, then add names and correct matches.</p><p className="muted">Setup downloads about 39 MB of face models once. Face processing uses up to two CPU threads and saves progress as it goes.</p><label className="check"><input type="checkbox" checked={consent} onChange={event => setConsent(event.target.checked)} /><span>Enable local face processing for this library.</span></label><button className="text-button primary" disabled={!consent || busy} onClick={() => void update({ action: 'enable', consent: true })}>Enable People</button></div>
    : selected ? <>
      <div className="people-edit"><form onSubmit={event => { event.preventDefault(); void update({ action: 'name', person, name }); }}><label htmlFor="person-name">Name</label><input id="person-name" value={name} maxLength={80} onChange={event => setName(event.target.value)} placeholder="Add a name" /><button className="text-button secondary" disabled={busy || !name.trim()}>Save name</button></form>
        {!!mergeTargets.length && <button className="text-button secondary" disabled={busy} onClick={() => setPicker('merge')}>Same person? Merge groups</button>}
      </div>
      <p className="muted" role="status">{selected.photos.toLocaleString()} {selected.photos === 1 ? 'photo' : 'photos'}</p>
      {feedback && <p role="status">{feedback}</p>}
      {selected.name && state.state !== 'grouping' && <section className="possible-matches" aria-label="Possible matches">
        <div className="people-heading"><h2>Possible matches</h2><button className="text-button" disabled={busy} onClick={() => { setFeedback(''); setSuggestionRevision(value => value + 1); }}>Check again</button></div>
        {suggestionsError ? <p className="error-copy" role="alert">{suggestionsError} <button className="text-button" disabled={busy} onClick={() => setSuggestionRevision(value => value + 1)}>Retry matches</button></p> : !suggestions ? <p role="status">Checking saved faces…</p> : !suggestions.items.length ? <><p className="muted">{reviewedBatch ? 'This batch has been reviewed.' : 'No additional groups to suggest right now.'}</p>{reviewedBatch && <button className="text-button secondary" disabled={busy} onClick={() => setSuggestionRevision(value => value + 1)}>Show more possible matches</button>}</> : <>
          <p>Review these groups before adding them to {selected.name}. Choose Different person to dismiss a group.</p>
          <button className="text-button secondary" disabled={busy} onClick={() => setMatches(matches.size === suggestions.items.length ? new Set() : new Set(suggestions.items.map(item => item.id)))}>{matches.size === suggestions.items.length ? 'Deselect all' : 'Select all'}</button>
          <div className="possible-match-grid">{suggestions.items.map((candidate, index) => <div className="possible-match" key={candidate.id}>
            <label className="check"><input type="checkbox" disabled={busy} aria-label={`Select possible match ${index + 1}`} checked={matches.has(candidate.id)} onChange={event => setMatches(previous => {
              const next = new Set(previous);
              if (event.target.checked) next.add(candidate.id); else next.delete(candidate.id);
              return next;
            })} /><span>{candidate.photos.toLocaleString()} {candidate.photos === 1 ? 'photo' : 'photos'}</span></label>
            <div className="possible-match-faces">{candidate.faces.map(face => <img key={face} src={`/api/people/face/${face}`} alt="Possible matching face" loading="lazy" decoding="async" />)}</div>
            <button className="text-button" disabled={busy} onClick={() => setPerson(candidate.id)}>Review group</button>
            <button className="text-button" disabled={busy} onClick={() => void update({ action: 'defer', target: person, sources: [candidate.id] })}>Not sure</button>
            <button className="text-button" disabled={busy} onClick={() => void update({ action: 'reject', target: person, sources: [candidate.id] })}>Different person</button>
          </div>)}</div>
          <button className="text-button secondary" disabled={busy || !matches.size} onClick={() => void update({ action: 'match', target: person, sources: [...matches] })}>Add selected to {selected.name}{matches.size ? ` (${matches.size})` : ''}</button>
          {suggestions.total > suggestions.items.length && <p className="muted">{suggestions.items.length} groups remain in this batch. Check again to find more possible matches.</p>}
        </>}
      </section>}
      <details key={`${person}:${!!selected.name}`} className="face-corrections" open={expandedPerson === person} onToggle={event => setExpandedPerson(event.currentTarget.open ? person : '')}><summary>{selected.name ? 'Correct face matches' : 'Review detected faces'}</summary><p className="muted">{selected.name ? 'These faces are assigned to this person. Change an incorrect match or dismiss a false detection.' : 'Name this group or match it to an existing person.'}</p><div className="face-review-grid">{faces.map(face => {
        const assignedName = selected?.name || face.name || '';
        return <div key={face.id}><img loading="lazy" decoding="async" src={`/api/people/face/${face.id}`} alt="Detected face" /><span className="face-assignment" data-named={!!assignedName || undefined}>{assignedName && <Check />}{assignedName || 'Unnamed person'}</span><span className="muted">{face.decision === 'confirmed' ? 'Confirmed by you' : face.decision === 'automatic' ? 'Automatic match' : 'Saved assignment'}</span><button className="text-button" disabled={busy} onClick={() => setPicker(face.id)}>{assignedName ? 'Change person' : 'Name or match person'}</button><button className="text-button" disabled={busy} onClick={() => void update({ action: 'separate', face: face.id })}>Separate face</button><button className="text-button" disabled={busy} onClick={() => void update({ action: 'ignore', face: face.id })}>Not a face</button></div>;
      })}</div></details>
      {collection.pending && <p className="collection-update" role="status">New or updated photos are available. <button className="text-button secondary" onClick={collection.refresh}>Refresh photos</button></p>}
      {collection.error && <p role="alert">{collection.error} <button className="text-button" onClick={collection.refresh}>Retry photos</button></p>}
      {collection.loading && !collection.data && <p role="status">Loading photos…</p>}
      <CollectionGallery collection={collection} preview={preview} onOpen={onOpen} />{collection.data?.hasMore && <button className="text-button secondary" disabled={busy || collection.loadingMore} onClick={() => void collection.loadMore()}>Load more photos</button>}
    </> : <>
      {!state.people.length ? <div className="people-empty"><Users /><h2>{state.processed < state.total ? 'Looking for faces' : 'No face groups yet'}</h2><p className="muted">Groups appear as photos are processed. Small, blurred, or turned-away faces may be missed.</p></div> : <div className="people-grid">{people.map(item => <button className="person-card" key={item.id} onClick={() => setPerson(item.id)}><img loading="lazy" decoding="async" src={`/api/people/face/${item.cover}`} alt="" /><strong>{item.name || 'Add a name'}</strong><span>{item.photos.toLocaleString()} {item.photos === 1 ? 'photo' : 'photos'}</span></button>)}</div>}
    </>}
    <dialog className="person-picker" ref={pickerDialog} aria-label={picker === 'merge' ? 'Merge person groups' : 'Name or match person'} onCancel={() => setPicker(null)}>
      <header><h2>{picker === 'merge' ? 'Who is the same person?' : 'Who is this?'}</h2><button className="text-button" disabled={busy} onClick={() => setPicker(null)}>Close</button></header>
      {picker && picker !== 'merge' && <img className="assign-face" src={`/api/people/face/${picker}`} alt="Face to name or match" />}
      <p>{picker === 'merge' ? `Add all photos in this group to the named person you choose.` : 'Choose a person by their photo and name.'}</p>
      <div className="person-picker-grid">{picker && (picker === 'merge' ? mergeTargets : people).map(item => <button className="person-card" key={item.id} disabled={busy} aria-pressed={picker === 'merge' ? undefined : item.id === assignedPerson} onClick={() => void choosePerson(item.id)}><img loading="lazy" decoding="async" src={`/api/people/face/${item.cover}`} alt="" /><strong>{item.name || 'Unnamed person'}</strong>{picker !== 'merge' && item.id === assignedPerson && <span className="person-current"><Check />{item.name ? 'Current person' : 'Current group'}</span>}<span>{item.photos} {item.photos === 1 ? 'photo' : 'photos'}</span></button>)}</div>
      {picker && picker !== 'merge' && selected && selected.photos > 1 && <label className="check person-scope"><input type="checkbox" checked={applyGroup} onChange={event => setApplyGroup(event.target.checked)} /><span>Apply to all {selected.photos.toLocaleString()} photos in this group</span></label>}
      {picker && picker !== 'merge' && <form onSubmit={event => { event.preventDefault(); void choosePerson(); }}><label htmlFor="new-person-name">Or create a person</label><input id="new-person-name" maxLength={80} value={newName} onChange={event => setNewName(event.target.value)} placeholder="Enter a name" /><button className="text-button secondary" disabled={busy || !newName.trim()}>Save person</button></form>}
      {error && <p className="error-copy" role="alert">{error}</p>}
    </dialog>
    {state && (state.enabled || !!state.people.length) && <details className="people-settings"><summary>People settings</summary><p>Clear face crops, names and groups for this library. Your photos stay in their folders. Processing turns off.</p><label className="check"><input type="checkbox" checked={clearConfirmed} onChange={event => setClearConfirmed(event.target.checked)} /><span>Clear this library’s face data.</span></label><button className="text-button danger-action" disabled={busy || !clearConfirmed} onClick={() => { void update({ action: 'clear', confirmed: true }).then(success => { if (success) { setPerson(''); setConsent(false); setClearConfirmed(false); } }); }}>Clear face data</button><button className="text-button" onClick={() => void refresh()}>Refresh</button></details>}
  </section>;
}
