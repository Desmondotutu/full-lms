import { useEffect, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { EditorContent, useEditor } from '@tiptap/react';
import StarterKit from '@tiptap/starter-kit';
import { Modal } from '@/components/Modal';
import {
  contentCollectionApi,
  documentsApi,
  type BlockType,
  type DocumentBlock,
  type KCQuestion,
} from '@/api/documents';

/**
 * Ultra Document authoring (C1/C2/C14): block editor wired into course
 * content. Text blocks use tiptap (rich text → HTML, sanitised server-side
 * on save and with DOMPurify on render); file/image blocks upload through
 * the course Content Collection; knowledge-check blocks author MCQ /
 * true-false questions inline.
 */

interface EditableBlock {
  key: string;
  block_type: BlockType;
  content_json: DocumentBlock['content_json'];
}

let blockSeq = 0;
const newKey = () => `block-${Date.now()}-${blockSeq++}`;

function toEditable(blocks: DocumentBlock[] | undefined): EditableBlock[] {
  if (!blocks?.length) {
    return [{ key: newKey(), block_type: 'text', content_json: { html: '' } }];
  }
  return [...blocks]
    .sort((a, b) => (a.order ?? 0) - (b.order ?? 0))
    .map((b) => ({
      key: newKey(),
      block_type: b.block_type,
      content_json: JSON.parse(JSON.stringify(b.content_json ?? {})),
    }));
}

const ADDABLE: Array<{ type: BlockType; label: string }> = [
  { type: 'text', label: 'Text (rich text)' },
  { type: 'knowledge-check', label: 'Knowledge Check' },
  { type: 'file-upload', label: 'File' },
  { type: 'link', label: 'Link' },
  { type: 'image', label: 'Image' },
  { type: 'divider', label: 'Divider' },
  { type: 'html', label: 'HTML' },
];

export function DocumentEditor({
  open,
  onClose,
  courseId,
  moduleId,
  item,
}: {
  open: boolean;
  onClose: () => void;
  courseId: number;
  moduleId: number;
  /** Existing document item to edit; omit to create in `moduleId`. */
  item?: { id: number; title: string; blocks?: DocumentBlock[] } | null;
}) {
  const [title, setTitle] = useState('');
  const [blocks, setBlocks] = useState<EditableBlock[]>([]);
  const [addOpen, setAddOpen] = useState(false);
  const queryClient = useQueryClient();

  useEffect(() => {
    if (open) {
      setTitle(item?.title ?? '');
      setBlocks(toEditable(item?.blocks));
      setAddOpen(false);
    }
  }, [open, item]);

  const save = useMutation({
    mutationFn: () => {
      const payload: DocumentBlock[] = blocks.map((b, i) => ({
        block_type: b.block_type,
        order: i,
        content_json: b.content_json,
      }));
      return item
        ? documentsApi.update(item.id, { title, blocks: payload })
        : documentsApi.create({ module_id: moduleId, title, blocks: payload });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['content-items'] });
      queryClient.invalidateQueries({ queryKey: ['modules'] });
      queryClient.invalidateQueries({ queryKey: ['content-item-detail'] });
      onClose();
    },
    meta: { toast: { success: item ? 'Document saved.' : 'Document created.' } },
  });

  const patch = (key: string, content_json: EditableBlock['content_json']) =>
    setBlocks((bs) =>
      bs.map((b) => (b.key === key ? { ...b, content_json } : b)),
    );
  const move = (index: number, dir: -1 | 1) =>
    setBlocks((bs) => {
      const next = [...bs];
      const target = index + dir;
      if (target < 0 || target >= next.length) return bs;
      [next[index], next[target]] = [next[target], next[index]];
      return next;
    });
  const addBlock = (type: BlockType) => {
    const content_json: EditableBlock['content_json'] =
      type === 'knowledge-check'
        ? {
            questions: [
              {
                id: 'q1',
                type: 'mcq',
                prompt: '',
                options: ['', ''],
                correct_index: 0,
              } as KCQuestion,
            ],
          }
        : type === 'text' || type === 'html'
          ? { html: '' }
          : {};
    setBlocks((bs) => [...bs, { key: newKey(), block_type: type, content_json }]);
    setAddOpen(false);
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={item ? 'Edit Document' : 'Create Document'}
      wide
    >
      <div className="space-y-4 max-h-[75vh] overflow-y-auto pr-1">
        <label className="block">
          <span className="text-sm font-medium text-neutral-700">Title *</span>
          <input
            className="input mt-1"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Document title"
          />
        </label>

        {blocks.map((block, index) => (
          <div
            key={block.key}
            className="border border-neutral-200 rounded-lg p-3 bg-white"
          >
            <div className="flex items-center justify-between mb-2">
              <span className="text-xs font-semibold uppercase tracking-wide text-neutral-500">
                {ADDABLE.find((a) => a.type === block.block_type)?.label ??
                  block.block_type}
              </span>
              <div className="flex gap-1">
                <button
                  type="button"
                  aria-label="Move block up"
                  disabled={index === 0}
                  onClick={() => move(index, -1)}
                  className="px-1.5 text-neutral-500 hover:text-neutral-800 disabled:opacity-30"
                >
                  ↑
                </button>
                <button
                  type="button"
                  aria-label="Move block down"
                  disabled={index === blocks.length - 1}
                  onClick={() => move(index, 1)}
                  className="px-1.5 text-neutral-500 hover:text-neutral-800 disabled:opacity-30"
                >
                  ↓
                </button>
                <button
                  type="button"
                  aria-label="Delete block"
                  onClick={() =>
                    setBlocks((bs) => bs.filter((b) => b.key !== block.key))
                  }
                  className="px-1.5 text-red-500 hover:text-red-700"
                >
                  ×
                </button>
              </div>
            </div>
            <BlockFields
              block={block}
              courseId={courseId}
              onChange={(content) => patch(block.key, content)}
            />
          </div>
        ))}

        <div className="relative">
          <button
            type="button"
            onClick={() => setAddOpen((v) => !v)}
            aria-expanded={addOpen}
            className="px-3 py-1.5 text-sm border border-neutral-300 rounded-md hover:bg-neutral-50"
          >
            + Add block
          </button>
          {addOpen && (
            <div className="absolute left-0 bottom-full mb-1 w-56 bg-white border border-neutral-200 rounded-lg shadow-lg py-1 z-10">
              {ADDABLE.map((entry) => (
                <button
                  key={entry.type}
                  type="button"
                  onClick={() => addBlock(entry.type)}
                  className="w-full text-left px-3 py-2 text-sm hover:bg-neutral-50"
                >
                  {entry.label}
                </button>
              ))}
            </div>
          )}
        </div>

        {save.isError && (
          <p className="text-sm text-red-600" role="alert">
            {String(
              (save.error as { response?: { data?: { detail?: string } } })
                ?.response?.data?.detail ?? 'Failed to save document.',
            )}
          </p>
        )}
        <div className="flex items-center justify-end gap-3 pt-3 border-t border-neutral-200">
          <button
            type="button"
            onClick={onClose}
            className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={() => save.mutate()}
            disabled={!title.trim() || save.isPending}
            className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md disabled:opacity-50"
          >
            {save.isPending ? 'Saving…' : item ? 'Save document' : 'Create document'}
          </button>
        </div>
      </div>
    </Modal>
  );
}

function BlockFields({
  block,
  courseId,
  onChange,
}: {
  block: EditableBlock;
  courseId: number;
  onChange: (content: EditableBlock['content_json']) => void;
}) {
  const content = block.content_json;
  switch (block.block_type) {
    case 'text':
      return (
        <RichTextField
          html={content.html ?? ''}
          onChange={(html) => onChange({ ...content, html })}
        />
      );
    case 'html':
      return (
        <textarea
          className="input font-mono text-sm"
          rows={4}
          value={content.html ?? ''}
          onChange={(e) => onChange({ ...content, html: e.target.value })}
          placeholder="<p>HTML (sanitised on save)…</p>"
        />
      );
    case 'divider':
      return <hr className="border-dashed border-neutral-300" />;
    case 'link':
      return (
        <div className="grid grid-cols-2 gap-2">
          <input
            className="input"
            placeholder="https://…"
            value={content.url ?? ''}
            onChange={(e) => onChange({ ...content, url: e.target.value })}
          />
          <input
            className="input"
            placeholder="Link label"
            value={content.label ?? ''}
            onChange={(e) => onChange({ ...content, label: e.target.value })}
          />
        </div>
      );
    case 'image':
    case 'file-upload':
    case 'cloud-upload':
      return (
        <FileBlockFields
          block={block}
          courseId={courseId}
          onChange={onChange}
        />
      );
    case 'knowledge-check':
      return <KnowledgeCheckFields block={block} onChange={onChange} />;
    default:
      return null;
  }
}

function RichTextField({
  html,
  onChange,
}: {
  html: string;
  onChange: (html: string) => void;
}) {
  const editor = useEditor({
    extensions: [StarterKit],
    content: html,
    onUpdate: ({ editor: ed }) => onChange(ed.getHTML()),
  });
  const btn =
    'px-2 py-1 text-xs rounded border border-neutral-200 hover:bg-neutral-50 aria-pressed:bg-primary-100';
  return (
    <div>
      <div className="flex flex-wrap gap-1 mb-1.5" role="toolbar" aria-label="Formatting">
        <button type="button" className={btn} aria-pressed={editor?.isActive('bold')}
          onClick={() => editor?.chain().focus().toggleBold().run()}><strong>B</strong></button>
        <button type="button" className={btn} aria-pressed={editor?.isActive('italic')}
          onClick={() => editor?.chain().focus().toggleItalic().run()}><em>I</em></button>
        <button type="button" className={btn} aria-pressed={editor?.isActive('heading', { level: 2 })}
          onClick={() => editor?.chain().focus().toggleHeading({ level: 2 }).run()}>H2</button>
        <button type="button" className={btn} aria-pressed={editor?.isActive('heading', { level: 3 })}
          onClick={() => editor?.chain().focus().toggleHeading({ level: 3 }).run()}>H3</button>
        <button type="button" className={btn} aria-pressed={editor?.isActive('bulletList')}
          onClick={() => editor?.chain().focus().toggleBulletList().run()}>• List</button>
        <button type="button" className={btn} aria-pressed={editor?.isActive('orderedList')}
          onClick={() => editor?.chain().focus().toggleOrderedList().run()}>1. List</button>
        <button type="button" className={btn} aria-pressed={editor?.isActive('blockquote')}
          onClick={() => editor?.chain().focus().toggleBlockquote().run()}>Quote</button>
        <button type="button" className={btn}
          onClick={() => {
            const url = window.prompt('Link URL');
            if (url) editor?.chain().focus().setLink({ href: url }).run();
          }}>Link</button>
      </div>
      <EditorContent
        editor={editor}
        className="input min-h-24 prose prose-sm max-w-none [&_.tiptap]:outline-none"
      />
    </div>
  );
}

function FileBlockFields({
  block,
  courseId,
  onChange,
}: {
  block: EditableBlock;
  courseId: number;
  onChange: (content: EditableBlock['content_json']) => void;
}) {
  const content = block.content_json;
  const isImage = block.block_type === 'image';
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState('');
  const url = isImage ? content.image_url ?? content.url ?? '' : content.file_url ?? content.url ?? '';

  const upload = async (file: File) => {
    setUploading(true);
    setError('');
    try {
      const res = await contentCollectionApi.upload(courseId, file, 'Documents', '');
      onChange(
        isImage
          ? { ...content, image_url: res.data.file_url, label: file.name }
          : { ...content, file_url: res.data.file_url, label: file.name },
      );
    } catch {
      setError('Upload failed.');
    } finally {
      setUploading(false);
    }
  };

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <input
          type="file"
          accept={isImage ? 'image/*' : undefined}
          aria-label={isImage ? 'Upload image' : 'Upload file'}
          className="text-sm text-neutral-600"
          onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])}
        />
        {uploading && <span className="text-xs text-neutral-500">Uploading…</span>}
        {url && <span className="text-xs text-green-700 truncate max-w-xs">{content.label || url}</span>}
      </div>
      <input
        className="input"
        placeholder={isImage ? '…or paste an image URL' : '…or paste a file URL'}
        value={url}
        onChange={(e) =>
          onChange(
            isImage
              ? { ...content, image_url: e.target.value }
              : { ...content, file_url: e.target.value },
          )
        }
      />
      {isImage ? (
        <input
          className="input"
          placeholder="Alt text"
          value={content.alt ?? ''}
          onChange={(e) => onChange({ ...content, alt: e.target.value })}
        />
      ) : (
        <input
          className="input"
          placeholder="Label shown to learners"
          value={content.label ?? ''}
          onChange={(e) => onChange({ ...content, label: e.target.value })}
        />
      )}
      {error && <p className="text-sm text-red-600" role="alert">{error}</p>}
    </div>
  );
}

function KnowledgeCheckFields({
  block,
  onChange,
}: {
  block: EditableBlock;
  onChange: (content: EditableBlock['content_json']) => void;
}) {
  const questions: KCQuestion[] = block.content_json.questions ?? [];
  const setQuestions = (next: KCQuestion[]) =>
    onChange({ ...block.content_json, questions: next });
  const patchQ = (index: number, patch: Partial<KCQuestion>) =>
    setQuestions(questions.map((q, i) => (i === index ? { ...q, ...patch } : q)));

  return (
    <div className="space-y-3">
      {questions.map((question, qi) => (
        <div key={question.id} className="border border-neutral-100 rounded-md p-3 space-y-2">
          <div className="flex items-center gap-2">
            <span className="text-xs font-medium text-neutral-500">
              Question {qi + 1}
            </span>
            <select
              className="input w-auto text-xs py-1"
              value={question.type}
              aria-label={`Question ${qi + 1} type`}
              onChange={(e) => {
                const type = e.target.value as KCQuestion['type'];
                patchQ(qi, {
                  type,
                  options: type === 'true_false' ? ['True', 'False'] : ['', ''],
                  correct_index: 0,
                });
              }}
            >
              <option value="mcq">Multiple choice</option>
              <option value="true_false">True / False</option>
            </select>
            {questions.length > 1 && (
              <button
                type="button"
                className="ml-auto text-xs text-red-500 hover:text-red-700"
                onClick={() => setQuestions(questions.filter((_, i) => i !== qi))}
              >
                Remove question
              </button>
            )}
          </div>
          <input
            className="input"
            placeholder="Question prompt"
            value={question.prompt}
            onChange={(e) => patchQ(qi, { prompt: e.target.value })}
          />
          <div className="space-y-1.5">
            {question.options.map((option, oi) => (
              <label key={oi} className="flex items-center gap-2">
                <input
                  type="radio"
                  name={`${block.key}-${question.id}-correct`}
                  checked={question.correct_index === oi}
                  onChange={() => patchQ(qi, { correct_index: oi })}
                  aria-label={`Mark option ${oi + 1} correct`}
                />
                <input
                  className="input flex-1"
                  placeholder={`Option ${oi + 1}`}
                  value={option}
                  disabled={question.type === 'true_false'}
                  onChange={(e) =>
                    patchQ(qi, {
                      options: question.options.map((o, i) =>
                        i === oi ? e.target.value : o,
                      ),
                    })
                  }
                />
                {question.type === 'mcq' && question.options.length > 2 && (
                  <button
                    type="button"
                    className="text-red-500 text-xs"
                    aria-label={`Remove option ${oi + 1}`}
                    onClick={() =>
                      patchQ(qi, {
                        options: question.options.filter((_, i) => i !== oi),
                        correct_index: 0,
                      })
                    }
                  >
                    ×
                  </button>
                )}
              </label>
            ))}
          </div>
          <p className="text-xs text-neutral-500">
            Select the radio beside the correct answer.
          </p>
          {question.type === 'mcq' && (
            <button
              type="button"
              className="text-xs text-primary-600 hover:text-primary-700"
              onClick={() => patchQ(qi, { options: [...question.options, ''] })}
            >
              + Add option
            </button>
          )}
          <input
            className="input"
            placeholder="Explanation shown after answering (optional)"
            value={question.explanation ?? ''}
            onChange={(e) => patchQ(qi, { explanation: e.target.value })}
          />
        </div>
      ))}
      <button
        type="button"
        className="text-sm text-primary-600 hover:text-primary-700"
        onClick={() =>
          setQuestions([
            ...questions,
            {
              id: `q${questions.length + 1}-${Date.now()}`,
              type: 'mcq',
              prompt: '',
              options: ['', ''],
              correct_index: 0,
            },
          ])
        }
      >
        + Add question
      </button>
    </div>
  );
}

export default DocumentEditor;
