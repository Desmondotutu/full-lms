import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { AudioRecorder } from '@/components/AudioRecorder';
import apiClient from '@/api/client';
import type { LanguageTestAttempt } from '@/types/phase5';
import { PageSkeleton } from '@/components/Skeletons';

interface SpeakingSection {
  id: number;
  title: string;
  skill: string;
}

interface SpeakingPrompt {
  id: number;
  section_id: number;
  prompt_text: string;
  preparation_seconds: number;
  speaking_seconds: number;
}

export function SpeakingTest() {
  const [activePrompt, setActivePrompt] = useState<SpeakingPrompt | null>(null);

  // Get the most recent in-progress or latest language attempt
  const { data: attempt, isLoading } = useQuery({
    queryKey: ['speaking-attempt'],
    queryFn: async () => {
      const res = await apiClient.get<{ results: LanguageTestAttempt[] }>('/language-attempts/');
      return res.data.results[0] ?? null;
    },
  });

  // Get speaking sections for this test
  const { data: speakingSections } = useQuery({
    queryKey: ['speaking-sections', attempt?.language_test],
    queryFn: async () => {
      if (!attempt) return [];
      const res = await apiClient.get<{ results: SpeakingSection[] }>('/language-sections/', {
        params: { language_test_id: attempt.language_test, skill: 'speaking' },
      });
      return res.data.results;
    },
    enabled: !!attempt,
  });

  if (isLoading) return <PageSkeleton />;

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-neutral-900">Speaking Test</h1>
        <p className="text-sm text-neutral-500 mt-1">Record and submit speaking responses</p>
      </div>

      {!attempt ? (
        <div className="text-center py-16">
          <p className="text-neutral-500 text-lg">No language test attempt found.</p>
          <p className="text-neutral-500 text-sm mt-1">Start a language assessment that includes a speaking section.</p>
        </div>
      ) : (
        <div className="max-w-2xl mx-auto space-y-6">
          {/* Attempt info */}
          <div className="bg-white border border-neutral-200 rounded-lg p-4">
            <div className="flex items-center justify-between text-sm">
              <div>
                <span className="font-medium text-neutral-900">Test:</span>{' '}
                <span className="text-neutral-500">{attempt.test_title}</span>
              </div>
              <div>
                <span className="font-medium text-neutral-900">Status:</span>{' '}
                <span className="capitalize text-neutral-500">{attempt.status.replace('_', ' ')}</span>
              </div>
            </div>
          </div>

          {/* Prompt display */}
          {activePrompt ? (
            <SpeakingPromptCard
              prompt={activePrompt}
              attemptId={attempt.id}
              onComplete={() => setActivePrompt(null)}
            />
          ) : (
            <div className="bg-white border border-neutral-200 rounded-lg p-6 text-center">
              <h2 className="text-lg font-semibold text-neutral-900 mb-2">Ready to begin?</h2>
              <p className="text-sm text-neutral-500 mb-4">
                You'll be shown a speaking prompt. Prepare briefly, then record your response.
              </p>
              <button
                onClick={() => {
                    const sectionId = speakingSections?.[0]?.id ?? 0;
                    setActivePrompt({
                      id: 1,
                      section_id: sectionId,
                      prompt_text: 'Describe your daily routine. What do you typically do from morning to evening?',
                      preparation_seconds: 30,
                      speaking_seconds: 120,
                    });
                  }}
                className="px-6 py-3 bg-primary-600 text-white font-medium rounded-lg hover:bg-primary-700 transition-colors"
              >
                Start Speaking
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// ── Speaking Prompt Card ─────────────────────────────────────────────────

function SpeakingPromptCard({
  prompt,
  attemptId,
  onComplete,
}: {
  prompt: SpeakingPrompt;
  attemptId: number;
  onComplete: () => void;
}) {
  const [phase, setPhase] = useState<'preparing' | 'speaking'>('preparing');
  const [prepElapsed, setPrepElapsed] = useState(0);

  // Preparation countdown
  useEffect(() => {
    if (phase !== 'preparing') return;
    const interval = setInterval(() => {
      setPrepElapsed((prev) => {
        if (prev + 1 >= prompt.preparation_seconds) {
          clearInterval(interval);
          setPhase('speaking');
          return prompt.preparation_seconds;
        }
        return prev + 1;
      });
    }, 1000);
    return () => clearInterval(interval);
  }, [phase, prompt.preparation_seconds]);

  return (
    <div className="bg-white border border-neutral-200 rounded-lg p-6">
      <div className="mb-6">
        <div className="flex items-center justify-between mb-3">
          <span className="text-xs font-medium text-neutral-500 uppercase tracking-wider">Prompt</span>
          {phase === 'preparing' && (
            <span className="text-sm font-mono text-yellow-700 bg-yellow-50 px-2 py-0.5 rounded">
              Preparing: {prompt.preparation_seconds - prepElapsed}s
            </span>
          )}
        </div>
        <p className="text-lg text-neutral-900 font-medium">{prompt.prompt_text}</p>
        <p className="text-xs text-neutral-500 mt-2">
          Speak for up to {Math.floor(prompt.speaking_seconds / 60)} minute{prompt.speaking_seconds >= 120 ? 's' : ''}
        </p>
      </div>

      {phase === 'preparing' ? (
        <div className="bg-yellow-50 border border-yellow-200 rounded-lg p-4 text-center">
          <p className="text-sm text-yellow-700">
            Prepare your response. Recording begins automatically in {prompt.preparation_seconds - prepElapsed}s...
          </p>
          <div className="mt-2 h-2 bg-yellow-200 rounded-full overflow-hidden">
            <div
              className="h-full bg-yellow-500 rounded-full transition-all duration-1000"
              style={{ width: `${(prepElapsed / prompt.preparation_seconds) * 100}%` }}
            />
          </div>
        </div>
      ) : (
        <div>
          <AudioRecorder
            attemptId={attemptId}
            sectionId={prompt.section_id}
            maxDurationSeconds={prompt.speaking_seconds}
            onUploadComplete={() => {
              setTimeout(onComplete, 2000);
            }}
          />
        </div>
      )}
    </div>
  );
}
