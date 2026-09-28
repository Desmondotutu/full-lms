import { useState, useRef, useCallback, useEffect } from 'react';
import apiClient from '@/api/client';

interface AudioRecorderProps {
  attemptId: number;
  sectionId: number;
  maxDurationSeconds?: number;
  onUploadComplete?: (uploadId: string) => void;
  onError?: (error: Error) => void;
}

type RecorderState = 'idle' | 'requesting' | 'recording' | 'paused' | 'uploading' | 'processing' | 'done' | 'error';

const CHUNK_SIZE_MS = 1000;  // emit a chunk every second
const MIME_TYPE = 'audio/webm;codecs=opus';

export function AudioRecorder({
  attemptId,
  sectionId,
  maxDurationSeconds = 300,  // 5 min default
  onUploadComplete,
  onError,
}: AudioRecorderProps) {
  const [state, setState] = useState<RecorderState>('idle');
  const [elapsed, setElapsed] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [uploadId, setUploadId] = useState<string | null>(null);
  const [chunksSent, setChunksSent] = useState(0);

  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const timerRef = useRef<ReturnType<typeof setInterval> | undefined>(undefined);
  const chunksRef = useRef<Blob[]>([]);

  // ── Generate upload ID on mount ──────────────────────────────────────
  useEffect(() => {
    setUploadId(crypto.randomUUID());
    return () => stopRecording();
  }, []);

  // ── Elapsed timer ────────────────────────────────────────────────────
  useEffect(() => {
    if (state === 'recording') {
      timerRef.current = setInterval(() => {
        setElapsed((prev) => {
          if (prev + 1 >= maxDurationSeconds) {
            stopRecording();
            return maxDurationSeconds;
          }
          return prev + 1;
        });
      }, 1000);
    }
    return () => {
      if (timerRef.current) clearInterval(timerRef.current);
    };
  }, [state, maxDurationSeconds]);

  // ── Upload a single chunk ────────────────────────────────────────────
  const uploadChunk = useCallback(
    async (chunk: Blob, chunkIndex: number) => {
      const formData = new FormData();
      formData.append('upload_id', uploadId!);
      formData.append('chunk_index', String(chunkIndex));
      formData.append('attempt_id', String(attemptId));
      formData.append('section_id', String(sectionId));
      formData.append('mime_type', MIME_TYPE);
      formData.append('chunk', chunk, `chunk_${chunkIndex}.webm`);
      formData.append('browser', (navigator as any).userAgentData?.brands?.[0]?.brand ?? '');
      formData.append('browser_version', (navigator as any).userAgentData?.brands?.[0]?.version ?? '');
      formData.append('os_name', (navigator as any).userAgentData?.platform ?? '');
      formData.append('device_type', /Mobi|Android/i.test(navigator.userAgent) ? 'mobile' : 'desktop');

      await apiClient.post('/audio/chunk/', formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });

      setChunksSent((prev) => prev + 1);
    },
    [uploadId, attemptId, sectionId],
  );

  // ── Finalize upload ──────────────────────────────────────────────────
  const finalizeUpload = useCallback(
    async (totalChunks: number) => {
      await apiClient.post('/audio/finalize/', {
        upload_id: uploadId,
        total_chunks: totalChunks,
      });
      setState('processing');
      onUploadComplete?.(uploadId!);
    },
    [uploadId, onUploadComplete],
  );

  // ── Start recording ──────────────────────────────────────────────────
  const startRecording = useCallback(async () => {
    try {
      setState('requesting');
      setError(null);

      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;

      // Check supported MIME type
      const mimeType = MediaRecorder.isTypeSupported(MIME_TYPE) ? MIME_TYPE : 'audio/webm';

      const recorder = new MediaRecorder(stream, { mimeType });
      mediaRecorderRef.current = recorder;

      let chunkIndex = 0;

      recorder.ondataavailable = async (event) => {
        if (event.data.size > 0) {
          const idx = chunkIndex++;
          chunksRef.current.push(event.data);
          try {
            await uploadChunk(event.data, idx);
          } catch (err) {
            setError(`Upload failed at chunk ${idx}: ${(err as Error).message}`);
            setState('error');
            onError?.(err as Error);
          }
        }
      };

      recorder.onstop = async () => {
        // Send accumulated chunks if any remain
        if (chunksRef.current.length > 0) {
          await finalizeUpload(chunksRef.current.length);
        }
      };

      recorder.start(CHUNK_SIZE_MS);
      setState('recording');
      setElapsed(0);
      setChunksSent(0);
    } catch (err) {
      setError(
        err instanceof DOMException && err.name === 'NotAllowedError'
          ? 'Microphone access denied. Please allow microphone permissions in your browser settings.'
          : `Failed to start recording: ${(err as Error).message}`,
      );
      setState('error');
      onError?.(err as Error);
    }
  }, [uploadChunk, finalizeUpload, onError]);

  // ── Stop recording ───────────────────────────────────────────────────
  const stopRecording = useCallback(() => {
    if (mediaRecorderRef.current && mediaRecorderRef.current.state !== 'inactive') {
      mediaRecorderRef.current.stop();
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    }
    setState((prev) => {
      if (prev === 'recording') return 'uploading';
      return prev;
    });
  }, []);

  // ── Format time ──────────────────────────────────────────────────────
  const formatTime = (seconds: number) => {
    const m = Math.floor(seconds / 60);
    const s = seconds % 60;
    return `${m}:${s.toString().padStart(2, '0')}`;
  };

  return (
    <div className="bg-white border border-neutral-200 rounded-lg p-6">
      {/* State display */}
      <div className="flex items-center gap-4 mb-4">
        {/* Record button */}
        {state === 'idle' && (
          <button
            onClick={startRecording}
            className="flex items-center gap-2 px-6 py-3 bg-red-600 text-white font-medium rounded-full hover:bg-red-700 transition-colors shadow-lg"
          >
            <span className="w-3 h-3 bg-white rounded-full animate-pulse" />
            Start Recording
          </button>
        )}

        {state === 'requesting' && (
          <div className="flex items-center gap-2 text-sm text-neutral-500 animate-pulse">
            Requesting microphone access...
          </div>
        )}

        {state === 'recording' && (
          <>
            <button
              onClick={stopRecording}
              className="flex items-center gap-2 px-6 py-3 bg-neutral-800 text-white font-medium rounded-full hover:bg-neutral-900 transition-colors"
            >
              <span className="w-3 h-3 bg-red-500 rounded-full" />
              Stop Recording
            </button>
            <div className="flex items-center gap-2">
              <span className="inline-block w-2 h-2 bg-red-500 rounded-full animate-pulse" />
              <span className="text-lg font-mono text-neutral-700 tabular-nums">
                {formatTime(elapsed)}
              </span>
              <span className="text-sm text-neutral-500">/ {formatTime(maxDurationSeconds)}</span>
            </div>
          </>
        )}

        {state === 'uploading' && (
          <div className="flex items-center gap-2 text-sm text-blue-600">
            <div className="w-4 h-4 border-2 border-blue-200 border-t-blue-600 rounded-full animate-spin" />
            Uploading {chunksSent} chunks...
          </div>
        )}

        {state === 'processing' && (
          <div className="flex items-center gap-2 text-sm text-primary-600">
            <div className="w-4 h-4 border-2 border-primary-200 border-t-primary-600 rounded-full animate-spin" />
            Processing audio...
          </div>
        )}

        {state === 'done' && (
          <div className="flex items-center gap-2 text-sm text-green-600">
            <span>✓</span> Recording saved
          </div>
        )}
      </div>

      {/* Progress bar */}
      {state === 'recording' && (
        <div className="mb-3">
          <div className="h-2 bg-neutral-200 rounded-full overflow-hidden">
            <div
              className="h-full bg-red-500 rounded-full transition-all duration-1000"
              style={{ width: `${(elapsed / maxDurationSeconds) * 100}%` }}
            />
          </div>
        </div>
      )}

      {/* Chunk progress */}
      {(state === 'uploading' || state === 'processing') && (
        <div className="mb-3">
          <div className="h-2 bg-neutral-200 rounded-full overflow-hidden">
            <div
              className="h-full bg-primary-500 rounded-full transition-all"
              style={{ width: state === 'processing' ? '100%' : '50%' }}
            />
          </div>
          <p className="text-xs text-neutral-500 mt-1">
            {state === 'processing'
              ? 'Transcoding and optimizing audio...'
              : `${chunksSent} chunks uploaded`}
          </p>
        </div>
      )}

      {/* Error display */}
      {error && state === 'error' && (
        <div className="p-3 bg-red-50 border border-red-200 rounded-md text-sm text-red-700">
          <p className="font-medium">Error</p>
          <p>{error}</p>
          <button
            onClick={() => {
              setError(null);
              setState('idle');
              setChunksSent(0);
            }}
            className="mt-2 text-red-600 hover:text-red-800 underline"
          >
            Try again
          </button>
        </div>
      )}

      {/* Browser compatibility note */}
      <p className="text-xs text-neutral-500 mt-4">
        Records in Opus codec (WebM). Supported on Chrome, Firefox, Edge, and Safari 14+.
        Max {formatTime(maxDurationSeconds)}.
      </p>
    </div>
  );
}
