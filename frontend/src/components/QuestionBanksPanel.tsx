/**
 * Question Banks — INSTRUCTOR-COURSE-VIEW-SPEC §6 dialog entry point.
 *
 * P0b: the browse-only panel that used to live here is replaced by the
 * full QuestionBankManager (bank CRUD + question authoring for all 12
 * types). This wrapper keeps the dialog contract CourseDetail already
 * uses ({ onClose }) so the §6 entry point gains authoring without a
 * second implementation to drift.
 */
import { QuestionBankManager } from '@/components/tests/QuestionBankManager';

export function QuestionBanksPanel({ onClose }: { onClose: () => void }) {
  return <QuestionBankManager onClose={onClose} />;
}
