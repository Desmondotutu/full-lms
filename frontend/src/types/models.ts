export interface Course {
  id: number;
  institution: number;
  department: number | null;
  code: string;
  title: string;
  description: string;
  learning_objectives: string;
  credits: number;
  level: string;
  grading_scale: number | null;
  is_active: boolean;
  progress_tracking_enabled?: boolean;
  created_at: string;
  updated_at: string;
}

export interface CourseListEntry {
  id: number;
  code: string;
  title: string;
  credits: number;
  level: string;
  institution_name: string;
  department_name: string;
  is_active: boolean;
  favorited?: boolean;
  /**
   * Banner for the card, taken from the course's representative offering
   * (academic/api/course_serializers.CourseListSerializer). Images live on
   * CourseOffering, so a course with several sections surfaces the newest
   * one that actually has a banner.
   */
  banner_image?: string | null;
  banner_alt_text?: string;
  banner_is_decorative?: boolean;
  /** Programme category (AMT/AVM/…) for catalogue browsing (P3 A9). */
  program?: number | null;
  program_code?: string | null;
  program_name?: string | null;
  /** Course theme of the representative offering (P3 H6b). */
  theme_color?: string;
  banner_style?: 'gradient' | 'solid' | 'image';
  section?: string | null;
  term_name?: string | null;
  offering_count?: number;
  viewer_is_member?: boolean;
}

export interface CourseOffering {
  id: number;
  course: number;
  course_code: string;
  course_title: string;
  term: number;
  term_name: string;
  section: string;
  instructor: number | null;
  instructor_name?: string | null;
  /**
   * The requesting user's own role in *this section* — `"instructor"`,
   * `"ta"`, `"student"`, … — or empty when the section is not theirs.
   * A course view uses it to open the section the viewer teaches or attends
   * instead of the first row of the list.
   */
  viewer_role?: string;
  status: string;
  capacity: number;
  waitlist_capacity: number;
  schedule_days: string;
  schedule_start_time: string | null;
  schedule_end_time: string | null;
  location: string;
  banner_image?: string | null;
  banner_alt_text?: string;
  banner_is_decorative?: boolean;
  course_image?: string | null;
  course_image_alt_text?: string;
  course_image_is_decorative?: boolean;
  roster_visible_to_students?: boolean;
  /** Per-course theme (P3 H6b): #RRGGBB, blank = platform brand. */
  theme_color?: string;
  banner_style?: 'gradient' | 'solid' | 'image';
  self_enrollment_enabled?: boolean;
  requires_access_code?: boolean;
  enrollment_count: number;
  created_at: string;
  updated_at: string;
}

export interface GroupSet {
  id: number;
  offering: number;
  name: string;
  enroll_type: 'manual' | 'random' | 'self_enrollment';
  max_group_size: number | null;
  self_enroll_from: string | null;
  self_enroll_until: string | null;
  is_active: boolean;
  groups: Array<{
    id: number;
    group_set: number;
    name: string;
    description: string;
    member_count: number;
    memberships: Array<{
      id: number;
      enrollment: number;
      student_name: string;
      student_id: number;
      avatar_url?: string | null;
      is_me?: boolean;
    }>;
  }>;
}

export interface CourseModule {
  id: number;
  course: number;
  parent?: number | null;
  depth?: number;
  title: string;
  description: string;
  order: number;
  is_published: boolean;
  content_count: number;
  created_at: string;
  updated_at: string;
  /** CON-01..02 — container type (folder | learning_module). */
  container_type?: 'folder' | 'learning_module';
  thumbnail?: string | null;
  forced_sequence?: boolean;
  /** DA-03 — module-level progress tracking toggle. */
  progress_tracking_enabled?: boolean;
}

export interface ContentItem {
  id: number;
  module: number;
  title: string;
  content_type: string;
  content_url: string;
  content_text: string;
  body?: string;
  video_url?: string;
  external_url?: string;
  document?: string | null;
  source_provider?: string;
  source_mime_type?: string;
  blocks?: any[];
  learning_object?: number | null;
  learning_object_title?: string | null;
  learning_object_version?: number | null;
  source_collection_file?: number | null;
  knowledge_check_stats?: Record<
    string,
    { attempts: number; students_attempted: number; students_completed: number }
  > | null;
  order: number;
  duration_minutes: number | null;
  is_published: boolean;
  created_at: string;
  updated_at: string;
}

export interface Enrollment {
  id: number;
  student: number;
  student_name: string;
  avatar_url?: string | null;
  course_offering: number;
  course_code: string;
  course_title: string;
  status: 'active' | 'dropped' | 'completed' | 'incomplete' | 'waitlisted';
  role: string;
  enrollment_source: string;
  enrolled_at: string;
  dropped_at: string | null;
  completed_at: string | null;
  updated_at: string;
}

export interface AddDropRequest {
  id: number;
  student: number;
  student_name: string;
  course_offering: number;
  course_code: string;
  request_type: 'add' | 'drop';
  status: 'pending' | 'approved' | 'denied' | 'cancelled';
  reason: string;
  reviewed_by: number | null;
  review_notes: string;
  reviewed_at: string | null;
  created_at: string;
}

export interface AssessmentComponent {
  id: number;
  course_offering: number;
  name: string;
  description: string;
  max_score: string;
  weight: string;
  order: number;
  created_at: string;
  updated_at: string;
}

export interface ScoreEntry {
  id: number;
  student: number;
  student_name: string;
  avatar_url?: string | null;
  component: number;
  component_name: string;
  earned_score: string | null;
  status: string;
  notes: string;
  is_moderated: boolean;
  moderated_by: number | null;
  moderated_at: string | null;
  graded_by: number | null;
  graded_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface GradeRecord {
  id: number;
  student: number;
  student_name: string;
  course_offering: number;
  course_code: string;
  total_score: string;
  letter_grade: string;
  grading_scale_name: string;
  state: string;
  version: number;
  corrected_from: number | null;
  correction_reason: string;
  published_at: string | null;
  published_by: number | null;
  created_at: string;
  updated_at: string;
}

export interface GradingScale {
  id: number;
  institution: number;
  name: string;
  description: string;
  scale_type: 'letter' | 'percentage' | 'pass_fail' | 'competence' | 'custom';
  is_default: boolean;
  grade_points: GradePoint[];
  created_at: string;
  updated_at: string;
}

export interface GradePoint {
  id: number;
  grading_scale: number;
  letter_grade: string;
  grade_point: string;
  min_percentage: string;
  max_percentage: string;
  is_passing?: boolean;
  sort_order: number;
}

export interface PlatformInfo {
  organization_name: string;
  logo_url: string | null;
  brand_color: string;
  features: {
    allow_instructor_course_creation: boolean;
    sso_enabled?: boolean;
    sso_label?: string;
  };
  /**
   * Catalogue authority for the current caller, decided server-side
   * (accounts.api.views.platform_info → academic.services.course_access).
   * Optional because an older response omits it; consumers fall back to
   * their own role check rather than assuming false, so a stale API cannot
   * silently hide an admin's button.
   */
  permissions?: {
    can_create_courses: boolean;
    can_delete_courses: boolean;
  };
}

export interface Profile {
  bio: string;
  job_title: string;
  pronouns: string;
  phone_number_secondary: string;
  timezone: string;
  website_url: string;
  linkedin_url: string;
  office_location: string;
  avatar: string | null;
  avatar_url: string | null;
  /** GLOBAL-VIEWS-SPEC §2 — Additional / Contact / Job information. */
  pronunciation?: string;
  gender?: string;
  middle_name?: string;
  education_level?: string;
  business_fax?: string;
  company?: string;
  department?: string;
  address?: string;
  date_of_birth?: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface User {
  id: number;
  email: string;
  first_name: string;
  last_name: string;
  /** Primary role — what the UI labels the person as. */
  role: string;
  /**
   * Every system role held, primary first, retired slugs already resolved
   * (accounts.api.serializers.UserSerializer.all_roles). Navigation is
   * built from this set, not from `role`, so a Student who is also a
   * Compliance Officer sees both surfaces — the Union Rule in
   * docs/role_extract_for_reference.txt Part I §1.1.
   */
  all_roles?: string[];
  /**
   * Effective permission strings (role union + explicit CustomRole
   * grants; accounts.api.serializers.UserSerializer.permissions).
   * Menus/routes for explicitly granted desks (hospitality, inventory,
   * AI configuration) gate on these, not only on role slugs.
   */
  permissions?: string[];
  staff_id: string;
  avatar_url?: string | null;
  profile?: Profile;
}

export interface Institution {
  id: number;
  name: string;
  short_name: string;
  description: string;
  email: string;
  phone: string;
  website: string;
  address: string;
  primary_color: string;
  max_credit_hours_per_term: number;
  min_credit_hours_full_time: number;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface Department {
  id: number;
  institution: number;
  institution_name: string;
  name: string;
  code: string;
  description: string;
  head: number | null;
  head_name: string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface Program {
  id: number;
  institution: number;
  institution_name: string;
  department: number | null;
  department_name: string;
  name: string;
  code: string;
  program_type: string;
  description: string;
  total_credits_required: number;
  core_credits_required: number;
  elective_credits_required: number;
  min_terms: number;
  max_terms: number;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface AcademicSession {
  id: number;
  institution: number;
  institution_name: string;
  name: string;
  code: string;
  start_date: string;
  end_date: string;
  is_current: boolean;
  is_active: boolean;
  term_count: number;
  created_at: string;
}

export interface Term {
  id: number;
  session: number;
  session_name: string;
  name: string;
  code: string;
  term_type: string;
  start_date: string;
  end_date: string;
  registration_open: string;
  registration_close: string;
  add_deadline: string;
  drop_deadline: string;
  grade_submission_deadline: string;
  is_active: boolean;
  is_registration_open: boolean;
  can_add_courses: boolean;
  can_drop_courses: boolean;
  created_at: string;
}

export interface Announcement {
  id: number;
  tenant_wide: boolean;
  course_offering: number | null;
  course_code: string;
  title: string;
  body: string;
  author: number;
  author_name: string;
  is_pinned: boolean;
  is_published: boolean;
  published_at: string | null;
  publish_at: string | null;
  send_email_copy: boolean;
  notifications_sent_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ChatChannel {
  id: number;
  offering: number;
  name: string;
  description: string;
  membership_policy: 'all_students' | 'selected_members';
  kind?: 'channel' | 'dm';
  policy_display: string;
  offering_label: string;
  is_active: boolean;
  created_by: number | null;
  created_by_name: string;
  member_count: number;
  message_count: number;
  created_at: string;
  updated_at: string;
}

export interface ChatMessage {
  id: number;
  channel: number;
  author: number;
  author_name: string;
  author_role: string;
  avatar_url: string | null;
  body: string;
  is_pinned: boolean;
  is_deleted: boolean;
  deleted_by: number | null;
  created_at: string;
}

export interface TeachingAssignment {
  id: number;
  offering: number;
  offering_label: string;
  user: number;
  user_name: string;
  user_email: string;
  avatar_url: string | null;
  role: 'instructor' | 'course_builder' | 'ta' | 'assistant' | 'examiner' | 'grader' | 'guest';
  role_display: string;
  assigned_by: number | null;
  assigned_by_name: string;
  assigned_at: string;
}

export interface ScoringGridCell {
  student_id: number;
  student_name: string;
  component_id: number;
  component_name: string;
  earned_score: string | null;
  status: string;
}

export interface BulkScoresPayload {
  offering_id: number;
  scores: Array<{
    student_id: number;
    component_id: number;
    earned_score: string;
  }>;
}

export interface StudentCourse {
  enrollment_id: number;
  course_id: number;
  course_code: string;
  course_title: string;
  offering_id: number;
  section: string;
  instructor_name: string | null;
  schedule: string;
  location: string;
  progress_tracking_enabled?: boolean;
  modules: Array<{
    id: number;
    title: string;
    description?: string;
    order: number;
    parent?: number | null;
    container_type?: 'folder' | 'learning_module';
    forced_sequence?: boolean;
    progress_tracking_enabled?: boolean;
    content_items: Array<{
      id: number;
      title: string;
      content_type: string;
      order: number;
      is_formative?: boolean;
      locked?: boolean;
      lock_reason?: string;
      progress_status?: 'not_started' | 'started' | 'completed';
    }>;
  }>;
}

export interface ContentProgressEntry {
  id: number;
  content_item: number;
  enrollment: number;
  status: 'not_started' | 'started' | 'completed';
  started_at: string | null;
  completed_at: string | null;
}

export interface ProgressMatrixRow {
  enrollment_id: number;
  student_id: number;
  student_name: string;
  cells: Array<'not_started' | 'started' | 'completed'>;
  completed: number;
  total: number;
}

export interface ProgressMatrix {
  offering_id: number;
  items: Array<{ id: number; title: string; module: string }>;
  rows: ProgressMatrixRow[];
}

export interface AvailabilityRule {
  id: number;
  content_item: number;
  rule_type: 'date' | 'performance' | 'sequence' | 'user' | 'group';
  params: Record<string, unknown>;
  description: string;
  created_at: string;
  updated_at: string;
}

export interface AccessibilityIssue {
  severity: 'error' | 'warning' | 'info';
  code: string;
  message: string;
  selector?: string;
  line?: number;
  fix?: string;
}

export interface AccessibilityReport {
  id: number;
  content_item: number;
  check_type: 'html' | 'document';
  score: number;
  issues: AccessibilityIssue[];
  suggestions: AccessibilityIssue[];
  checked_at: string;
  checked_by: number | null;
  checked_by_name: string | null;
  has_errors: boolean;
  error_count: number;
  warning_count: number;
}

export interface AlternativeFormat {
  format: string;
  label: string;
  available: boolean;
  reason?: string;
}

export interface AlternativeFormatsResponse {
  content_item: number;
  content_type: string;
  title: string;
  formats: AlternativeFormat[];
}

export interface StudentPreviewCourse extends Omit<StudentCourse, 'enrollment_id'> {
  course_id: number;
  preview?: boolean;
}

export interface MyCoursesResponse {
  role: string;
  enrolled_courses: StudentCourse[];
  student_preview?: StudentPreviewCourse;
}
