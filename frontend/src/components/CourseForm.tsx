import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useState, useEffect } from 'react';
import { coursesApi } from '@/api/courses';
import { institutionsApi, departmentsApi } from '@/api/reference';
import { gradingScalesApi } from '@/api/gradebook';
import { Modal } from '@/components/Modal';
import { unpackList } from '@/api/pagination';
import type { Course } from '@/types/models';

interface CourseFormProps {
  open: boolean;
  onClose: () => void;
  /** If editing, the existing course to edit. */
  course?: Course | null;
}

function courseDefaults(course?: Course | null) {
  return {
    institution: course?.institution ?? 1,
    department: course?.department ?? '',
    code: course?.code ?? '',
    title: course?.title ?? '',
    description: course?.description ?? '',
    learning_objectives: course?.learning_objectives ?? '',
    credits: course?.credits ?? 3,
    level: course?.level ?? 'undergraduate',
    grading_scale: course?.grading_scale ?? '',
  };
}

export function CourseForm({ open, onClose, course }: CourseFormProps) {
  const isEdit = !!course;
  const [form, setForm] = useState(courseDefaults(course));

  // Reset form when modal opens
  useEffect(() => {
    if (open) setForm(courseDefaults(course));
  }, [open, course]);

  const { data: institutionsResp } = useQuery({
    queryKey: ['institutions'],
    queryFn: async () => {
      const res = await institutionsApi.list();
      // Cache the unpacked array: ['institutions'] is shared with
      // ReferenceData, which caches arrays (mixed shapes crashed it).
      return unpackList(res.data);
    },
    staleTime: 5 * 60_000,
  });
  const institutions = unpackList(institutionsResp);

  const { data: departmentsResp } = useQuery({
    queryKey: ['departments'],
    queryFn: async () => {
      const res = await departmentsApi.list();
      return unpackList(res.data);
    },
    staleTime: 5 * 60_000,
  });
  const departments = unpackList(departmentsResp);

  // Grading scales for the selected institution, so a course can be
  // attached to (or cleared from) a schema — letter, CBTA/DG 80%,
  // competence, etc. Clearing falls back to the institution default.
  const { data: gradingScalesResp } = useQuery({
    queryKey: ['grading-scales', form.institution],
    queryFn: async () => {
      const res = await gradingScalesApi.list({
        institution_id: String(form.institution),
      });
      return res.data;
    },
    staleTime: 5 * 60_000,
  });
  const gradingScales = unpackList(gradingScalesResp);

  const queryClient = useQueryClient();

  const createMutation = useMutation({
    mutationFn: async () => {
      const payload = {
        ...form,
        department: form.department ? Number(form.department) : null,
        grading_scale: form.grading_scale ? Number(form.grading_scale) : null,
      };
      if (isEdit) {
        await coursesApi.update(course!.id, payload);
      } else {
        await coursesApi.create(payload);
      }
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['courses'] });
      onClose();
    },
  });

  const set = (key: string, value: string | number) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  return (
    <Modal open={open} onClose={onClose} title={isEdit ? 'Edit Course' : 'New Course'}>
      <div className="space-y-4">
        {/* Institution */}
        <Field label="Institution *">
          <select
            className="input"
            value={form.institution}
            onChange={(e) => set('institution', Number(e.target.value))}
          >
            {institutions?.map((inst) => (
              <option key={inst.id} value={inst.id}>{inst.name}</option>
            ))}
          </select>
        </Field>

        {/* Department */}
        <Field label="Department">
          <select
            className="input"
            value={form.department as string}
            onChange={(e) => set('department', e.target.value)}
          >
            <option value="">— None —</option>
            {departments?.map((dept) => (
              <option key={dept.id} value={dept.id}>{dept.name} ({dept.code})</option>
            ))}
          </select>
        </Field>

        <div className="grid grid-cols-2 gap-4">
          {/* Code */}
          <Field label="Code *">
            <input
              className="input"
              type="text"
              value={form.code}
              onChange={(e) => set('code', e.target.value)}
              placeholder="e.g. CS201"
            />
          </Field>

          {/* Credits */}
          <Field label="Credits *">
            <input
              className="input"
              type="number"
              min={0}
              max={12}
              value={form.credits}
              onChange={(e) => set('credits', Number(e.target.value))}
            />
          </Field>
        </div>

        {/* Title */}
        <Field label="Title *">
          <input
            className="input"
            type="text"
            value={form.title}
            onChange={(e) => set('title', e.target.value)}
            placeholder="e.g. Data Structures"
          />
        </Field>

        {/* Level */}
        <Field label="Level">
          <select
            className="input"
            value={form.level}
            onChange={(e) => set('level', e.target.value)}
          >
            <option value="remedial">Remedial</option>
            <option value="undergraduate">Undergraduate</option>
            <option value="graduate">Graduate</option>
            <option value="doctoral">Doctoral</option>
            <option value="professional">Professional</option>
          </select>
        </Field>

        {/* Grading scale */}
        <Field label="Grading Scale">
          <select
            className="input"
            value={form.grading_scale}
            onChange={(e) => set('grading_scale', e.target.value)}
          >
            <option value="">— Institution default —</option>
            {gradingScales?.map((scale) => (
              <option key={scale.id} value={scale.id}>
                {scale.name} ({scale.scale_type}){scale.is_default ? ' — default' : ''}
              </option>
            ))}
          </select>
        </Field>

        {/* Description */}
        <Field label="Description">
          <textarea
            className="input min-h-[80px]"
            value={form.description}
            onChange={(e) => set('description', e.target.value)}
            placeholder="Brief course description..."
            rows={3}
          />
        </Field>

        {/* Learning Objectives */}
        <Field label="Learning Objectives">
          <textarea
            className="input min-h-[80px]"
            value={form.learning_objectives}
            onChange={(e) => set('learning_objectives', e.target.value)}
            placeholder="What students will learn..."
            rows={3}
          />
        </Field>

        {/* Error */}
        {createMutation.isError && (
          <div className="p-3 text-sm rounded-md bg-red-50 border border-red-200 text-red-700">
            {(createMutation.error as any)?.response?.data?.detail || 'Failed to save course. Please try again.'}
          </div>
        )}

        {/* Actions */}
        <div className="flex items-center justify-end gap-3 pt-4 border-t border-neutral-200">
          <button
            onClick={onClose}
            className="px-4 py-2 text-sm font-medium text-neutral-600 hover:bg-neutral-100 rounded-md transition-colors"
          >
            Cancel
          </button>
          <button
            onClick={() => createMutation.mutate()}
            disabled={!form.code || !form.title || createMutation.isPending}
            className="px-4 py-2 text-sm font-medium text-white bg-primary-600 hover:bg-primary-700 rounded-md transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {createMutation.isPending ? 'Saving...' : isEdit ? 'Save Changes' : 'Create Course'}
          </button>
        </div>
      </div>
    </Modal>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="text-sm font-medium text-neutral-700">{label}</span>
      <div className="mt-1">{children}</div>
    </label>
  );
}
