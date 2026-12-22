import { useRef } from 'react';

/**
 * Formula builder for calculated columns and the Advanced Formula
 * overall grade (E11/E12) — replaces the old window.prompt flow.
 *
 * References are ratios (0–1): pick an item or category to insert
 * `[Name]`, or a function to insert `AVG(`, `MIN(`, `MAX(`, `SUM(`.
 * The server validates references on save and rejects unknown names.
 */
export function FormulaBuilder({
  value,
  onChange,
  items,
  categories,
  label = 'Formula',
  hint,
}: {
  value: string;
  onChange: (next: string) => void;
  items: Array<{ id: number; name: string }>;
  categories: Array<{ id: number; name: string }>;
  label?: string;
  hint?: string;
}) {
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const insert = (text: string) => {
    const el = textareaRef.current;
    if (!el) {
      onChange(value + text);
      return;
    }
    const start = el.selectionStart ?? value.length;
    const end = el.selectionEnd ?? value.length;
    const next = value.slice(0, start) + text + value.slice(end);
    onChange(next);
    requestAnimationFrame(() => {
      el.focus();
      const pos = start + text.length;
      el.setSelectionRange(pos, pos);
    });
  };

  const chip =
    'px-2 py-0.5 text-xs rounded-full border border-neutral-300 bg-white ' +
    'text-neutral-700 hover:bg-primary-50 hover:border-primary-300 transition-colors';

  return (
    <div className="space-y-2">
      <label className="block">
        <span className="text-sm font-medium text-neutral-700">{label}</span>
        <textarea
          ref={textareaRef}
          className="input mt-1 font-mono text-sm"
          rows={2}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder="[Midterm] * 0.4 + [Final] * 0.6"
          aria-label={label}
        />
      </label>
      <p className="text-xs text-neutral-500">
        {hint ??
          'Each [reference] is a ratio (0–1). Unknown references are rejected on save.'}
      </p>
      {items.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-xs font-medium text-neutral-500">Items:</span>
          {items.map((item) => (
            <button
              key={`item-${item.id}`}
              type="button"
              className={chip}
              onClick={() => insert(`[${item.name}]`)}
            >
              {item.name}
            </button>
          ))}
        </div>
      )}
      {categories.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-xs font-medium text-neutral-500">Categories:</span>
          {categories.map((category) => (
            <button
              key={`cat-${category.id}`}
              type="button"
              className={chip}
              onClick={() => insert(`[${category.name}]`)}
            >
              {category.name}
            </button>
          ))}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-xs font-medium text-neutral-500">Functions:</span>
        {['AVG', 'MIN', 'MAX', 'SUM'].map((fn) => (
          <button
            key={fn}
            type="button"
            className={chip}
            onClick={() => insert(`${fn}(`)}
          >
            {fn}(
          </button>
        ))}
        {[' + ', ' - ', ' * ', ' / ', '(', ')', ', '].map((op) => (
          <button
            key={op}
            type="button"
            className={chip}
            onClick={() => insert(op)}
          >
            {op.trim() || ','}
          </button>
        ))}
      </div>
    </div>
  );
}
