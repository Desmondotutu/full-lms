import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import {
  componentsApi, gradeRecordsApi, scoringApi,
} from '@/api/gradebook';
import { offeringsApi } from '@/api/courses';
import { Modal } from '@/components/Modal';
import { useAuth } from '@/hooks/useAuth';
import { unpackList } from '@/api/pagination';
import { TableSkeleton } from '@/components/Skeletons';
import type { GradeRecord } from '@/types/models';

type Tab = 'grid' | 'grades' | 'components';

export function Gradebook() {
  const { user } = useAuth();
  const [tab, setTab] = useState<Tab>('grid');
  const [selectedOfferingId, setSelectedOfferingId] = useState<string>('');

  const canGrade = user?.role === 'tenant_admin' || user?.role === 'instructor';

  const { data: offeringsResp } = useQuery({
    queryKey: ['offerings', user?.role],
    queryFn: async () => {
      const params: Record<string, string> = {};
      if (user?.role === 'instructor') params.instructor_id = String(user.id);
      const res = await offeringsApi.list(params);
      return res.data;
    },
    staleTime: 60_000,
  });
  const offerings = unpackList(offeringsResp);

  const { data: gridData, isLoading: gridLoading } = useQuery({
    queryKey: ['scoring-grid', selectedOfferingId],
    queryFn: async () => {
      const res = await scoringApi.grid(Number(selectedOfferingId));
      return res.data;
    },
    enabled: tab === 'grid' && !!selectedOfferingId,
  });

  const { data: gradeRecordsResp, isLoading: gradesLoading } = useQuery({
    queryKey: ['grade-records', selectedOfferingId],
    queryFn: async () => {
      const res = await gradeRecordsApi.list({ offering_id: selectedOfferingId });
      return res.data;
    },
    enabled: (tab === 'grades' || tab === 'components') && !!selectedOfferingId,
  });
  const gradeRecords = unpackList(gradeRecordsResp);

  const { data: componentsResp } = useQuery({
    queryKey: ['assessment-components', selectedOfferingId],
    queryFn: async () => {
      const res = await componentsApi.list({ offering_id: selectedOfferingId });
      return res.data;
    },
    enabled: tab === 'components' && !!selectedOfferingId,
  });
  const components = unpackList(componentsResp);

  return (
    <div>
      <div className="flex items-center justify-between mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">Gradebook</h1>
      </div>

      {/* Offering Selector */}
      <div className="mb-6 flex items-center gap-3">
        <label className="text-sm font-medium text-neutral-700">Offering:</label>
        <select
          className="input max-w-sm"
          value={selectedOfferingId}
          onChange={(e) => setSelectedOfferingId(e.target.value)}
        >
          <option value="">— Select offering —</option>
          {offerings?.map((off) => (
            <option key={off.id} value={off.id}>
              {off.course_code} — Section {off.section} ({off.term_name})
            </option>
          ))}
        </select>
      </div>

      {!selectedOfferingId ? (
        <div className="p-12 text-center text-neutral-500 bg-white rounded-lg border border-neutral-200">
          Select an offering to view or manage grades.
        </div>
      ) : (
        <>
          <div className="flex gap-0 border-b border-neutral-200 mb-6">
            {(['grid', 'grades', 'components'] as Tab[]).map((t) => (
              <button
                key={t}
                onClick={() => setTab(t)}
                className={`px-4 py-2.5 text-sm font-medium border-b-2 transition-colors capitalize ${
                  tab === t
                    ? 'border-primary-600 text-primary-700'
                    : 'border-transparent text-neutral-500 hover:text-neutral-700'
                }`}
              >
                {t === 'components' ? 'Assessment Components' : t}
              </button>
            ))}
          </div>

          {tab === 'grid' && (
            <ScoringGrid
              offeringId={Number(selectedOfferingId)}
              data={gridData}
              isLoading={gridLoading}
              canGrade={canGrade}
            />
          )}
          {tab === 'grades' && (
            <GradeRecordsList
              records={gradeRecords ?? []}
              isLoading={gradesLoading}
              canGrade={canGrade}
            />
          )}
          {tab === 'components' && (
            <ComponentsList
              offeringId={Number(selectedOfferingId)}
              components={components ?? []}
              canGrade={canGrade}
            />
          )}
        </>
      )}
    </div>
  );
}

// ── Scoring Grid ─────────────────────────────────────────────────

interface GridRow {
  id: number;
  name: string;
  staff_id: string;
  scores: Array<{
    component_id: number;
    score_id: number | null;
    earned_score: string | null;
    status: string;
  }>;
}

function ScoringGrid({
  offeringId,
  data,
  isLoading,
  canGrade,
}: {
  offeringId: number;
  data: any;
  isLoading: boolean;
  canGrade: boolean;
}) {
  const [editedScores, setEditedScores] = useState<Record<string, string>>({});
  const queryClient = useQueryClient();

  const saveMutation = useMutation({
    mutationFn: () => {
      const scores = Object.entries(editedScores)
        .filter(([, val]) => val !== '')
        .map(([key, val]) => {
          const [studentId, componentId] = key.split('_');
          return {
            student_id: Number(studentId),
            component_id: Number(componentId),
            earned_score: val,
          };
        });
      return scoringApi.bulkScores({ offering_id: offeringId, scores });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['scoring-grid'] });
      setEditedScores({});
    },
    meta: { toast: { success: 'Scores saved.' } },
  });

  if (isLoading) return <TableSkeleton rows={4} cols={5} />;
  if (!data) return null;

  const { components, students } = data as {
    components: Array<{ id: number; name: string; max_score: string; weight: string }>;
    students: GridRow[];
  };

  const cellKey = (studentId: number, componentId: number) => `${studentId}_${componentId}`;

  return (
    <div>
      {canGrade && Object.keys(editedScores).length > 0 && (
        <div className="mb-3 flex items-center gap-3">
          <span className="text-sm text-neutral-500">{Object.keys(editedScores).length} unsaved change(s)</span>
          <button
            onClick={() => saveMutation.mutate()}
            disabled={saveMutation.isPending}
            className="px-3 py-1.5 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors disabled:opacity-50"
          >
            {saveMutation.isPending ? 'Saving...' : 'Save All Scores'}
          </button>
          <button
            onClick={() => setEditedScores({})}
            className="px-3 py-1.5 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors"
          >
            Cancel
          </button>
          {saveMutation.isError && (
            <span className="text-sm text-red-600">Save failed. Try again.</span>
          )}
        </div>
      )}

      {components.length === 0 ? (
        <div className="p-8 text-center text-neutral-500 bg-white rounded-lg border border-neutral-200">
          No assessment components for this offering. Add components first.
        </div>
      ) : (
        <div className="bg-white rounded-lg border border-neutral-200 overflow-x-auto">
          <table className="w-full min-w-[600px]">
            <thead className="bg-neutral-50 border-b border-neutral-200">
              <tr>
                <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase sticky left-0 bg-neutral-50">
                  Student
                </th>
                {components.map((comp) => (
                  <th key={comp.id} className="text-center px-3 py-3 text-xs font-medium text-neutral-500 uppercase">
                    <div>{comp.name}</div>
                    <div className="text-[10px] text-neutral-500 font-normal">
                      Max: {comp.max_score} · Wt: {comp.weight}
                    </div>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-100">
              {students.map((student) => (
                <tr key={student.id} className="hover:bg-neutral-50 transition-colors">
                  <td className="px-4 py-3 text-sm text-neutral-900 sticky left-0 bg-white">
                    <div>{student.name}</div>
                    {student.staff_id && (
                      <div className="text-xs text-neutral-500">{student.staff_id}</div>
                    )}
                  </td>
                  {student.scores.map((score) => {
                    const key = cellKey(student.id, score.component_id);
                    const editedVal = editedScores[key];
                    const displayVal = editedVal !== undefined
                      ? editedVal
                      : score.earned_score ?? '';
                    const isEdited = editedVal !== undefined;

                    return (
                      <td key={score.component_id} className="px-1 py-3 text-center">
                        {canGrade ? (
                          <input
                            type="text"
                            className={`w-16 text-center text-sm border rounded px-1 py-1 ${
                              isEdited
                                ? 'border-primary-400 bg-primary-50 text-primary-900'
                                : 'border-neutral-200 text-neutral-700'
                            } focus:border-primary-500 focus:outline-none focus:ring-1 focus:ring-primary-500`}
                            value={displayVal}
                            onChange={(e) => {
                              const val = e.target.value;
                              if (val === '' || /^\d+(\.\d{0,2})?$/.test(val)) {
                                setEditedScores((prev) => {
                                  const next = { ...prev };
                                  if (val === '' && prev[key] !== undefined) {
                                    delete next[key];
                                  } else {
                                    next[key] = val;
                                  }
                                  return next;
                                });
                              }
                            }}
                            placeholder="—"
                          />
                        ) : (
                          <span className={`text-sm ${
                            score.status === 'pending' ? 'text-neutral-300' : 'text-neutral-700'
                          }`}>
                            {score.earned_score ?? '—'}
                          </span>
                        )}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// ── Grade Records List ───────────────────────────────────────────

function GradeRecordsList({
  records,
  isLoading,
  canGrade,
}: {
  records: GradeRecord[];
  isLoading: boolean;
  canGrade: boolean;
}) {
  const queryClient = useQueryClient();

  const publishMutation = useMutation({
    mutationFn: (id: number) => gradeRecordsApi.publish(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['grade-records'] }),
    meta: { toast: { success: 'Grade published.' } },
  });

  const [correctTarget, setCorrectTarget] = useState<GradeRecord | null>(null);
  const [newScore, setNewScore] = useState('');
  const [newGrade, setNewGrade] = useState('');
  const [correctionReason, setCorrectionReason] = useState('');

  const correctMutation = useMutation({
    mutationFn: () =>
      gradeRecordsApi.correct(correctTarget!.id, {
        total_score: newScore,
        letter_grade: newGrade,
        reason: correctionReason,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['grade-records'] });
      setCorrectTarget(null);
    },
    meta: { toast: { success: 'Grade corrected.' } },
  });

  if (isLoading) return <TableSkeleton rows={4} cols={5} />;

  return (
    <>
      <div className="bg-white rounded-lg border border-neutral-200 overflow-hidden">
        <table className="w-full">
          <thead className="bg-neutral-50 border-b border-neutral-200">
            <tr>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Student</th>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Course</th>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Score</th>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Grade</th>
              <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">State</th>
              {canGrade && <th className="text-left px-4 py-3 text-xs font-medium text-neutral-500 uppercase">Actions</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {records.map((rec) => (
              <tr key={rec.id} className="hover:bg-neutral-50 transition-colors">
                <td className="px-4 py-3 text-sm text-neutral-900">{rec.student_name}</td>
                <td className="px-4 py-3 text-sm text-neutral-700">{rec.course_code}</td>
                <td className="px-4 py-3 text-sm text-neutral-700">{rec.total_score}%</td>
                <td className="px-4 py-3 text-sm font-semibold text-primary-700">{rec.letter_grade || '—'}</td>
                <td className="px-4 py-3 text-sm">
                  <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium ${
                    rec.state === 'published' ? 'bg-green-50 text-green-700' :
                    rec.state === 'draft' ? 'bg-neutral-100 text-neutral-600' :
                    rec.state === 'corrected' ? 'bg-yellow-50 text-yellow-700' :
                    'bg-neutral-100 text-neutral-600'
                  }`}>{rec.state}</span>
                </td>
                {canGrade && (
                  <td className="px-4 py-3 text-sm">
                    <div className="flex items-center gap-2">
                      {rec.state === 'draft' && (
                        <button
                          onClick={() => publishMutation.mutate(rec.id)}
                          className="text-xs text-green-600 hover:text-green-700 font-medium"
                        >
                          Publish
                        </button>
                      )}
                      {rec.state === 'published' && (
                        <button
                          onClick={() => {
                            setCorrectTarget(rec);
                            setNewScore(rec.total_score);
                            setNewGrade(rec.letter_grade);
                            setCorrectionReason('');
                          }}
                          className="text-xs text-primary-600 hover:text-primary-700 font-medium"
                        >
                          Correct
                        </button>
                      )}
                    </div>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
        {records.length === 0 && (
          <div className="p-8 text-center text-neutral-500">No grade records. Use calculate to generate grades.</div>
        )}
      </div>

      {/* Correct Grade Modal */}
      <Modal
        open={!!correctTarget}
        onClose={() => setCorrectTarget(null)}
        title="Correct Grade"
      >
        <div className="space-y-4">
          <p className="text-sm text-neutral-500">
            Correcting grade for <strong>{correctTarget?.student_name}</strong>
          </p>
          <div className="grid grid-cols-2 gap-4">
            <label className="block">
              <span className="text-sm font-medium text-neutral-700">New Score (%)</span>
              <input className="input mt-1" value={newScore} onChange={(e) => setNewScore(e.target.value)} />
            </label>
            <label className="block">
              <span className="text-sm font-medium text-neutral-700">New Letter Grade</span>
              <input className="input mt-1" value={newGrade} onChange={(e) => setNewGrade(e.target.value)} />
            </label>
          </div>
          <label className="block">
            <span className="text-sm font-medium text-neutral-700">Reason *</span>
            <input
              className="input mt-1"
              value={correctionReason}
              onChange={(e) => setCorrectionReason(e.target.value)}
              placeholder="Why is this being corrected?"
            />
          </label>
          {correctMutation.isError && (
            <div className="p-3 text-sm rounded-md bg-red-50 border border-red-200 text-red-700">
              Correction failed. Try again.
            </div>
          )}
          <div className="flex items-center justify-end gap-3 pt-4 border-t border-neutral-200">
            <button
              onClick={() => setCorrectTarget(null)}
              className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors"
            >
              Cancel
            </button>
            <button
              onClick={() => correctMutation.mutate()}
              disabled={!correctionReason || correctMutation.isPending}
              className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {correctMutation.isPending ? 'Saving...' : 'Submit Correction'}
            </button>
          </div>
        </div>
      </Modal>
    </>
  );
}

// ── Assessment Components List ───────────────────────────────────

function ComponentsList({
  offeringId,
  components,
  canGrade,
}: {
  offeringId: number;
  components: any[];
  canGrade: boolean;
}) {
  const [showForm, setShowForm] = useState(false);
  const [name, setName] = useState('');
  const [maxScore, setMaxScore] = useState('100');
  const [weight, setWeight] = useState('0');
  const [order, setOrder] = useState(1);
  const queryClient = useQueryClient();

  // Actually use the components API properly
  const compCreateMutation = useMutation({
    mutationFn: () =>
      componentsApi.create({
        course_offering: offeringId,
        name,
        max_score: maxScore,
        weight,
        order,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['assessment-components', String(offeringId)] });
      setShowForm(false);
      setName('');
    },
  });

  return (
    <div>
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-semibold text-neutral-900">Assessment Components</h2>
        {canGrade && (
          <button
            onClick={() => setShowForm(true)}
            className="text-sm px-3 py-1.5 bg-primary-600 text-white rounded-md hover:bg-primary-700 transition-colors"
          >
            + Add Component
          </button>
        )}
      </div>

      {components.length === 0 ? (
        <div className="p-8 text-center text-neutral-500 bg-white rounded-lg border border-neutral-200">
          No assessment components. Add components to define how grades are calculated.
        </div>
      ) : (
        <div className="space-y-2">
          {components.map((comp) => (
            <div key={comp.id} className="bg-white border border-neutral-200 rounded-lg px-4 py-3 flex items-center justify-between">
              <div>
                <span className="text-sm font-medium text-neutral-900">{comp.order}. {comp.name}</span>
                <span className="text-xs text-neutral-500 ml-3">
                  Max: {comp.max_score} · Weight: {comp.weight}
                </span>
              </div>
            </div>
          ))}
        </div>
      )}

      <Modal open={showForm} onClose={() => setShowForm(false)} title="Add Assessment Component">
        <div className="space-y-4">
          <label className="block">
            <span className="text-sm font-medium text-neutral-700">Name *</span>
            <input className="input mt-1" value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Midterm Exam" />
          </label>
          <div className="grid grid-cols-3 gap-4">
            <label className="block">
              <span className="text-sm font-medium text-neutral-700">Max Score</span>
              <input className="input mt-1" type="number" value={maxScore} onChange={(e) => setMaxScore(e.target.value)} />
            </label>
            <label className="block">
              <span className="text-sm font-medium text-neutral-700">Weight</span>
              <input className="input mt-1" type="number" step="0.01" value={weight} onChange={(e) => setWeight(e.target.value)} />
            </label>
            <label className="block">
              <span className="text-sm font-medium text-neutral-700">Order</span>
              <input className="input mt-1" type="number" min={1} value={order} onChange={(e) => setOrder(Number(e.target.value))} />
            </label>
          </div>
          {compCreateMutation.isError && (
            <div className="p-3 text-sm rounded-md bg-red-50 border border-red-200 text-red-700">
              Failed to create component.
            </div>
          )}
          <div className="flex items-center justify-end gap-3 pt-4 border-t border-neutral-200">
            <button
              onClick={() => setShowForm(false)}
              className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors"
            >
              Cancel
            </button>
            <button
              onClick={() => compCreateMutation.mutate()}
              disabled={!name || compCreateMutation.isPending}
              className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {compCreateMutation.isPending ? 'Creating...' : 'Create Component'}
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
