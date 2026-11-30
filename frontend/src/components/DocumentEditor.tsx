import { useState } from 'react'

interface DocumentEditorProps {
  documentId: number
  title: string
  onClose: () => void
  onSave?: (blocks: ContentBlock[]) => void
}

type BlockType = 'text' | 'html' | 'knowledge-check' | 'file-upload' | 'cloud-upload' | 'image' | 'divider' | 'convert-file'

interface ContentBlock {
  id: string
  type: BlockType
  content?: string
  settings?: Record<string, unknown>
}

function DocumentEditor({ documentId, title, onClose, onSave }: DocumentEditorProps) {
  void documentId;
  const [blocks, setBlocks] = useState<ContentBlock[]>([
    { id: `block-${Date.now()}`, type: 'text', content: '' },
  ])

  const addBlock = (type: BlockType) => {
    const newBlock: ContentBlock = {
      id: `block-${Date.now()}-${Math.random().toString(36).substr(2, 9)}`,
      type,
      content: type === 'text' || type === 'html' ? '' : undefined,
    }
    setBlocks([...blocks, newBlock])
  }

  const updateBlockContent = (blockId: string, content: string) => {
    setBlocks(blocks.map((block) =>
      block.id === blockId ? { ...block, content } : block
    ))
  }

  const updateBlockSettings = (blockId: string, settings: Record<string, unknown>) => {
    setBlocks(blocks.map((block) =>
      block.id === blockId ? { ...block, settings: { ...block.settings, ...settings } } : block
    ))
  }
  void updateBlockSettings;

  const deleteBlock = (blockId: string) => {
    setBlocks(blocks.filter((block) => block.id !== blockId))
  }

  const moveBlock = (blockId: string, direction: -1 | 1) => {
    const index = blocks.findIndex((block) => block.id === blockId)
    const newIndex = index + direction
    if (newIndex < 0 || newIndex >= blocks.length) return

    const newBlocks = [...blocks]
    const [movedBlock] = newBlocks.splice(index, 1)
    newBlocks.splice(newIndex, 0, movedBlock)
    setBlocks(newBlocks)
  }

  const handleSave = () => {
    onSave?.(blocks)
    onClose()
  }

  const renderBlock = (block: ContentBlock, index: number) => {
    switch (block.type) {
      case 'text':
        return (
          <div key={block.id} className="border border-gray-200 rounded-lg p-4 bg-white">
            <div className="flex justify-between items-center mb-2">
              <span className="text-sm font-medium text-gray-600">Text Editor</span>
              <div className="flex space-x-1">
                <button
                  onClick={() => moveBlock(block.id, -1)}
                  disabled={index === 0}
                  className="p-1 text-gray-500 hover:text-gray-700 disabled:opacity-30"
                >
                  ↑
                </button>
                <button
                  onClick={() => moveBlock(block.id, 1)}
                  disabled={index === blocks.length - 1}
                  className="p-1 text-gray-500 hover:text-gray-700 disabled:opacity-30"
                >
                  ↓
                </button>
                <button
                  onClick={() => deleteBlock(block.id)}
                  className="p-1 text-red-500 hover:text-red-700"
                >
                  ×
                </button>
              </div>
            </div>
            <textarea
              value={block.content || ''}
              onChange={(e) => updateBlockContent(block.id, e.target.value)}
              className="w-full h-32 p-2 border border-gray-300 rounded focus:outline-none focus:ring-2 focus:ring-primary-500"
              placeholder="Enter text content..."
            />
          </div>
        )
      case 'html':
        return (
          <div key={block.id} className="border border-gray-200 rounded-lg p-4 bg-white">
            <div className="flex justify-between items-center mb-2">
              <span className="text-sm font-medium text-gray-600">HTML</span>
              <div className="flex space-x-1">
                <button
                  onClick={() => moveBlock(block.id, -1)}
                  disabled={index === 0}
                  className="p-1 text-gray-500 hover:text-gray-700 disabled:opacity-30"
                >
                  ↑
                </button>
                <button
                  onClick={() => moveBlock(block.id, 1)}
                  disabled={index === blocks.length - 1}
                  className="p-1 text-gray-500 hover:text-gray-700 disabled:opacity-30"
                >
                  ↓
                </button>
                <button
                  onClick={() => deleteBlock(block.id)}
                  className="p-1 text-red-500 hover:text-red-700"
                >
                  ×
                </button>
              </div>
            </div>
            <textarea
              value={block.content || ''}
              onChange={(e) => updateBlockContent(block.id, e.target.value)}
              className="w-full h-32 p-2 border border-gray-300 rounded focus:outline-none focus:ring-2 focus:ring-primary-500 font-mono text-sm"
              placeholder="Enter HTML content..."
            />
          </div>
        )
      case 'knowledge-check':
        return (
          <div key={block.id} className="border border-gray-200 rounded-lg p-4 bg-white">
            <div className="flex justify-between items-center mb-2">
              <span className="text-sm font-medium text-gray-600">Knowledge Check</span>
              <div className="flex space-x-1">
                <button
                  onClick={() => moveBlock(block.id, -1)}
                  disabled={index === 0}
                  className="p-1 text-gray-500 hover:text-gray-700 disabled:opacity-30"
                >
                  ↑
                </button>
                <button
                  onClick={() => moveBlock(block.id, 1)}
                  disabled={index === blocks.length - 1}
                  className="p-1 text-gray-500 hover:text-gray-700 disabled:opacity-30"
                >
                  ↓
                </button>
                <button
                  onClick={() => deleteBlock(block.id)}
                  className="p-1 text-red-500 hover:text-red-700"
                >
                  ×
                </button>
              </div>
            </div>
            <div className="text-sm text-gray-500">Knowledge check block - configure quiz questions</div>
          </div>
        )
      case 'divider':
        return (
          <div key={block.id} className="border border-gray-200 rounded-lg p-4 bg-white">
            <div className="flex justify-between items-center mb-2">
              <span className="text-sm font-medium text-gray-600">Divider</span>
              <div className="flex space-x-1">
                <button
                  onClick={() => moveBlock(block.id, -1)}
                  disabled={index === 0}
                  className="p-1 text-gray-500 hover:text-gray-700 disabled:opacity-30"
                >
                  ↑
                </button>
                <button
                  onClick={() => moveBlock(block.id, 1)}
                  disabled={index === blocks.length - 1}
                  className="p-1 text-gray-500 hover:text-gray-700 disabled:opacity-30"
                >
                  ↓
                </button>
                <button
                  onClick={() => deleteBlock(block.id)}
                  className="p-1 text-red-500 hover:text-red-700"
                >
                  ×
                </button>
              </div>
            </div>
            <div className="border-t-2 border-dashed border-gray-300 py-4"></div>
          </div>
        )
      default:
        return (
          <div key={block.id} className="border border-gray-200 rounded-lg p-4 bg-white">
            <div className="flex justify-between items-center">
              <span className="text-sm text-gray-600 capitalize">{block.type} block</span>
              <button
                onClick={() => deleteBlock(block.id)}
                className="text-red-500"
              >
                ×
              </button>
            </div>
          </div>
        )
    }
  }

  return (
    <div className="fixed inset-0 bg-white z-50 flex flex-col">
      <div className="border-b border-gray-200 px-4 py-3 flex justify-between items-center bg-gray-50">
        <h2 className="text-lg font-semibold text-gray-900">{title}</h2>
        <div className="flex space-x-2">
          <button
            onClick={onClose}
            className="px-4 py-2 text-sm text-gray-700 border border-gray-300 rounded hover:bg-gray-100"
          >
            Cancel
          </button>
          <button
            onClick={handleSave}
            className="px-4 py-2 text-sm text-white bg-primary-600 rounded hover:bg-primary-700"
          >
            Save
          </button>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto p-6">
        <div className="flex items-center justify-between mb-4">
          <h3 className="text-sm font-semibold text-gray-600">Content Blocks</h3>
          <div className="relative">
            <details className="relative">
              <summary className="list-none px-4 py-2 text-sm text-gray-700 border border-gray-300 rounded hover:bg-gray-50 cursor-pointer">
                + Add Block
              </summary>
              <div className="absolute right-0 mt-1 w-48 bg-white border border-gray-200 rounded-lg shadow-lg z-10">
                <button onClick={() => addBlock('text')} className="w-full text-left px-4 py-2 hover:bg-gray-50 rounded text-sm">
                  Content (Text Editor)
                </button>
                <button onClick={() => addBlock('html')} className="w-full text-left px-4 py-2 hover:bg-gray-50 rounded text-sm">
                  HTML
                </button>
                <button onClick={() => addBlock('knowledge-check')} className="w-full text-left px-4 py-2 hover:bg-gray-50 rounded text-sm">
                  Knowledge check
                </button>
                <button onClick={() => addBlock('file-upload')} className="w-full text-left px-4 py-2 hover:bg-gray-50 rounded text-sm">
                  File upload
                </button>
                <button onClick={() => addBlock('cloud-upload')} className="w-full text-left px-4 py-2 hover:bg-gray-50 rounded text-sm">
                  Cloud upload
                </button>
                <button onClick={() => addBlock('image')} className="w-full text-left px-4 py-2 hover:bg-gray-50 rounded text-sm">
                  Image
                </button>
                <button onClick={() => addBlock('divider')} className="w-full text-left px-4 py-2 hover:bg-gray-50 rounded text-sm">
                  Divider
                </button>
                <button onClick={() => addBlock('convert-file')} className="w-full text-left px-4 py-2 hover:bg-gray-50 rounded text-sm">
                  Convert a file
                </button>
              </div>
            </details>
          </div>
        </div>

        <div className="space-y-4">
          {blocks.map((block, index) => renderBlock(block, index))}
        </div>
      </div>
    </div>
  )
}

export default DocumentEditor
