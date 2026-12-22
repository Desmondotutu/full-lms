import apiClient from './client';
import type { PaginatedResponse } from './pagination';

/** P2 document experience: Ultra Documents, Knowledge Checks, LOR, Collection. */

export type BlockType =
  | 'text'
  | 'html'
  | 'knowledge-check'
  | 'file-upload'
  | 'cloud-upload'
  | 'image'
  | 'divider'
  | 'link';

export interface KCQuestion {
  id: string;
  type: 'mcq' | 'true_false';
  prompt: string;
  options: string[];
  /** Present only for course staff (authoring) — stripped for learners. */
  correct_index?: number;
  explanation?: string;
}

export interface DocumentBlock {
  id?: number | null;
  block_type: BlockType;
  order?: number;
  content_json: {
    html?: string;
    url?: string;
    file_url?: string;
    image_url?: string;
    alt?: string;
    label?: string;
    questions?: KCQuestion[];
    [key: string]: unknown;
  };
}

export interface KCAnswerResult {
  attempt_id: number;
  score: number;
  total: number;
  completed: boolean;
  attempts: number;
  results: Array<{
    question_id: string;
    selected_index: number | null;
    correct: boolean;
    correct_index: number;
    explanation: string;
  }>;
}

export const documentsApi = {
  create(data: {
    module_id: number;
    title: string;
    blocks: DocumentBlock[];
    is_published?: boolean;
  }) {
    return apiClient.post('/documents/', data);
  },
  update(
    itemId: number,
    data: { title?: string; blocks?: DocumentBlock[]; is_published?: boolean },
  ) {
    return apiClient.put(`/documents/${itemId}/`, data);
  },
};

export const knowledgeCheckApi = {
  answer(blockId: number, answers: Record<string, number>) {
    return apiClient.post<KCAnswerResult>(
      `/knowledge-checks/${blockId}/answer/`,
      { answers },
    );
  },
  itemStatus(itemId: number) {
    return apiClient.get<{
      content_item: number;
      blocks: Record<
        string,
        {
          attempts: number;
          completed: boolean;
          last_score: number | null;
          last_total: number | null;
        }
      >;
    }>(`/knowledge-checks/item/${itemId}/status/`);
  },
  stats(blockId: number) {
    return apiClient.get<{
      block: number;
      attempts: number;
      students_attempted: number;
      students_completed: number;
    }>(`/knowledge-checks/${blockId}/stats/`);
  },
};

export interface LearningObject {
  id: number;
  title: string;
  description: string;
  body: string;
  blocks: DocumentBlock[];
  external_url: string;
  file: string | null;
  file_url: string;
  version: number;
  owner: number;
  owner_name: string;
  is_owner: boolean;
  tags: string[];
  visibility: 'private' | 'institution' | 'public';
  created_at: string;
  updated_at: string;
}

export const learningObjectsApi = {
  list(params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<LearningObject>>(
      '/learning-objects/',
      { params },
    );
  },
  create(data: Partial<LearningObject>) {
    return apiClient.post<LearningObject>('/learning-objects/', data);
  },
  update(id: number, data: Partial<LearningObject>) {
    return apiClient.patch<LearningObject>(`/learning-objects/${id}/`, data);
  },
  delete(id: number) {
    return apiClient.delete(`/learning-objects/${id}/`);
  },
  insert(id: number, moduleId: number, mode: 'copy' | 'link') {
    return apiClient.post(`/learning-objects/${id}/insert/`, {
      module_id: moduleId,
      mode,
    });
  },
};

export interface CollectionFile {
  id: number;
  course: number;
  file: string;
  file_url: string;
  original_name: string;
  folder: string;
  tags: string[];
  size_bytes: number;
  uploaded_by_name: string;
  created_at: string;
}

export const contentCollectionApi = {
  list(courseId: number, params?: Record<string, string>) {
    return apiClient.get<PaginatedResponse<CollectionFile>>(
      '/content-collection/',
      { params: { course_id: String(courseId), ...params } },
    );
  },
  folders(courseId: number) {
    return apiClient.get<{ folders: string[] }>('/content-collection/folders/', {
      params: { course_id: String(courseId) },
    });
  },
  upload(courseId: number, file: File, folder: string, tags: string) {
    const form = new FormData();
    form.append('course', String(courseId));
    form.append('file', file);
    form.append('folder', folder);
    form.append('tags', tags);
    return apiClient.post<CollectionFile>('/content-collection/', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  },
  delete(id: number) {
    return apiClient.delete(`/content-collection/${id}/`);
  },
  insert(id: number, moduleId: number) {
    return apiClient.post(`/content-collection/${id}/insert/`, {
      module_id: moduleId,
    });
  },
};

export const contentItemMoveApi = {
  move(itemId: number, moduleId: number, order?: number) {
    return apiClient.post(`/content-items/${itemId}/move/`, {
      module_id: moduleId,
      ...(order !== undefined ? { order } : {}),
    });
  },
};
