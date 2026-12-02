import { useEffect } from 'react';
import type { ComponentProps } from 'react';
import Gallery from './Gallery';
import Viewer from './Viewer';
import type { Collection } from './useCollection';
import type { Picture } from './types';

export type CollectionPreview = Pick<ComponentProps<typeof Viewer>, 'rootName' | 'platform' | 'filters' | 'photos' | 'onSimilar' | 'onFolder'> & {
  onVisibilityChange?: (open: boolean) => void;
};

export default function CollectionGallery({ collection, preview, onOpen }: {
  collection: Collection; preview?: CollectionPreview; onOpen?: (picture: Picture) => void;
}) {
  const { data, index, selectedId, setSelectedId } = collection;
  const notify = preview?.onVisibilityChange;
  useEffect(() => { notify?.(selectedId !== null); return () => notify?.(false); }, [selectedId, notify]);
  if (!data?.items.length) return null;
  return <>
    <Gallery items={data.items} sections onOpen={index => { if (preview) setSelectedId(data.items[index].id); else onOpen?.(data.items[index]); }} />
    {preview && index >= 0 && <Viewer {...preview} scope={collection.scope} items={data.items} index={index} total={data.total}
      hasMore={data.hasMore} loadingMore={collection.loadingMore} pageError={collection.error}
      onChange={collection.change} onClose={() => setSelectedId(null)} />}
  </>;
}
