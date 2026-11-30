import apiClient from './client';

export interface Goal {
  id: number;
  code: string;
  statement: string;
  area: string;
  target_score: number;
}

export interface GoalCoverageItem {
  goal_id: number;
  code: string;
  statement: string;
  area: string;
  aligned_items: number[];
  aligned_count: number;
  coverage_proportion: number;
}

export interface GoalPerformanceItem {
  goal_id: number;
  code: string;
  statement: string;
  area: string;
  aligned_components: number[];
  average_score: number | null;
  target_score: number;
  met: boolean;
}

export const goalsApi = {
  listSets() {
    return apiClient.get<Array<{ id: number; name: string; description: string }>>('/goal-sets/');
  },
  createSet(name: string, description = '') {
    return apiClient.post('/goal-sets/', { name, description });
  },
  goalsOfSet(setId: number) {
    return apiClient.get<Goal[]>(`/goal-sets/${setId}/goals/`);
  },
  addGoal(setId: number, data: Partial<Goal>) {
    return apiClient.post(`/goal-sets/${setId}/goals/`, data);
  },
  alignContent(goalId: number, contentItemId: number) {
    return apiClient.post('/goal-alignments/content/', { goal_id: goalId, content_item_id: contentItemId });
  },
  alignAssessment(goalId: number, componentId: number) {
    return apiClient.post('/goal-alignments/assessment/', { goal_id: goalId, component_id: componentId });
  },
  coverage(courseId: number) {
    return apiClient.get<{ course_id: number; goals: GoalCoverageItem[] }>('/goals/coverage/', {
      params: { course_id: courseId },
    });
  },
  performance(courseId: number) {
    return apiClient.get<{ course_id: number; goals: GoalPerformanceItem[] }>('/goals/performance/', {
      params: { course_id: courseId },
    });
  },
};
