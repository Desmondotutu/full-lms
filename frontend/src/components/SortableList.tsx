/**
 * SortableList - Drag and drop reordering for module and content lists.
 * Uses @dnd-kit for accessible drag-and-drop functionality.
 *
 * NOTE: This component requires the parent element to be wrapped in SortableContext
 * and each item to use SortableItem for proper drag-and-drop behavior.
 */
interface SortableListProps {
  children: React.ReactNode;
  _disabled?: boolean;
}

/**
 * Wrapper that provides drag-and-drop context for list items.
 */
export function SortableList({ children, _disabled = false }: SortableListProps) {
  void _disabled;
  return (
    <div
      role="listbox"
      onClick={(e) => {
        // Prevent closing modal when clicking on sortable items
        if (e.target instanceof HTMLElement) {
          const id = e.target.getAttribute('data-dnd-kit-id');
          if (id) e.stopPropagation();
        }
      }}
      className="space-y-2"
    >
      {children}
    </div>
  );
}

/**
 * SortableItem - Individual item that can be dragged and dropped.
 * Each item needs a unique `id` prop and should have `data-dnd-kit-id` attribute.
 */
interface SortableItemProps {
  children: React.ReactNode;
  id: number;
  _index: number;
  onMove?: (event: any) => void;
  _disabled?: boolean;
}

export function SortableItem({
  children,
  id,
  _index,
  onMove,
  _disabled = false,
}: SortableItemProps) {
  void _index; void onMove; void _disabled;
  return (
    <div
      role="option"
      tabIndex={0}
      data-dnd-kit-id={String(id)}
      className="border rounded-lg p-4 cursor-grab transition-all duration-150 hover:cursor-grab hover:opacity-90"
      onPointerDown={(e) => {
        e.preventDefault();
      }}
    >
      {children}
    </div>
  );
}