import { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { chatApi } from '@/api/chat';
import { unpackList } from '@/api/pagination';
import { Avatar } from '@/components/Avatar';
import type { ChatChannel, ChatMessage } from '@/types/models';

const POLL_INTERVAL_MS = 4000;

interface CourseChatProps {
  /** Offerings of the course being viewed; channels are shown for all of them. */
  offeringIds: number[];
  isStaff: boolean;
  currentUserId: number;
  /** When set (Message instructor), open/create the private DM with them. */
  dmTarget?: { userId: number; name: string; offeringId: number } | null;
}

function formatTime(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

export function CourseChat({ offeringIds, isStaff, currentUserId, dmTarget }: CourseChatProps) {
  const queryClient = useQueryClient();
  const [selectedChannelId, setSelectedChannelId] = useState<number | null>(null);
  const [draft, setDraft] = useState('');
  const [showNewChannel, setShowNewChannel] = useState(false);
  const [newName, setNewName] = useState('');
  const [newPolicy, setNewPolicy] = useState<'all_students' | 'selected_members'>('all_students');
  const [newDescription, setNewDescription] = useState('');
  const [newOfferingId, setNewOfferingId] = useState<number | null>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  const key = offeringIds.join(',');
  const { data: channelsResp, isLoading: channelsLoading } = useQuery({
    queryKey: ['chat-channels', key],
    queryFn: async () => {
      const res = await chatApi.listChannels();
      return res.data;
    },
    enabled: offeringIds.length > 0,
    refetchInterval: POLL_INTERVAL_MS,
  });
  const allChannels = unpackList<ChatChannel>(channelsResp);
  const channels = useMemo(
    () => allChannels.filter((c) => offeringIds.includes(c.offering)),
    [allChannels, offeringIds],
  );

  const activeChannel = useMemo(
    () => channels.find((c) => c.id === selectedChannelId) ?? channels[0] ?? null,
    [channels, selectedChannelId],
  );

  const { data: messagesResp, isLoading: messagesLoading } = useQuery({
    queryKey: ['chat-messages', activeChannel?.id],
    queryFn: async () => {
      const res = await chatApi.listMessages(activeChannel!.id, { hours: '48' });
      return res.data;
    },
    enabled: !!activeChannel,
    refetchInterval: POLL_INTERVAL_MS,
  });
  const messages = unpackList<ChatMessage>(messagesResp);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ block: 'nearest' });
  }, [messages.length]);

  const invalidateMessages = () =>
    queryClient.invalidateQueries({ queryKey: ['chat-messages', activeChannel?.id] });

  const sendMessage = useMutation({
    mutationFn: (body: string) => chatApi.sendMessage(activeChannel!.id, body),
    onSuccess: (res) => {
      setDraft('');
      // Append immediately (dedupe vs poll) so the sender sees their
      // message without waiting for the next refetch.
      queryClient.setQueryData(
        ['chat-messages', activeChannel?.id],
        (old: any) => {
          const list = unpackList<ChatMessage>(old);
          if (list.some((m) => m.id === res.data.id)) return old;
          return [...list, res.data];
        },
      );
      invalidateMessages();
    },
    meta: { toast: { error: 'Could not send message.' } },
  });

  const deleteMessage = useMutation({
    mutationFn: (id: number) => chatApi.deleteMessage(id),
    onSuccess: invalidateMessages,
    meta: { toast: { success: 'Message deleted.' } },
  });

  const pinMessage = useMutation({
    mutationFn: ({ id, pinned }: { id: number; pinned: boolean }) =>
      chatApi.pinMessage(id, pinned),
    onSuccess: invalidateMessages,
  });

  const createChannel = useMutation({
    mutationFn: () =>
      chatApi.createChannel({
        offering: newOfferingId ?? offeringIds[0],
        name: newName.trim(),
        description: newDescription.trim(),
        membership_policy: newPolicy,
      }),
    onSuccess: (res) => {
      setShowNewChannel(false);
      setNewName('');
      setNewDescription('');
      queryClient.invalidateQueries({ queryKey: ['chat-channels', key] });
      setSelectedChannelId(res.data.id);
    },
    meta: { toast: { success: 'Channel created.' } },
  });

  const openDm = useMutation({
    mutationFn: () => chatApi.openDm(dmTarget!.offeringId, dmTarget!.userId),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ['chat-channels', key] });
      setSelectedChannelId(res.data.id);
    },
    meta: { toast: { error: 'Could not open a direct message.' } },
  });
  const dmKey = dmTarget ? `${dmTarget.offeringId}:${dmTarget.userId}` : '';
  const openedDmRef = useRef('');
  useEffect(() => {
    if (dmTarget && dmKey && openedDmRef.current !== dmKey) {
      openedDmRef.current = dmKey;
      openDm.mutate();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dmKey]);

  const channelLabel = (ch: ChatChannel) =>
    ch.kind === 'dm'
      ? dmTarget && ch.id === selectedChannelId
        ? dmTarget.name
        : 'Direct message'
      : `# ${ch.name}`;

  const canModerate = isStaff && activeChannel?.kind !== 'dm';

  if (channelsLoading) {
    return <div className="animate-pulse h-40 bg-gray-100 rounded-lg" />;
  }

  if (!isStaff && channels.length === 0 && !dmTarget) {
    return (
      <p className="text-sm text-gray-500 py-4">
        No chat channels are available for this course yet.
      </p>
    );
  }

  return (
    <div className="border border-gray-200 rounded-lg overflow-hidden">
      <div className="flex">
        {/* Channel sidebar */}
        <div className="w-44 shrink-0 border-r border-gray-200 bg-gray-50">
          <div className="px-3 py-2 text-xs font-semibold text-gray-500 uppercase tracking-wide">
            Channels
          </div>
          <ul>
            {channels.map((ch) => (
              <li key={ch.id}>
                <button
                  onClick={() => setSelectedChannelId(ch.id)}
                  className={`w-full text-left px-3 py-1.5 text-sm truncate ${
                    activeChannel?.id === ch.id
                      ? 'bg-blue-50 text-blue-700 font-medium'
                      : 'text-gray-700 hover:bg-gray-100'
                  }`}
                  aria-current={activeChannel?.id === ch.id ? 'true' : undefined}
                >
                  {channelLabel(ch)}
                </button>
              </li>
            ))}
          </ul>
          {isStaff && (
            <div className="p-2">
              <button
                onClick={() => setShowNewChannel(true)}
                className="w-full text-xs text-blue-600 hover:text-blue-800"
              >
                + New channel
              </button>
            </div>
          )}
        </div>

        {/* Message area */}
        <div className="flex-1 min-w-0 flex flex-col">
          {activeChannel ? (
            <>
              <div className="px-3 py-2 border-b border-gray-200 flex items-center justify-between">
                <div className="min-w-0">
                  <span className="text-sm font-semibold text-gray-800">
                    {channelLabel(activeChannel)}
                  </span>
                  <span className="ml-2 text-xs text-gray-400">
                    {activeChannel.kind === 'dm'
                      ? 'Private direct message'
                      : `${activeChannel.policy_display} · last 48h`}
                  </span>
                </div>
              </div>

              <div className="h-72 overflow-y-auto px-3 py-2 space-y-2" aria-live="polite">
                {messagesLoading ? (
                  <p className="text-sm text-gray-400 py-8 text-center">
                    Loading messages…
                  </p>
                ) : messages.length === 0 ? (
                  <p className="text-sm text-gray-400 py-8 text-center">
                    {activeChannel.kind === 'dm'
                      ? 'No messages yet. Say hello below.'
                      : 'No messages in the last 48 hours.'}
                  </p>
                ) : null}
                {messages.map((m) => {
                  const own = m.author === currentUserId;
                  return (
                    <div key={m.id} className="group text-sm flex items-start gap-2">
                      <Avatar
                        src={m.avatar_url}
                        firstName={m.author_name}
                        lastName=""
                        userId={m.author}
                        size="sm"
                        className="mt-0.5"
                      />
                      <div className="min-w-0 flex-1">
                        <span className="font-medium text-gray-800">
                          {m.author_name}
                          {m.author_role !== 'student' && (
                            <span className="ml-1 text-[10px] uppercase bg-blue-100 text-blue-700 rounded px-1 py-0.5 align-middle">
                              staff
                            </span>
                          )}
                        </span>
                        <span className="ml-2 text-xs text-gray-400">{formatTime(m.created_at)}</span>
                      {m.is_pinned && (
                        <span className="ml-1 text-[10px] text-amber-600" title="Pinned">📌</span>
                      )}
                        {m.is_deleted ? (
                          <p className="text-gray-400 italic">message deleted</p>
                        ) : (
                          <p className="text-gray-700 break-words whitespace-pre-wrap">{m.body}</p>
                        )}
                        {!m.is_deleted && (own || canModerate) && (
                          <span className="ml-2 opacity-0 group-hover:opacity-100 transition-opacity">
                            <button
                              onClick={() => deleteMessage.mutate(m.id)}
                              className="text-xs text-red-500 hover:text-red-700 mr-2"
                              aria-label={`Delete message from ${m.author_name}`}
                            >
                              delete
                            </button>
                            {canModerate && (
                              <button
                                onClick={() => pinMessage.mutate({ id: m.id, pinned: !m.is_pinned })}
                                className="text-xs text-gray-500 hover:text-gray-700"
                              >
                                {m.is_pinned ? 'unpin' : 'pin'}
                              </button>
                            )}
                          </span>
                        )}
                      </div>
                    </div>
                  );
                })}
                <div ref={messagesEndRef} />
              </div>

              <form
                className="border-t border-gray-200 p-2 flex gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (draft.trim()) sendMessage.mutate(draft);
                }}
              >
                <input
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  maxLength={4000}
                  placeholder={`Message ${channelLabel(activeChannel)}`}
                  className="flex-1 text-sm border border-gray-300 rounded px-2 py-1.5 focus:outline-none focus:ring-1 focus:ring-blue-500"
                  aria-label={`Message ${channelLabel(activeChannel)}`}
                />
                <button
                  type="submit"
                  disabled={!draft.trim() || sendMessage.isPending}
                  className="px-3 py-1.5 text-sm bg-blue-600 text-white rounded hover:bg-blue-700 disabled:opacity-50"
                >
                  Send
                </button>
              </form>
            </>
          ) : (
            <div className="p-4 text-sm text-gray-500">
              Select a channel to view the conversation.
            </div>
          )}
        </div>
      </div>

      {/* New channel modal */}
      {showNewChannel && (
        <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50" role="dialog" aria-modal="true" aria-label="New chat channel">
          <div className="bg-white rounded-lg p-4 w-80">
            <h3 className="text-sm font-semibold mb-3">New chat channel</h3>
            <label className="block text-xs text-gray-600 mb-1" htmlFor="chat-channel-name">Name</label>
            <input
              id="chat-channel-name"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              className="w-full border border-gray-300 rounded px-2 py-1.5 text-sm mb-3"
              maxLength={100}
            />
            <label className="block text-xs text-gray-600 mb-1" htmlFor="chat-channel-desc">Description (optional)</label>
            <input
              id="chat-channel-desc"
              value={newDescription}
              onChange={(e) => setNewDescription(e.target.value)}
              className="w-full border border-gray-300 rounded px-2 py-1.5 text-sm mb-3"
            />
            {offeringIds.length > 1 && (
              <>
                <label className="block text-xs text-gray-600 mb-1" htmlFor="chat-channel-offering">Offering</label>
                <select
                  id="chat-channel-offering"
                  value={newOfferingId ?? offeringIds[0]}
                  onChange={(e) => setNewOfferingId(Number(e.target.value))}
                  className="w-full border border-gray-300 rounded px-2 py-1.5 text-sm mb-3"
                >
                  {offeringIds.map((oid) => (
                    <option key={oid} value={oid}>Offering #{oid}</option>
                  ))}
                </select>
              </>
            )}
            <label className="block text-xs text-gray-600 mb-1" htmlFor="chat-channel-policy">Membership</label>
            <select
              id="chat-channel-policy"
              value={newPolicy}
              onChange={(e) => setNewPolicy(e.target.value as 'all_students' | 'selected_members')}
              className="w-full border border-gray-300 rounded px-2 py-1.5 text-sm mb-4"
            >
              <option value="all_students">All enrolled students</option>
              <option value="selected_members">Selected members only</option>
            </select>
            <div className="flex justify-end gap-2">
              <button onClick={() => setShowNewChannel(false)} className="text-sm px-3 py-1.5 text-gray-600">
                Cancel
              </button>
              <button
                onClick={() => newName.trim() && createChannel.mutate()}
                disabled={!newName.trim() || createChannel.isPending}
                className="text-sm px-3 py-1.5 bg-blue-600 text-white rounded hover:bg-blue-700 disabled:opacity-50"
              >
                Create
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
