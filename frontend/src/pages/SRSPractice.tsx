import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useAuth } from '@/hooks/useAuth';
import { cardsApi, decksApi, sessionsApi, progressApi } from '@/api/phase5';
import type { DeckListEntry, CardProgress } from '@/types/phase5';
import { PageSkeleton, CardsSkeleton } from '@/components/Skeletons';
import { Modal } from '@/components/Modal';

export function SRSPractice() {
  const { user } = useAuth();
  const [selectedDeckId, setSelectedDeckId] = useState<number | null>(null);
  const [showCreateDeck, setShowCreateDeck] = useState(false);
  const [sessionId, setSessionId] = useState<number | null>(null);

  // Decks list
  const { data: deckData, isLoading: decksLoading } = useQuery({
    queryKey: ['srs-decks'],
    queryFn: async () => {
      const res = await decksApi.list();
      return res.data.results;
    },
  });

  // Due items for selected deck (only when a deck is selected)
  const { data: dueItems, isLoading: dueLoading } = useQuery({
    queryKey: ['srs-due', selectedDeckId],
    queryFn: async () => {
      if (!selectedDeckId) return [];
      const res = await decksApi.dueItems(selectedDeckId);
      return res.data;
    },
    enabled: !!selectedDeckId,
    refetchInterval: false,
  });

  if (decksLoading) return <PageSkeleton />;

  const selectedDeck = deckData?.find((d) => d.id === selectedDeckId) ?? null;

  return (
    <div>
      <div className="mb-6 flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-neutral-900">Flashcard Practice</h1>
          <p className="text-sm text-neutral-500 mt-1">Spaced-repetition flashcards for vocabulary, grammar and pronunciation</p>
        </div>
        {user?.role !== 'student' && (
          <button
            onClick={() => setShowCreateDeck(true)}
            className="px-4 py-2 bg-primary-600 text-white text-sm font-medium rounded-md hover:bg-primary-700 transition-colors"
          >
            + New Deck
          </button>
        )}
      </div>

      {!selectedDeck ? (
        <DeckBrowser decks={deckData ?? []} onSelect={setSelectedDeckId} />
      ) : (
        <PracticeView
          deck={selectedDeck}
          dueItems={dueItems ?? []}
          isLoading={dueLoading}
          sessionId={sessionId}
          onSessionStart={(id) => setSessionId(id)}
          onBack={() => setSelectedDeckId(null)}
        />
      )}

      {showCreateDeck && (
        <CreateDeckModal onClose={() => setShowCreateDeck(false)} />
      )}
    </div>
  );
}

// ── Deck Browser ──────────────────────────────────────────────────────────

function DeckBrowser({ decks, onSelect }: { decks: DeckListEntry[]; onSelect: (id: number) => void }) {
  if (decks.length === 0) {
    return (
      <div className="text-center py-16">
        <p className="text-neutral-500 text-lg">No decks available yet.</p>
        <p className="text-neutral-500 text-sm mt-1">Ask your instructor to create one.</p>
      </div>
    );
  }

  return (
    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
      {decks.map((deck) => (
        <button
          key={deck.id}
          onClick={() => onSelect(deck.id)}
          className="bg-white border border-neutral-200 rounded-lg p-6 text-left hover:border-primary-300 hover:shadow-sm transition-all"
        >
          <div className="flex items-start justify-between mb-2">
            <h3 className="font-semibold text-neutral-900">{deck.title}</h3>
            <span className="text-xs px-2 py-0.5 rounded-full bg-neutral-100 text-neutral-600 capitalize">
              {deck.deck_type}
            </span>
          </div>
          <div className="flex items-center gap-4 text-xs text-neutral-500">
            <span>{deck.item_count} cards</span>
            <span>CEFR {deck.target_cefr}</span>
            <span className="uppercase">{deck.language}</span>
          </div>
        </button>
      ))}
    </div>
  );
}

// ── Practice View ─────────────────────────────────────────────────────────

function PracticeView({
  deck,
  dueItems,
  isLoading,
  sessionId,
  onSessionStart,
  onBack,
}: {
  deck: DeckListEntry;
  dueItems: CardProgress[];
  isLoading: boolean;
  sessionId: number | null;
  onSessionStart: (id: number) => void;
  onBack: () => void;
}) {
  const [phase, setPhase] = useState<'browse' | 'reviewing'>('browse');
  const [currentIdx, setCurrentIdx] = useState(0);
  const queryClient = useQueryClient();

  // Start session mutation
  const startSession = useMutation({
    mutationFn: () => sessionsApi.create({ deck: deck.id }),
    onSuccess: (res) => {
      onSessionStart(res.data.id);
      setPhase('reviewing');
    },
  });

  return (
    <div>
      {/* Header bar */}
      <div className="flex items-center gap-3 mb-6">
        <button
          onClick={onBack}
          className="text-sm text-neutral-500 hover:text-neutral-700 transition-colors"
        >
          ← Decks
        </button>
        <span className="text-neutral-300">|</span>
        <h2 className="font-semibold text-neutral-900">{deck.title}</h2>
        {sessionId && (
          <span className="text-xs text-green-600 ml-auto">Session active</span>
        )}
      </div>

      {isLoading ? (
        <CardsSkeleton count={4} />
      ) : phase === 'browse' ? (
        <div className="text-center py-12">
          <p className="text-lg text-neutral-700 mb-2">
            {dueItems.length} {dueItems.length === 1 ? 'card' : 'cards'} due for review
          </p>
          <p className="text-sm text-neutral-500 mb-6">
            Ready to practice? Start a session to begin reviewing.
          </p>
          <button
            onClick={() => startSession.mutate()}
            disabled={startSession.isPending || dueItems.length === 0}
            className="px-6 py-3 bg-primary-600 text-white font-medium rounded-lg hover:bg-primary-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
          >
            {startSession.isPending ? 'Starting...' : 'Start Practice Session'}
          </button>
        </div>
      ) : (
        <FlashcardReview
          dueItems={dueItems}
          sessionId={sessionId!}
          currentIdx={currentIdx}
          onIndexChange={setCurrentIdx}
          onDone={() => {
            sessionsApi.complete(sessionId!);
            queryClient.invalidateQueries({ queryKey: ['srs-due'] });
            setPhase('browse');
          }}
        />
      )}
    </div>
  );
}

// ── Flashcard Review ──────────────────────────────────────────────────────

function FlashcardReview({
  dueItems,
  sessionId,
  currentIdx,
  onIndexChange,
  onDone,
}: {
  dueItems: CardProgress[];
  sessionId: number;
  currentIdx: number;
  onIndexChange: (i: number) => void;
  onDone: () => void;
}) {
  const [flipped, setFlipped] = useState(false);
  const queryClient = useQueryClient();

  // Load card content when index changes
  const { data: card, isLoading: cardLoading } = useQuery({
    queryKey: ['srs-card', dueItems[currentIdx]?.card],
    queryFn: async () => {
      const res = await cardsApi.get(dueItems[currentIdx].card);
      return res.data;
    },
    enabled: !!dueItems[currentIdx]?.card,
  });

  const reviewMutation = useMutation({
    mutationFn: ({ quality, responseTimeMs }: { quality: number; responseTimeMs?: number }) =>
      progressApi.review(dueItems[currentIdx].id, {
        quality,
        session_id: sessionId,
        response_time_ms: responseTimeMs,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['srs-due'] });
      setFlipped(false);
      if (currentIdx + 1 >= dueItems.length) {
        onDone();
      } else {
        onIndexChange(currentIdx + 1);
      }
    },
  });

  if (cardLoading) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="text-neutral-500 animate-pulse">Loading card...</div>
      </div>
    );
  }

  if (!card) return null;

  const front = card.content?.front || card.content?.prompt || card.content?.text || card.content?.question || '(no prompt)';
  const back = card.content?.back || card.content?.response || card.content?.answer || card.content?.translation || '';
  const example = card.content?.example || '';

  const progress = dueItems[currentIdx];
  const progressPct = progress.total_reviews > 0
    ? Math.round((progress.total_correct / progress.total_reviews) * 100)
    : null;

  return (
    <div className="max-w-2xl mx-auto">
      {/* Progress bar */}
      <div className="mb-6">
        <div className="flex items-center justify-between text-sm text-neutral-500 mb-2">
          <span>Card {currentIdx + 1} of {dueItems.length}</span>
          {progressPct !== null && (
            <span className="text-xs">
              {progress.total_correct}/{progress.total_reviews} correct ({progressPct}%)
              {progress.is_mastered && ' · Mastered'}
            </span>
          )}
        </div>
        <div className="h-1.5 bg-neutral-200 rounded-full overflow-hidden">
          <div
            className="h-full bg-primary-500 rounded-full transition-all"
            style={{ width: `${((currentIdx + 1) / dueItems.length) * 100}%` }}
          />
        </div>
      </div>

      {/* Flip card */}
      <div
        onClick={() => !flipped && setFlipped(true)}
        className={`relative cursor-pointer select-none rounded-xl border-2 p-12 mb-8 min-h-[220px] flex items-center justify-center text-center transition-all duration-300 ${
          flipped
            ? 'border-green-300 bg-green-50'
            : 'border-neutral-200 bg-white hover:border-primary-300 hover:shadow-md'
        }`}
      >
        <div className="space-y-3">
          <div className="text-xs uppercase tracking-wider text-neutral-500 mb-2">
            {card.item_type}
          </div>
          <p className="text-2xl font-semibold text-neutral-900">{String(front)}</p>

          {flipped && (
            <div className="pt-4 mt-4 border-t border-green-200 space-y-2 animate-fade-in">
              {back && (
                <p className="text-lg text-green-800 font-medium">{String(back)}</p>
              )}
              {example && (
                <p className="text-sm text-neutral-500 italic">"{String(example)}"</p>
              )}
              {card.tags?.length > 0 && (
                <div className="flex gap-2 justify-center flex-wrap pt-2">
                  {(Array.isArray(card.tags) ? card.tags : []).map((tag: string) => (
                    <span key={tag} className="text-xs px-2 py-0.5 bg-neutral-100 text-neutral-500 rounded-full">
                      {tag}
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}

          {!flipped && (
            <p className="text-sm text-neutral-500 pt-4">Tap to reveal answer</p>
          )}
        </div>
      </div>

      {/* Rating buttons — only visible when flipped */}
      {flipped && (
        <div className="flex justify-center gap-3">
          {[
            { q: 0, label: 'Complete\nBlackout', color: 'bg-red-100 hover:bg-red-200 text-red-700 border-red-200' },
            { q: 1, label: 'Incorrect\n(recall)', color: 'bg-orange-100 hover:bg-orange-200 text-orange-700 border-orange-200' },
            { q: 2, label: 'Incorrect\n(easy after)', color: 'bg-yellow-100 hover:bg-yellow-200 text-yellow-700 border-yellow-200' },
            { q: 3, label: 'Correct\n(hard)', color: 'bg-lime-100 hover:bg-lime-200 text-lime-700 border-lime-200' },
            { q: 4, label: 'Correct\n(smooth)', color: 'bg-green-100 hover:bg-green-200 text-green-700 border-green-200' },
            { q: 5, label: 'Perfect\n(effortless)', color: 'bg-emerald-100 hover:bg-emerald-200 text-emerald-700 border-emerald-200' },
          ].map(({ q, label, color }) => (
            <button
              key={q}
              onClick={() => reviewMutation.mutate({ quality: q })}
              disabled={reviewMutation.isPending}
              className={`flex-1 px-3 py-3 border rounded-lg text-xs font-medium transition-colors disabled:opacity-50 ${color}`}
            >
              <div className="text-lg font-bold mb-0.5">{q}</div>
              {label.split('\n').map((line, i) => (
                <div key={i}>{line}</div>
              ))}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

// ── Create Deck Modal ─────────────────────────────────────────────────────

function CreateDeckModal({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient();
  const [form, setForm] = useState({
    title: '',
    description: '',
    deck_type: 'vocabulary',
    language: 'en',
    target_cefr: 'A1',
  });

  const createMutation = useMutation({
    mutationFn: (data: typeof form) => decksApi.create(data as any),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['srs-decks'] });
      onClose();
    },
  });

  return (
    <Modal open onClose={onClose} title="Create Deck">
      <div className="p-6">
        <h2 className="text-lg font-semibold text-neutral-900 mb-4">Create Deck</h2>
        <div className="space-y-4">
          <div>
            <label className="block text-sm font-medium text-neutral-700 mb-1">Title</label>
            <input
              className="input"
              value={form.title}
              onChange={(e) => setForm({ ...form, title: e.target.value })}
              placeholder="e.g. Business English Vocabulary"
            />
          </div>
          <div>
            <label className="block text-sm font-medium text-neutral-700 mb-1">Description</label>
            <textarea
              className="input"
              rows={2}
              value={form.description}
              onChange={(e) => setForm({ ...form, description: e.target.value })}
            />
          </div>
          <div className="grid grid-cols-3 gap-4">
            <div>
              <label className="block text-sm font-medium text-neutral-700 mb-1">Type</label>
              <select
                className="input"
                value={form.deck_type}
                onChange={(e) => setForm({ ...form, deck_type: e.target.value })}
              >
                <option value="vocabulary">Vocabulary</option>
                <option value="grammar">Grammar</option>
                <option value="pronunciation">Pronunciation</option>
                <option value="mixed">Mixed</option>
              </select>
            </div>
            <div>
              <label className="block text-sm font-medium text-neutral-700 mb-1">Language</label>
              <select
                className="input"
                value={form.language}
                onChange={(e) => setForm({ ...form, language: e.target.value })}
              >
                <option value="en">English</option>
                <option value="fr">French</option>
                <option value="de">German</option>
                <option value="es">Spanish</option>
                <option value="it">Italian</option>
              </select>
            </div>
            <div>
              <label className="block text-sm font-medium text-neutral-700 mb-1">Target CEFR</label>
              <select
                className="input"
                value={form.target_cefr}
                onChange={(e) => setForm({ ...form, target_cefr: e.target.value })}
              >
                {['A1', 'A2', 'B1', 'B2', 'C1', 'C2'].map((lv) => (
                  <option key={lv} value={lv}>{lv}</option>
                ))}
              </select>
            </div>
          </div>
        </div>
        <div className="flex justify-end gap-3 mt-6">
          <button
            onClick={onClose}
            className="px-4 py-2 text-sm text-neutral-600 hover:text-neutral-900 transition-colors"
          >
            Cancel
          </button>
          <button
            onClick={() => createMutation.mutate(form)}
            disabled={createMutation.isPending || !form.title}
            className="px-4 py-2 bg-primary-600 text-white text-sm font-medium rounded-md hover:bg-primary-700 disabled:opacity-50 transition-colors"
          >
            {createMutation.isPending ? 'Creating...' : 'Create Deck'}
          </button>
        </div>
        {createMutation.isError && (
          <p className="text-sm text-red-600 mt-3">
            Failed to create deck. {(createMutation.error as any)?.message}
          </p>
        )}
      </div>
    </Modal>
  );
}
