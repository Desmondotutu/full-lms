import { useEffect, useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Modal } from '@/components/Modal';
import { contentItemsApi } from '@/api/courses';
import { unpackList } from '@/api/pagination';

interface Props {
  open: boolean;
  onClose: () => void;
  itemId: number | null;
  /** Navigates to an adjacent item in the module (ITM-06 prev/next). */
  onNavigate?: (itemId: number) => void;
}

/**
 * Content item overlay (ITM-01..06): opens any content item in a modal,
 * renders its payload by type, and exposes Previous/Next arrows within the
 * owning module (ITM-06 — present on all item types incl. LTI/SCORM, which
 * ride the same ordered content-item list).
 */
export function ContentItemViewer({ open, onClose, itemId, onNavigate }: Props) {
  const contentRef = useRef<HTMLDivElement>(null);
  const { data: item, isLoading } = useQuery({
    queryKey: ['content-item', itemId],
    queryFn: async () => {
      const res = await contentItemsApi.get(itemId as number);
      return res.data;
    },
    enabled: open && !!itemId,
  });

  const moduleId = (item as any)?.module as number | undefined;
  const { data: moduleItemsResp } = useQuery({
    queryKey: ['content-items', moduleId],
    queryFn: async () => {
      const res = await contentItemsApi.list({ module_id: String(moduleId) });
      return res.data;
    },
    enabled: open && !!moduleId,
  });
  const moduleItems = unpackList(moduleItemsResp);

  // Reset overlay scroll whenever the displayed item changes (prev/next nav).
  useEffect(() => {
    if (contentRef.current) contentRef.current.scrollTo(0, 0);
  }, [itemId, (item as any)?.id]);

  const idx = moduleItems.findIndex((i: any) => i.id === itemId);
  const prevItem = idx > 0 ? moduleItems[idx - 1] : null;
  const nextItem = idx >= 0 && idx < moduleItems.length - 1 ? moduleItems[idx + 1] : null;

  const step = (direction: -1 | 1) => {
    const target = direction === -1 ? prevItem : nextItem;
    if (target && onNavigate) onNavigate(target.id);
  };

  return (
    <Modal open={open} onClose={onClose} title={item?.title || 'Content Item'}>
      <div ref={contentRef} className="space-y-3">
        {isLoading && <div className="text-sm text-neutral-500">Loading…</div>}
        {!isLoading && item && (
          <>
            <div className="text-xs text-neutral-500 uppercase tracking-wide">{item.content_type}</div>
            {item.body && (
              <div className="prose prose-sm max-w-none" dangerouslySetInnerHTML={{ __html: item.body }} />
            )}
            {item.video_url && (
              <a href={item.video_url} target="_blank" rel="noreferrer" className="text-primary-600 underline">
                Open video
              </a>
            )}
            {item.external_url && (
              <a href={item.external_url} target="_blank" rel="noreferrer" className="text-primary-600 underline">
                Open link
              </a>
            )}
            {item.document && (
              <a href={item.document} target="_blank" rel="noreferrer" className="text-primary-600 underline">
                Download document
              </a>
            )}
            {item.content_text && !item.body && (
              <p className="text-sm text-neutral-700 whitespace-pre-wrap">{item.content_text}</p>
            )}
            {/* ITM-06 — Previous/Next within the module; disabled at boundaries. */}
            <div className="flex items-center justify-between gap-2 pt-2 border-t border-neutral-100">
              <button
                type="button"
                onClick={() => step(-1)}
                disabled={!prevItem}
                aria-label="Previous content item"
                className="text-xs px-3 py-1.5 rounded-md border border-neutral-200 text-primary-600 hover:bg-primary-50 disabled:text-neutral-300 disabled:border-neutral-100 transition-colors"
              >
                ← Previous{prevItem ? `: ${prevItem.title}` : ''}
              </button>
              <button
                type="button"
                onClick={() => step(1)}
                disabled={!nextItem}
                aria-label="Next content item"
                className="text-xs px-3 py-1.5 rounded-md border border-neutral-200 text-primary-600 hover:bg-primary-50 disabled:text-neutral-300 disabled:border-neutral-100 transition-colors"
              >
                Next →{nextItem ? `: ${nextItem.title}` : ''}
              </button>
            </div>
          </>
        )}
      </div>
    </Modal>
  );
}
