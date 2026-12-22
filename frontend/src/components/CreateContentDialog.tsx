import { useEffect } from 'react'

interface CreateContentDialogProps {
  isOpen: boolean
  onClose: () => void
  context: 'course' | 'module'
  onContentTypeSelect?: (type: ContentType) => void
}

type ContentType =
  | 'learning-module'
  | 'folder'
  | 'document'
  | 'link'
  | 'file'
  | 'image'
  | 'audio'
  | 'video'
  | 'text'
  | 'assessment'
  | 'lti-connection'
  | 'scorm-package'
  | 'ai-conversation'

interface ContentTypeItem {
  id: ContentType
  name: string
  icon: string
  category: 'course-content' | 'assessment' | 'participation'
}

const COURSE_CONTENT_TYPES: ContentTypeItem[] = [
  { id: 'learning-module', name: 'Learning module', icon: '📚', category: 'course-content' },
  { id: 'folder', name: 'Folder', icon: '📁', category: 'course-content' },
  { id: 'document', name: 'Document', icon: '📄', category: 'course-content' },
  { id: 'link', name: 'Link', icon: '🔗', category: 'course-content' },
  { id: 'file', name: 'File', icon: '📎', category: 'course-content' },
  { id: 'image', name: 'Image', icon: '🖼️', category: 'course-content' },
  { id: 'audio', name: 'Audio', icon: '🎵', category: 'course-content' },
  { id: 'video', name: 'Video', icon: '🎥', category: 'course-content' },
  { id: 'text', name: 'Text', icon: '📝', category: 'course-content' },
  { id: 'lti-connection', name: 'Teaching tools with LTI connection', icon: '🔌', category: 'course-content' },
  { id: 'scorm-package', name: 'SCORM package', icon: '📦', category: 'course-content' },
]

const ASSESSMENT_TYPES: ContentTypeItem[] = [
  { id: 'assessment', name: 'Assessment', icon: '✅', category: 'assessment' },
]

const PARTICIPATION_TYPES: ContentTypeItem[] = [
  { id: 'link', name: 'Discussion', icon: '💬', category: 'participation' },
  { id: 'ai-conversation', name: 'AI Conversation', icon: '🤖', category: 'participation' },
]

function CreateContentDialog({ isOpen, onClose, context, onContentTypeSelect }: CreateContentDialogProps) {
  useEffect(() => {
    const handleEscape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }

    if (isOpen) {
      document.addEventListener('keydown', handleEscape)
      document.body.style.overflow = 'hidden'
    }

    return () => {
      document.removeEventListener('keydown', handleEscape)
      document.body.style.overflow = 'unset'
    }
  }, [isOpen, onClose])

  if (!isOpen) return null

  const handleBackdropClick = (e: React.MouseEvent) => {
    if (e.target === e.currentTarget) {
      onClose()
    }
  }

  const handleTypeSelect = (type: ContentTypeItem) => {
    onContentTypeSelect?.(type.id)
    onClose()
  }

  const renderTypeButton = (type: ContentTypeItem) => (
    <button
      key={type.id}
      onClick={() => handleTypeSelect(type)}
      className="flex items-center space-x-3 px-4 py-3 hover:bg-gray-50 rounded w-full text-left transition"
    >
      <span className="text-xl">{type.icon}</span>
      <span className="text-gray-900 text-sm">{type.name}</span>
    </button>
  )

  return (
    <div
      onClick={handleBackdropClick}
      className="fixed inset-0 bg-black bg-opacity-50 flex items-center justify-center z-50"
    >
      <div className="bg-white rounded-lg shadow-xl max-w-2xl w-full mx-4 max-h-[90vh] overflow-y-auto">
        <div className="px-6 py-4 border-b border-gray-200 flex justify-between items-center">
          <h2 className="text-lg font-semibold text-gray-900">Create</h2>
          <button
            onClick={onClose}
            className="text-gray-500 hover:text-gray-700"
          >
            <svg className="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>

        <div className="p-6">
          {context === 'course' && (
            <>
              <div className="mb-6">
                <h3 className="text-sm font-semibold text-gray-600 uppercase tracking-wide mb-3">
                  Course Content Items
                </h3>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                  {COURSE_CONTENT_TYPES.map(renderTypeButton)}
                </div>
              </div>

              <div className="mb-6">
                <h3 className="text-sm font-semibold text-gray-600 uppercase tracking-wide mb-3">
                  Assessment
                </h3>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                  {ASSESSMENT_TYPES.map(renderTypeButton)}
                </div>
              </div>

              <div>
                <h3 className="text-sm font-semibold text-gray-600 uppercase tracking-wide mb-3">
                  Participation and Engagement
                </h3>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                  {PARTICIPATION_TYPES.map(renderTypeButton)}
                </div>
              </div>
            </>
          )}

          {context === 'module' && (
            <div className="space-y-2">
              <button
                onClick={() => handleTypeSelect({ id: 'folder', name: 'Folder', icon: '📁', category: 'course-content' })}
                className="w-full text-left px-4 py-3 hover:bg-gray-50 rounded flex items-center space-x-3"
              >
                <span className="text-xl">📁</span>
                <span className="text-gray-900">Folder</span>
              </button>
              <button
                onClick={() => handleTypeSelect({ id: 'document', name: 'Document', icon: '📄', category: 'course-content' })}
                className="w-full text-left px-4 py-3 hover:bg-gray-50 rounded flex items-center space-x-3"
              >
                <span className="text-xl">📄</span>
                <span className="text-gray-900">Document</span>
              </button>
              <button
                onClick={() => handleTypeSelect({ id: 'link', name: 'Link', icon: '🔗', category: 'course-content' })}
                className="w-full text-left px-4 py-3 hover:bg-gray-50 rounded flex items-center space-x-3"
              >
                <span className="text-xl">🔗</span>
                <span className="text-gray-900">Link</span>
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

export default CreateContentDialog
