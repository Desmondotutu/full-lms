import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { skillProfilesApi, learningPathsApi, pathStepsApi } from '@/api/phase5';
import type { LearningPathListEntry, PathStep } from '@/types/phase5';

export function Diagnostics() {
  const [selectedPathId, setSelectedPathId] = useState<number | null>(null);
  const [selectedProfileId, setSelectedProfileId] = useState<number | null>(null);

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">Diagnostics</h1>
        <p className="text-sm text-neutral-500 mt-1">Skill profiles and personalized learning paths</p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
        <div>
          <h2 className="text-lg font-semibold text-neutral-900 mb-3">Skill Profiles</h2>
          <SkillProfileList
            onSelectProfile={setSelectedProfileId}
            onViewPath={(pathId) => setSelectedPathId(pathId)}
          />
        </div>
        <div>
          <h2 className="text-lg font-semibold text-neutral-900 mb-3">
            {selectedPathId ? 'Learning Path' : 'Learning Paths'}
          </h2>
          {selectedPathId ? (
            <PathDetail
              pathId={selectedPathId}
              onBack={() => setSelectedPathId(null)}
            />
          ) : (
            <PathList onSelect={setSelectedPathId} />
          )}
        </div>
      </div>

      {selectedProfileId && (
        <ProfileDetail
          profileId={selectedProfileId}
          onClose={() => setSelectedProfileId(null)}
          onPathGenerated={(pathId) => {
            setSelectedProfileId(null);
            setSelectedPathId(pathId);
          }}
        />
      )}
    </div>
  );
}

// ── Skill Profile List ────────────────────────────────────────────────────

function SkillProfileList({
  onSelectProfile,
  onViewPath,
}: {
  onSelectProfile: (id: number) => void;
  onViewPath: (pathId: number) => void;
}) {
  const { data, isLoading } = useQuery({
    queryKey: ['skill-profiles'],
    queryFn: async () => {
      const res = await skillProfilesApi.list();
      return res.data.results;
    },
  });

  if (isLoading) return <TableSkeleton rows={4} cols={3} />;

  const profiles = data ?? [];

  if (profiles.length === 0) {
    return <p className="text-sm text-neutral-500 py-8 text-center">No skill profiles yet. Complete a diagnostic test to generate one.</p>;
  }

  return (
    <div className="space-y-2">
      {profiles.map((p) => (
        <div key={p.id} className="bg-white border border-neutral-200 rounded-md px-4 py-3">
          <div className="flex items-center justify-between">
            <div>
              <span className="text-sm font-medium text-neutral-900">{p.student_name}</span>
              <span className="text-xs text-neutral-500 ml-2 uppercase">{p.language}</span>
            </div>
            <span className="text-xs text-neutral-500">{p.generated_at?.slice(0, 10)}</span>
          </div>
          <div className="flex items-center gap-2 mt-2">
            {p.primary_weakness && (
              <span className="text-xs px-2 py-0.5 bg-red-50 text-red-700 rounded-full">
                Weak: {p.primary_weakness}
              </span>
            )}
            {p.secondary_weakness && (
              <span className="text-xs px-2 py-0.5 bg-orange-50 text-orange-700 rounded-full">
                {p.secondary_weakness}
              </span>
            )}
            <span className="text-xs px-2 py-0.5 bg-green-50 text-green-700 rounded-full ml-auto capitalize">
              {p.recommended_focus}
            </span>
          </div>
          <div className="flex gap-2 mt-3">
            <button
              onClick={() => onSelectProfile(p.id)}
              className="text-xs text-primary-600 hover:text-primary-800 font-medium"
            >
              View skills →
            </button>
            <button
              onClick={() => onViewPath(p.id)}
              className="text-xs text-primary-600 hover:text-primary-800 font-medium"
            >
              Generate path →
            </button>
          </div>
        </div>
      ))}
    </div>
  );
}

// ── Profile Detail (modal) ────────────────────────────────────────────────

function ProfileDetail({
  profileId,
  onClose,
  onPathGenerated,
}: {
  profileId: number;
  onClose: () => void;
  onPathGenerated: (pathId: number) => void;
}) {
  const queryClient = useQueryClient();

  const { data: profile } = useQuery({
    queryKey: ['skill-profile', profileId],
    queryFn: async () => {
      const res = await skillProfilesApi.get(profileId);
      return res.data;
    },
  });

  const generatePath = useMutation({
    mutationFn: () => skillProfilesApi.generatePath(profileId),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ['learning-paths'] });
      onPathGenerated(res.data.id);
    },
  });

  if (!profile) return null;

  const skills = profile.skills as Record<string, { score?: number; level?: string }> | null;

  return (
    <div className="fixed inset-0 bg-black/30 flex items-center justify-center z-50" onClick={onClose}>
      <div className="bg-white rounded-xl shadow-xl max-w-lg w-full mx-4 max-h-[80vh] overflow-y-auto" onClick={(e) => e.stopPropagation()}>
        <div className="p-6">
          <div className="flex items-center justify-between mb-4">
            <h3 className="text-lg font-semibold text-neutral-900">
              Skill Profile — {profile.student_name}
            </h3>
            <button onClick={onClose} className="text-neutral-500 hover:text-neutral-600 text-xl leading-none">&times;</button>
          </div>

          <div className="space-y-2 mb-4">
            <div className="flex justify-between text-sm">
              <span className="text-neutral-500">Language</span>
              <span className="font-medium uppercase">{profile.language}</span>
            </div>
            <div className="flex justify-between text-sm">
              <span className="text-neutral-500">Primary Weakness</span>
              <span className="font-medium text-red-700">{profile.primary_weakness || '—'}</span>
            </div>
            <div className="flex justify-between text-sm">
              <span className="text-neutral-500">Secondary Weakness</span>
              <span className="font-medium text-orange-700">{profile.secondary_weakness || '—'}</span>
            </div>
            <div className="flex justify-between text-sm">
              <span className="text-neutral-500">Focus</span>
              <span className="font-medium capitalize">{profile.recommended_focus}</span>
            </div>
          </div>

          {skills && Object.keys(skills).length > 0 && (
            <div className="mb-4">
              <h4 className="text-sm font-semibold text-neutral-700 mb-2">Skills</h4>
              <div className="space-y-2">
                {Object.entries(skills).map(([skill, data]) => (
                  <div key={skill} className="flex items-center gap-3">
                    <span className="text-xs text-neutral-600 w-28 capitalize">{skill.replace(/_/g, ' ')}</span>
                    <div className="flex-1 h-2 bg-neutral-200 rounded-full overflow-hidden">
                      <div
                        className="h-full rounded-full bg-primary-500"
                        style={{ width: `${Math.min((data?.score ?? 0), 100)}%` }}
                      />
                    </div>
                    <span className="text-xs text-neutral-500 w-16 text-right">
                      {data?.level ?? `${data?.score ?? 0}%`}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}

          <button
            onClick={() => generatePath.mutate()}
            disabled={generatePath.isPending}
            className="w-full px-4 py-2 bg-primary-600 text-white text-sm font-medium rounded-md hover:bg-primary-700 disabled:opacity-50 transition-colors"
          >
            {generatePath.isPending ? 'Generating...' : 'Generate Learning Path'}
          </button>
        </div>
      </div>
    </div>
  );
}

// ── Learning Path List ────────────────────────────────────────────────────

function PathList({ onSelect }: { onSelect: (id: number) => void }) {
  const { data, isLoading } = useQuery({
    queryKey: ['learning-paths'],
    queryFn: async () => {
      const res = await learningPathsApi.list();
      return res.data.results;
    },
  });

  if (isLoading) return <TableSkeleton rows={4} cols={3} />;

  const paths = data ?? [];

  if (paths.length === 0) {
    return <p className="text-sm text-neutral-500 py-8 text-center">No learning paths yet. Generate one from a skill profile.</p>;
  }

  return (
    <div className="space-y-2">
      {paths.map((p: LearningPathListEntry) => (
        <button
          key={p.id}
          onClick={() => onSelect(p.id)}
          className="w-full text-left bg-white border border-neutral-200 rounded-md px-4 py-3 hover:border-primary-300 transition-colors"
        >
          <div className="flex items-center justify-between">
            <div>
              <span className="text-sm font-medium text-neutral-900">{p.title}</span>
              <span className="text-xs text-neutral-500 ml-2 uppercase">{p.language}</span>
            </div>
            <StatusBadge status={p.status} />
          </div>
          <div className="text-xs text-neutral-500 mt-1">
            {p.student_name} · {p.step_count} steps
            {p.started_at && ` · started ${p.started_at.slice(0, 10)}`}
          </div>
        </button>
      ))}
    </div>
  );
}

// ── Path Detail ───────────────────────────────────────────────────────────

function PathDetail({ pathId, onBack }: { pathId: number; onBack: () => void }) {

  const { data: path, isLoading } = useQuery({
    queryKey: ['learning-path', pathId],
    queryFn: async () => {
      const res = await learningPathsApi.get(pathId);
      return res.data;
    },
  });

  if (isLoading) return <TableSkeleton rows={5} cols={4} />;
  if (!path) return null;

  return (
    <div>
      <button onClick={onBack} className="text-sm text-neutral-500 hover:text-neutral-700 mb-3 inline-block">
        ← All paths
      </button>

      <div className="bg-white border border-neutral-200 rounded-lg p-5 mb-4">
        <div className="flex items-center justify-between mb-2">
          <h3 className="font-semibold text-neutral-900">{path.title}</h3>
          <StatusBadge status={path.status} />
        </div>
        {path.description && (
          <p className="text-sm text-neutral-500 mb-3">{path.description}</p>
        )}
        <div className="text-xs text-neutral-500">
          Language: {path.language.toUpperCase()} · {path.steps.length} steps
        </div>
      </div>

      {path.steps.length === 0 ? (
        <p className="text-sm text-neutral-500 text-center py-4">No steps in this path yet.</p>
      ) : (
        <div className="space-y-2">
          {path.steps.map((step) => (
            <StepCard key={step.id} step={step} />
          ))}
        </div>
      )}
    </div>
  );
}

// ── Step Card ─────────────────────────────────────────────────────────────

function StepCard({ step }: { step: PathStep }) {
  const queryClient = useQueryClient();

  const updateStep = useMutation({
    mutationFn: (data: Partial<PathStep>) => pathStepsApi.update(step.id, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['learning-path'] });
    },
  });

  const statusColors: Record<string, string> = {
    pending: 'border-l-neutral-300',
    in_progress: 'border-l-primary-500',
    completed: 'border-l-green-500',
    skipped: 'border-l-neutral-400',
  };

  return (
    <div className={`bg-white border border-neutral-200 rounded-md px-4 py-3 border-l-4 ${statusColors[step.status] ?? 'border-l-neutral-300'}`}>
      <div className="flex items-center justify-between">
        <div>
          <span className="text-xs text-neutral-500 mr-2">Step {step.step_number}</span>
          <span className="text-sm font-medium text-neutral-900">{step.title}</span>
        </div>
        <StatusBadge status={step.status} />
      </div>
      {step.description && (
        <p className="text-xs text-neutral-500 mt-1">{step.description}</p>
      )}
      <div className="flex items-center gap-2 mt-2">
        {step.target_skill && (
          <span className="text-xs px-2 py-0.5 bg-blue-50 text-blue-700 rounded-full">
            {step.target_skill}
          </span>
        )}
        {step.status === 'pending' && (
          <button
            onClick={() => updateStep.mutate({ status: 'in_progress' })}
            className="text-xs text-primary-600 hover:text-primary-800 ml-auto font-medium"
          >
            Start →
          </button>
        )}
        {step.status === 'in_progress' && (
          <button
            onClick={() => updateStep.mutate({ status: 'completed' })}
            className="text-xs text-green-600 hover:text-green-800 ml-auto font-medium"
          >
            Mark Complete ✓
          </button>
        )}
      </div>
    </div>
  );
}

// ── Shared ────────────────────────────────────────────────────────────────

function StatusBadge({ status }: { status: string }) {
  const colors: Record<string, string> = {
    pending: 'bg-neutral-100 text-neutral-600',
    in_progress: 'bg-blue-50 text-blue-700',
    active: 'bg-blue-50 text-blue-700',
    completed: 'bg-green-50 text-green-700',
    skipped: 'bg-neutral-100 text-neutral-500',
  };
  return (
    <span className={`text-xs px-2 py-0.5 rounded-full ${colors[status] ?? 'bg-neutral-100 text-neutral-600'}`}>
      {status.replace(/_/g, ' ')}
    </span>
  );
}

// ── Local Skeleton ────────────────────────────────────────────────────────

function TableSkeleton({ rows = 5, cols = 4 }: { rows?: number; cols?: number }) {
  return (
    <div className="space-y-2 animate-pulse">
      {Array.from({ length: rows }).map((_, r) => (
        <div key={r} className="bg-white border border-neutral-200 rounded-md px-4 py-3 flex items-center gap-4">
          {Array.from({ length: cols }).map((_, c) => (
            <div key={c} className="h-4 bg-neutral-100 rounded flex-1" />
          ))}
        </div>
      ))}
    </div>
  );
}
