/**
 * Admin model configurations — defines columns, form fields, filters, and
 * relations for every model exposed in the admin frontend.
 *
 * Adding a new admin model = adding one entry here. No new components needed.
 */

/**
 * `searchable: false` / `sortable: false` on a model are not styling choices:
 * they mirror what the endpoint can actually do. DRF honours `?search=` only
 * when the view declares `filter_backends = [SearchFilter, …]` *and*
 * `search_fields`, and `?ordering=` only when it declares `OrderingFilter` —
 * settings.py defines no DEFAULT_FILTER_BACKENDS and DRF's own default is an
 * empty list, so an undeclared viewset silently ignores both. A table left with
 * the wrong flags renders a search input that filters nothing and column
 * headers that reorder nothing.
 *
 * Where each flag comes from (grep the named files to re-check):
 *   accounts/api/admin_views.py        — only AdminUserViewSet declares both
 *   accounts/api/enrollment_audit_views.py — declares both
 *   academic/api/views.py             — OrderingFilter on the CRUD viewsets;
 *                                       SearchFilter + search_fields only on
 *                                       courses, offerings, institutions,
 *                                       departments, programs, sessions, terms
 *   language/api/phase5_views.py      — the ai/* admin tables declare neither
 */
export interface FieldConfig {
  key: string;
  label: string;
  /**
   * Input kind rendered by GenericAdminTable's FormField:
   *   fk          → single select whose options come from `fkEndpoint`
   *   multiselect → checkbox list of `fkEndpoint` PKs (M2M, e.g. a group's
   *                 permissions); the value is an array of ids
   *   json        → JSON textarea for a JSONField holding a list/object
   *                 (e.g. PromptTemplate.variables); only parseable text is
   *                 propagated, blank omits the key
   * This union must stay in step with FormField — a type listed there but
   * missing here makes that branch unreachable (and fails `npm run build`).
   */
  type: 'text' | 'email' | 'number' | 'select' | 'checkbox' | 'textarea' | 'date' | 'datetime' | 'fk' | 'multiselect' | 'json';
  /** Options for select fields: [value, label] pairs. */
  options?: [string | number, string][];
  /** For FK fields: endpoint to fetch options from, and the label field in the response. */
  fkEndpoint?: string;
  fkLabel?: string;
  /** Whether the field is required in the form. */
  required?: boolean;
  /** Whether the field is read-only (shown in detail but not editable). */
  readOnly?: boolean;
  /** Placeholder text. */
  placeholder?: string;
  /** Default value for new records. */
  defaultValue?: any;
}

export interface ColumnConfig {
  key: string;
  label: string;
  /** Render function — defaults to toString(). */
  render?: (value: any, row: any) => React.ReactNode;
  /** Whether this column is sortable. */
  sortable?: boolean;
  /** Width class (e.g. 'w-32'). */
  width?: string;
}

export interface FilterConfig {
  key: string;
  label: string;
  type: 'select' | 'text';
  options?: [string | number, string][];
  endpoint?: string;
}

export interface ModelConfig {
  /** Unique model key. */
  key: string;
  /** Display name (singular). */
  label: string;
  /** Display name (plural). */
  labelPlural: string;
  /** API endpoint path (relative to /api). */
  endpoint: string;
  /** Table columns. */
  columns: ColumnConfig[];
  /** Form fields for create/edit. */
  fields: FieldConfig[];
  /** Optional filters above the table. */
  filters?: FilterConfig[];
  /** Field used as the display name in the title/header. */
  displayField?: string;
  /** Whether this model supports create. */
  canCreate?: boolean;
  /** Whether this model supports edit. */
  canEdit?: boolean;
  /** Whether this model supports delete. */
  canDelete?: boolean;
  /** Whether this is read-only (no create/edit/delete). */
  readOnly?: boolean;
  /**
   * Render the toolbar search box (default: yes). Set false only where the
   * endpoint cannot filter — DRF's SearchFilter silently ignores `?search=`
   * unless the view declares `search_fields`, so a box left on there accepts
   * input and filters nothing.
   */
  searchable?: boolean;
  /**
   * Whether the columns offer click-to-sort at all (default: yes). Combined
   * with each column's own `sortable`; set false where the endpoint has no
   * OrderingFilter support, so `?ordering=` cannot be honoured.
   */
  sortable?: boolean;
  /** Show an "Invite User" button (users only) posting to /auth/invite-user/. */
  inviteButton?: boolean;
  /** Group label for sidebar navigation. */
  group: string;
}

// ---------------------------------------------------------------------------
// Helper renderers
// ---------------------------------------------------------------------------

const boolRender = (v: any) => (
  <span className={v ? 'text-green-600' : 'text-neutral-500'}>{v ? '✓' : '—'}</span>
);

const dateRender = (v: any) => v ? new Date(v).toLocaleDateString() : '—';
const datetimeRender = (v: any) => v ? new Date(v).toLocaleString() : '—';

// Mirrors CustomUser.ROLE_CHOICES. `registrar`/`observer` were retired
// into `transcript_officer`/`guest` (docs/role_extract_for_reference.txt
// Part VII); course-level roles (TA, Grader, Course Builder, Facilitator,
// Live Session Host) are intentionally absent — they are assigned per
// course on the roster, not here.
const ROLE_OPTIONS: [string, string][] = [
  ['platform_admin', 'System Administrator'],
  ['institution_admin', 'Institution Administrator'],
  ['compliance_officer', 'Compliance Officer'],
  ['ai_administrator', 'AI Administrator'],
  ['transcript_officer', 'Transcript Officer'],
  ['training_coordinator', 'Training Coordinator'],
  ['course_admin', 'Course Admin'],
  ['user_admin', 'User Admin'],
  ['chief_flight_instructor', 'Chief Flight Instructor'],
  ['examiner', 'Examiner'],
  ['instructor', 'Instructor'],
  // TOE accountable posts (P3 D1), seeded by migration 0022.
  ['accountable_manager', 'Accountable Manager'],
  ['head_of_training', 'Head of Training'],
  ['quality_manager', 'Quality Manager'],
  ['examination_manager', 'Examination Manager'],
  ['chief_instructor', 'Chief Instructor'],
  ['assessor', 'Assessor'],
  ['invigilator', 'Invigilator'],
  ['auditor', 'Auditor'],
  ['student', 'Learner (Student)'],
  ['guest', 'Guest'],
];

const STATUS_OPTIONS: [string, string][] = [
  ['active', 'Active'],
  ['inactive', 'Inactive'],
  ['dropped', 'Dropped'],
  ['completed', 'Completed'],
  ['waitlisted', 'Waitlisted'],
];

const COURSE_LEVEL_OPTIONS: [string, string][] = [
  ['remedial', 'Remedial'],
  ['undergraduate', 'Undergraduate'],
  ['graduate', 'Graduate'],
  ['doctoral', 'Doctoral'],
  ['professional', 'Professional'],
];

// Mirrors academic.models.institution.Program.PROGRAM_TYPE_CHOICES
const PROGRAM_TYPE_OPTIONS: [string, string][] = [
  ['certificate', 'Certificate'],
  ['diploma', 'Diploma'],
  ['associate', 'Associate Degree'],
  ['bachelor', "Bachelor's Degree"],
  ['master', "Master's Degree"],
  ['doctorate', 'Doctorate'],
  ['professional', 'Professional'],
  ['non_degree', 'Non-Degree'],
  ['cbta', 'CBTA-Based'],
];

const OFFERING_STATUS_OPTIONS: [string, string][] = [
  ['draft', 'Draft'],
  ['open', 'Open'],
  ['closed', 'Closed'],
  ['cancelled', 'Cancelled'],
];

const GRADING_STATE_OPTIONS: [string, string][] = [
  ['draft', 'Draft'],
  ['published', 'Published'],
  ['corrected', 'Corrected'],
  ['final', 'Final'],
];

// Must mirror GradingScale.SCALE_TYPE_CHOICES on the backend
// (academic/models/institution.py) — 'numeric' was never a valid value.
const SCALE_TYPE_OPTIONS: [string, string][] = [
  ['letter', 'Letter'],
  ['percentage', 'Percentage'],
  ['pass_fail', 'Pass/Fail'],
  ['competence', 'Competence (Competent / Not Yet Competent)'],
  ['custom', 'Custom'],
];

const CONTENT_TYPE_OPTIONS: [string, string][] = [
  ['lesson', 'Lesson'],
  ['quiz', 'Quiz'],
  ['assignment', 'Assignment'],
  ['resource', 'Resource'],
  ['video', 'Video'],
  ['link', 'Link'],
];

const REQUEST_TYPE_OPTIONS: [string, string][] = [
  ['add', 'Add'],
  ['drop', 'Drop'],
];

const REQUEST_STATUS_OPTIONS: [string, string][] = [
  ['pending', 'Pending'],
  ['approved', 'Approved'],
  ['denied', 'Denied'],
];

const SCORE_STATUS_OPTIONS: [string, string][] = [
  ['pending', 'Pending'],
  ['graded', 'Graded'],
  ['moderated', 'Moderated'],
  ['disputed', 'Disputed'],
];

// ---------------------------------------------------------------------------
// Model Configurations
// ---------------------------------------------------------------------------

/**
 * Option sets owned by the ai app (ai/models.py), so the forms below post the
 * values the backend actually validates.
 */
const CAPABILITY_OPTIONS: [string, string][] = [
  ['writing_scoring', 'Writing Evaluation & Scoring'],
  ['writing_feedback', 'Writing Feedback Generation'],
  ['speech_transcription', 'Speech-to-Text Transcription'],
  ['pronunciation_assessment', 'Pronunciation Assessment'],
  ['fluency_analysis', 'Speech Fluency Analysis'],
  ['grammar_analysis', 'Grammar & Vocabulary Analysis'],
  ['essay_generation', 'Essay Generation (non-scoring)'],
];

const AI_SCOPE_OPTIONS: [string, string][] = [
  ['tenant', 'Per Tenant'],
  ['course', 'Per Course'],
  ['assessment', 'Per Assessment'],
];

/**
 * The ai app's Django-admin tables (ai/admin.py), served by
 * `language.api.urls` under /api/ai/*. Appended to BOTH consoles — see
 * `buildModels` in adminModules.tsx.
 *
 * `readOnly` mirrors each viewset's base class rather than taste: AIModel,
 * AIEvaluationResult, AIUsageLog and ModelCard are ReadOnlyModelViewSet, so a
 * Create button would only 405. PromptTemplate and AIFeatureFlag are full
 * ModelViewSets and stay editable.
 */
export const AI_ADMIN_MODELS: ModelConfig[] = [
  {
    key: 'aiModels',
    label: 'AI Model',
    labelPlural: 'AI Models',
    endpoint: 'ai/models',
    searchable: false,
    sortable: false,
    group: 'AI Services',
    readOnly: true,
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'model_id', label: 'Model ID', sortable: true },
      { key: 'display_name', label: 'Display Name', sortable: true },
      { key: 'provider', label: 'Provider', sortable: true },
      { key: 'deployment_status', label: 'Status', sortable: true },
      { key: 'version', label: 'Version', sortable: true },
      { key: 'is_default', label: 'Default', render: boolRender },
    ],
    fields: [
      { key: 'model_id', label: 'Model ID', type: 'text', readOnly: true },
      { key: 'display_name', label: 'Display Name', type: 'text', readOnly: true },
      { key: 'provider', label: 'Provider', type: 'text', readOnly: true },
      { key: 'version', label: 'Version', type: 'text', readOnly: true },
      { key: 'deployment_status', label: 'Status', type: 'text', readOnly: true },
    ],
    displayField: 'display_name',
  },
  {
    key: 'aiPrompts',
    label: 'Prompt Template',
    labelPlural: 'Prompt Templates',
    endpoint: 'ai/prompts',
    searchable: false,
    sortable: false,
    group: 'AI Services',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'name', label: 'Name', sortable: true },
      { key: 'capability', label: 'Capability', sortable: true },
      { key: 'version', label: 'Version', sortable: true },
      { key: 'is_active', label: 'Active', render: boolRender },
      { key: 'created_at', label: 'Created', render: datetimeRender, sortable: true },
    ],
    fields: [
      { key: 'name', label: 'Name', type: 'text', required: true },
      { key: 'description', label: 'Description', type: 'textarea' },
      { key: 'capability', label: 'Capability', type: 'select', options: CAPABILITY_OPTIONS, required: true },
      { key: 'template_body', label: 'Template', type: 'textarea', required: true },
      // PromptTemplate.render() substitutes exactly the names listed here — an
      // empty list ships the raw `{placeholder}` text to the model, so this is
      // the field that makes a template created here actually renderable.
      {
        key: 'variables',
        label: 'Variables (JSON list)',
        type: 'json',
        placeholder: '["student_name", "course_title"]',
      },
      { key: 'version', label: 'Version', type: 'text' },
      { key: 'is_active', label: 'Active', type: 'checkbox', defaultValue: true },
    ],
    displayField: 'name',
  },
  {
    key: 'aiEvaluations',
    label: 'AI Evaluation',
    labelPlural: 'AI Evaluations',
    endpoint: 'ai/evaluations',
    searchable: false,
    sortable: false,
    group: 'AI Services',
    readOnly: true,
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'evaluation_type', label: 'Type', sortable: true },
      { key: 'score', label: 'Score' },
      { key: 'status', label: 'Status', sortable: true },
      { key: 'confidence_score', label: 'Confidence' },
      { key: 'created_at', label: 'Created', render: datetimeRender, sortable: true },
    ],
    fields: [
      { key: 'evaluation_type', label: 'Type', type: 'text', readOnly: true },
      { key: 'score', label: 'Score', type: 'number', readOnly: true },
      { key: 'status', label: 'Status', type: 'text', readOnly: true },
      { key: 'feedback_text', label: 'Feedback', type: 'textarea', readOnly: true },
    ],
    displayField: 'evaluation_type',
  },
  {
    key: 'aiFeatureFlags',
    label: 'AI Capability Flag',
    labelPlural: 'AI Capability Flags',
    endpoint: 'ai/feature-flags',
    searchable: false,
    sortable: false,
    group: 'AI Services',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'scope', label: 'Scope', sortable: true },
      { key: 'scope_id', label: 'Scope ID' },
      { key: 'capability', label: 'Capability', sortable: true },
      { key: 'enabled', label: 'Enabled', render: boolRender },
      { key: 'changed_at', label: 'Changed', render: datetimeRender, sortable: true },
    ],
    fields: [
      { key: 'scope', label: 'Scope', type: 'select', options: AI_SCOPE_OPTIONS, required: true },
      { key: 'scope_id', label: 'Scope ID', type: 'number', required: true },
      { key: 'capability', label: 'Capability', type: 'select', options: CAPABILITY_OPTIONS, required: true },
      { key: 'enabled', label: 'Enabled', type: 'checkbox', defaultValue: false },
      { key: 'reason', label: 'Reason', type: 'textarea' },
    ],
    displayField: 'capability',
  },
  {
    key: 'aiUsage',
    label: 'AI Usage Entry',
    labelPlural: 'AI Usage & Cost',
    endpoint: 'ai/usage',
    searchable: false,
    sortable: false,
    group: 'AI Services',
    readOnly: true,
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'capability', label: 'Capability', sortable: true },
      { key: 'input_tokens', label: 'Input Tokens' },
      { key: 'output_tokens', label: 'Output Tokens' },
      { key: 'latency_ms', label: 'Latency (ms)' },
      { key: 'cost', label: 'Cost' },
      { key: 'success', label: 'Success', render: boolRender },
      { key: 'created_at', label: 'When', render: datetimeRender, sortable: true },
    ],
    fields: [
      { key: 'capability', label: 'Capability', type: 'text', readOnly: true },
      { key: 'cost', label: 'Cost', type: 'number', readOnly: true },
      { key: 'error_type', label: 'Error Type', type: 'text', readOnly: true },
    ],
    displayField: 'capability',
  },
  {
    key: 'aiModelCards',
    label: 'Model Card',
    labelPlural: 'Model Cards',
    endpoint: 'ai/model-cards',
    searchable: false,
    sortable: false,
    group: 'AI Services',
    readOnly: true,
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'purpose', label: 'Purpose' },
      { key: 'human_oversight_required', label: 'Human Oversight', render: boolRender },
      { key: 'reviewed_by_legal', label: 'Legal Review', render: boolRender },
      { key: 'reviewed_by_privacy', label: 'Privacy Review', render: boolRender },
      { key: 'published_at', label: 'Published', render: dateRender, sortable: true },
    ],
    fields: [
      { key: 'purpose', label: 'Purpose', type: 'textarea', readOnly: true },
      { key: 'limitations', label: 'Limitations', type: 'textarea', readOnly: true },
      { key: 'bias_analysis', label: 'Bias Analysis', type: 'textarea', readOnly: true },
    ],
    displayField: 'purpose',
  },
];

export const SUPER_ADMIN_MODELS: ModelConfig[] = [
  {
    key: 'users',
    label: 'User',
    labelPlural: 'Users',
    endpoint: 'admin/users',
    group: 'Access Control',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'staff_id', label: 'Staff ID', sortable: true },
      { key: 'email', label: 'Email', sortable: true },
      { key: 'first_name', label: 'First Name', sortable: true },
      { key: 'last_name', label: 'Last Name', sortable: true },
      { key: 'role', label: 'Role', sortable: true, render: (v) => <span className="capitalize">{v?.replace('_', ' ')}</span> },
      { key: 'is_staff', label: 'Staff', render: boolRender },
      { key: 'is_active', label: 'Active', render: boolRender },
      { key: 'is_superuser', label: 'Superuser', render: boolRender },
      { key: 'last_login', label: 'Last Login', render: datetimeRender, sortable: true },
    ],
    fields: [
      { key: 'staff_id', label: 'Staff ID', type: 'text', required: true, placeholder: 'e.g. EMP001' },
      { key: 'email', label: 'Email', type: 'email', required: true },
      { key: 'password', label: 'Password', type: 'text', required: true, placeholder: 'Min 8 characters' },
      { key: 'first_name', label: 'First Name', type: 'text', required: true },
      { key: 'last_name', label: 'Last Name', type: 'text', required: true },
      { key: 'phone_number', label: 'Phone', type: 'text' },
      { key: 'role', label: 'Role', type: 'select', options: ROLE_OPTIONS, required: true },
      { key: 'is_active', label: 'Active', type: 'checkbox', defaultValue: true },
      { key: 'is_staff', label: 'Staff', type: 'checkbox', defaultValue: false },
      { key: 'is_superuser', label: 'Superuser', type: 'checkbox', defaultValue: false },
      { key: 'is_global_user', label: 'Global User', type: 'checkbox', defaultValue: false },
    ],
    displayField: 'email',
  },
  // The per-tenant "Tenant" table that used to sit here is gone on purpose:
  // its endpoint (`admin/tenants`) has not existed since tenancy became a
  // settings-level switch (settings.py — "These replace what used to live on
  // the per-tenant Tenant row"), so the surface could only ever render an empty
  // table, and no catalog entry ever offered it. Re-introducing organization
  // provisioning means adding a real endpoint first.
  {
    key: 'groups',
    label: 'Group',
    labelPlural: 'Groups',
    endpoint: 'admin/groups',
    searchable: false,
    sortable: false,
    group: 'Access Control',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'name', label: 'Name', sortable: true },
      { key: 'permissions_count', label: 'Permissions', sortable: true },
    ],
    fields: [
      { key: 'name', label: 'Name', type: 'text', required: true },
      // GroupSerializer accepts `permissions` as a list of PKs on create and
      // patch, so the checkboxes are the write path for group permissions
      // (the table's `permissions_count` column is its read side).
      {
        key: 'permissions',
        label: 'Permissions',
        type: 'multiselect',
        fkEndpoint: 'admin/permissions',
        fkLabel: 'name',
      },
    ],
    displayField: 'name',
  },
  {
    key: 'permissions',
    label: 'Permission',
    labelPlural: 'Permissions',
    endpoint: 'admin/permissions',
    searchable: false,
    sortable: false,
    group: 'Access Control',
    readOnly: true,
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'name', label: 'Name', sortable: true },
      { key: 'codename', label: 'Codename', sortable: true },
      { key: 'content_type_display', label: 'Content Type', sortable: true },
    ],
    fields: [
      { key: 'name', label: 'Name', type: 'text', readOnly: true },
      { key: 'codename', label: 'Codename', type: 'text', readOnly: true },
      { key: 'content_type_display', label: 'Content Type', type: 'text', readOnly: true },
    ],
    displayField: 'name',
  },
];

/**
 * The academic/institution catalog. Named for the tenant→institution rename
 * (accounts migrations 0020) — this is the list `adminModules.tsx` imports as
 * `CONSOLE_MODELS.institution`; the old `TENANT_ADMIN_MODELS` name was left
 * behind unused, which is why the institution console rendered no tables.
 */
export const INSTITUTION_ADMIN_MODELS: ModelConfig[] = [
  // -- Users --
  {
    key: 'users',
    label: 'User',
    labelPlural: 'Users',
    endpoint: 'admin/users',
    group: 'Access Control',
    inviteButton: true,
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'staff_id', label: 'Staff ID', sortable: true },
      { key: 'email', label: 'Email', sortable: true },
      { key: 'first_name', label: 'First Name', sortable: true },
      { key: 'last_name', label: 'Last Name', sortable: true },
      { key: 'role', label: 'Role', sortable: true, render: (v) => <span className="capitalize">{v?.replace('_', ' ')}</span> },
      { key: 'is_staff', label: 'Staff', render: boolRender },
      { key: 'is_active', label: 'Active', render: boolRender },
      { key: 'last_login', label: 'Last Login', render: datetimeRender, sortable: true },
    ],
    fields: [
      { key: 'staff_id', label: 'Staff ID', type: 'text', required: true },
      { key: 'email', label: 'Email', type: 'email', required: true },
      { key: 'password', label: 'Password', type: 'text', required: true },
      { key: 'first_name', label: 'First Name', type: 'text', required: true },
      { key: 'last_name', label: 'Last Name', type: 'text', required: true },
      { key: 'phone_number', label: 'Phone', type: 'text' },
      { key: 'role', label: 'Role', type: 'select', options: ROLE_OPTIONS, required: true },
      { key: 'is_active', label: 'Active', type: 'checkbox', defaultValue: true },
      { key: 'is_staff', label: 'Staff', type: 'checkbox', defaultValue: false },
    ],
    displayField: 'email',
  },
  // -- Reference Data --
  {
    key: 'institutions',
    label: 'Institution',
    labelPlural: 'Institutions',
    endpoint: 'institutions',
    group: 'Reference Data',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'name', label: 'Name', sortable: true },
      { key: 'short_name', label: 'Short Name', sortable: true },
      { key: 'is_active', label: 'Active', render: boolRender },
      { key: 'created_at', label: 'Created', render: dateRender },
    ],
    fields: [
      { key: 'name', label: 'Name', type: 'text', required: true },
      { key: 'short_name', label: 'Short Name', type: 'text', required: true },
      { key: 'is_active', label: 'Active', type: 'checkbox', defaultValue: true },
    ],
    displayField: 'name',
  },
  {
    key: 'departments',
    label: 'Department',
    labelPlural: 'Departments',
    endpoint: 'departments',
    group: 'Reference Data',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'name', label: 'Name', sortable: true },
      { key: 'code', label: 'Code', sortable: true },
      { key: 'institution', label: 'Institution', render: (v) => v?.name || v },
      { key: 'created_at', label: 'Created', render: dateRender },
    ],
    fields: [
      { key: 'name', label: 'Name', type: 'text', required: true },
      { key: 'code', label: 'Code', type: 'text', required: true },
      { key: 'institution', label: 'Institution', type: 'fk', fkEndpoint: 'institutions', fkLabel: 'name' },
    ],
    displayField: 'name',
  },
  {
    key: 'programs',
    label: 'Program',
    labelPlural: 'Programs',
    endpoint: 'programs',
    group: 'Reference Data',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'name', label: 'Name', sortable: true },
      { key: 'code', label: 'Code', sortable: true },
      { key: 'department', label: 'Department', render: (v) => v?.name || v },
      { key: 'program_type', label: 'Type', sortable: true },
      { key: 'total_credits_required', label: 'Credits Req.' },
      { key: 'is_active', label: 'Active', render: boolRender },
    ],
    fields: [
      { key: 'name', label: 'Name', type: 'text', required: true },
      { key: 'code', label: 'Code', type: 'text', required: true },
      { key: 'institution', label: 'Institution', type: 'fk', fkEndpoint: 'institutions', fkLabel: 'name', required: true },
      { key: 'department', label: 'Department', type: 'fk', fkEndpoint: 'departments', fkLabel: 'name' },
      { key: 'program_type', label: 'Type', type: 'select', options: PROGRAM_TYPE_OPTIONS, required: true },
      { key: 'total_credits_required', label: 'Credits Required', type: 'number' },
      { key: 'is_active', label: 'Active', type: 'checkbox', defaultValue: true },
    ],
    displayField: 'name',
  },
  {
    key: 'sessions',
    label: 'Academic Session',
    labelPlural: 'Academic Sessions',
    endpoint: 'sessions',
    group: 'Reference Data',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'name', label: 'Name', sortable: true },
      { key: 'code', label: 'Code', sortable: true },
      { key: 'institution', label: 'Institution', render: (v) => v?.name || v },
      { key: 'start_date', label: 'Start', render: dateRender },
      { key: 'end_date', label: 'End', render: dateRender },
      { key: 'is_current', label: 'Current', render: boolRender },
    ],
    fields: [
      { key: 'name', label: 'Name', type: 'text', required: true },
      { key: 'code', label: 'Code', type: 'text', required: true },
      { key: 'institution', label: 'Institution', type: 'fk', fkEndpoint: 'institutions', fkLabel: 'name' },
      { key: 'start_date', label: 'Start Date', type: 'date' },
      { key: 'end_date', label: 'End Date', type: 'date' },
      { key: 'is_current', label: 'Current', type: 'checkbox' },
    ],
    displayField: 'name',
  },
  {
    key: 'terms',
    label: 'Term',
    labelPlural: 'Terms',
    endpoint: 'terms',
    group: 'Reference Data',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'name', label: 'Name', sortable: true },
      { key: 'code', label: 'Code', sortable: true },
      { key: 'session', label: 'Session', render: (v) => v?.name || v },
      { key: 'term_type', label: 'Type' },
      { key: 'start_date', label: 'Start', render: dateRender },
      { key: 'end_date', label: 'End', render: dateRender },
      { key: 'registration_open', label: 'Reg. Open', render: boolRender },
    ],
    fields: [
      { key: 'name', label: 'Name', type: 'text', required: true },
      { key: 'code', label: 'Code', type: 'text', required: true },
      { key: 'session', label: 'Session', type: 'fk', fkEndpoint: 'sessions', fkLabel: 'name' },
      { key: 'term_type', label: 'Type', type: 'text' },
      { key: 'start_date', label: 'Start Date', type: 'date' },
      { key: 'end_date', label: 'End Date', type: 'date' },
      { key: 'registration_open', label: 'Registration Open', type: 'checkbox' },
    ],
    displayField: 'name',
  },
  // -- Grading --
  {
    key: 'gradingScales',
    label: 'Grading Scale',
    labelPlural: 'Grading Scales',
    endpoint: 'grading-scales',
    searchable: false,
    group: 'Grading',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'name', label: 'Name', sortable: true },
      { key: 'institution', label: 'Institution', render: (v) => v?.name || v },
      { key: 'scale_type', label: 'Type', sortable: true },
      { key: 'is_default', label: 'Default', render: boolRender },
      { key: 'created_at', label: 'Created', render: dateRender },
    ],
    fields: [
      { key: 'name', label: 'Name', type: 'text', required: true },
      { key: 'institution', label: 'Institution', type: 'fk', fkEndpoint: 'institutions', fkLabel: 'name' },
      { key: 'description', label: 'Description', type: 'textarea' },
      { key: 'scale_type', label: 'Type', type: 'select', options: SCALE_TYPE_OPTIONS },
      { key: 'is_default', label: 'Default for institution (clears other defaults)', type: 'checkbox' },
    ],
    displayField: 'name',
  },
  {
    key: 'gradePoints',
    label: 'Grade Point',
    labelPlural: 'Grade Points',
    endpoint: 'grade-points',
    searchable: false,
    group: 'Grading',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'letter_grade', label: 'Letter Grade', sortable: true },
      { key: 'grade_point', label: 'Grade Point', sortable: true },
      { key: 'min_percentage', label: 'Min %' },
      { key: 'max_percentage', label: 'Max %' },
      { key: 'grading_scale', label: 'Scale', render: (v) => v?.name || v },
      { key: 'is_passing', label: 'Passing', render: boolRender },
      { key: 'sort_order', label: 'Order' },
    ],
    fields: [
      { key: 'grading_scale', label: 'Grading Scale', type: 'fk', fkEndpoint: 'grading-scales', fkLabel: 'name', required: true },
      { key: 'letter_grade', label: 'Band Label', type: 'text', required: true, placeholder: "e.g. A+, Pass, Competent" },
      { key: 'grade_point', label: 'Grade Point', type: 'number', required: true, placeholder: 'e.g. 4.0' },
      { key: 'min_percentage', label: 'Min %', type: 'number' },
      { key: 'max_percentage', label: 'Max %', type: 'number' },
      { key: 'is_passing', label: 'Passing band', type: 'checkbox' },
      { key: 'sort_order', label: 'Sort Order', type: 'number', defaultValue: 0 },
    ],
    displayField: 'letter_grade',
  },
  // -- Courses --
  {
    key: 'courses',
    label: 'Course',
    labelPlural: 'Courses',
    endpoint: 'courses',
    group: 'Courses & Content',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'code', label: 'Code', sortable: true },
      { key: 'title', label: 'Title', sortable: true },
      { key: 'department', label: 'Department', render: (v) => v?.name || v },
      { key: 'credits', label: 'Credits' },
      { key: 'level', label: 'Level', render: (v) => <span className="capitalize">{v}</span> },
      { key: 'is_active', label: 'Active', render: boolRender },
    ],
    fields: [
      { key: 'code', label: 'Code', type: 'text', required: true, placeholder: 'e.g. CS101' },
      { key: 'title', label: 'Title', type: 'text', required: true },
      { key: 'institution', label: 'Institution', type: 'fk', fkEndpoint: 'institutions', fkLabel: 'name', required: true },
      { key: 'department', label: 'Department', type: 'fk', fkEndpoint: 'departments', fkLabel: 'name' },
      { key: 'credits', label: 'Credits', type: 'number', defaultValue: 3 },
      { key: 'level', label: 'Level', type: 'select', options: COURSE_LEVEL_OPTIONS, defaultValue: 'undergraduate' },
      { key: 'grading_scale', label: 'Grading Scale', type: 'fk', fkEndpoint: 'grading-scales', fkLabel: 'name' },
      { key: 'description', label: 'Description', type: 'textarea' },
      { key: 'learning_objectives', label: 'Learning Objectives', type: 'textarea' },
    ],
    displayField: 'code',
  },
  {
    key: 'offerings',
    label: 'Course Offering',
    labelPlural: 'Course Offerings',
    endpoint: 'offerings',
    group: 'Courses & Content',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'course_code', label: 'Course', render: (_v, row) => row?.course_code || row?.course?.code || '—' },
      { key: 'section', label: 'Section', sortable: true },
      { key: 'term_name', label: 'Term', render: (_v, row) => row?.term_name || row?.term?.name || '—' },
      { key: 'instructor', label: 'Instructor', render: (v) => (typeof v === 'object' && v) ? `${v.first_name} ${v.last_name}` : (v ? `#${v}` : '—') },
      { key: 'status', label: 'Status', render: (v) => (
        <span className={`px-2 py-0.5 rounded-full text-xs ${v === 'open' ? 'bg-green-50 text-green-700' : 'bg-neutral-100 text-neutral-600'}`}>{v}</span>
      )},
      { key: 'capacity', label: 'Capacity' },
      { key: 'schedule_days', label: 'Schedule', render: (v, row) => (v && row?.schedule_start_time) ? `${v} ${String(row.schedule_start_time).slice(0,5)}–${String(row.schedule_end_time || '').slice(0,5)}` : (v || '—') },
      { key: 'location', label: 'Location', render: (v) => v || '—' },
    ],
    fields: [
      { key: 'course', label: 'Course', type: 'fk', fkEndpoint: 'courses', fkLabel: 'code', required: true },
      { key: 'term', label: 'Term', type: 'fk', fkEndpoint: 'terms', fkLabel: 'name', required: true },
      { key: 'section', label: 'Section', type: 'text', required: true, placeholder: 'e.g. 01' },
      { key: 'instructor', label: 'Instructor', type: 'fk', fkEndpoint: 'admin/users', fkLabel: 'email' },
      { key: 'status', label: 'Status', type: 'select', options: OFFERING_STATUS_OPTIONS, defaultValue: 'draft' },
      { key: 'capacity', label: 'Capacity', type: 'number', defaultValue: 30 },
      { key: 'schedule_days', label: 'Schedule Days', type: 'text', placeholder: 'e.g. MWF' },
      { key: 'schedule_start_time', label: 'Start Time', type: 'text', placeholder: 'e.g. 09:00' },
      { key: 'schedule_end_time', label: 'End Time', type: 'text', placeholder: 'e.g. 10:30' },
      { key: 'location', label: 'Location', type: 'text' },
    ],
    displayField: 'section',
  },
  {
    key: 'modules',
    label: 'Course Module',
    labelPlural: 'Course Modules',
    endpoint: 'modules',
    searchable: false,
    group: 'Courses & Content',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'title', label: 'Title', sortable: true },
      { key: 'course', label: 'Course', render: (v) => v?.code || v },
      { key: 'order', label: 'Order', sortable: true },
      { key: 'is_published', label: 'Published', render: boolRender },
    ],
    fields: [
      { key: 'title', label: 'Title', type: 'text', required: true },
      { key: 'course', label: 'Course', type: 'fk', fkEndpoint: 'courses', fkLabel: 'code', required: true },
      { key: 'description', label: 'Description', type: 'textarea' },
      { key: 'order', label: 'Order', type: 'number', defaultValue: 0 },
      { key: 'is_published', label: 'Published', type: 'checkbox' },
    ],
    displayField: 'title',
  },
  {
    key: 'contentItems',
    label: 'Content Item',
    labelPlural: 'Content Items',
    endpoint: 'content-items',
    searchable: false,
    group: 'Courses & Content',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'title', label: 'Title', sortable: true },
      { key: 'module', label: 'Module', render: (v) => v?.title || v },
      { key: 'content_type', label: 'Type', sortable: true },
      { key: 'order', label: 'Order', sortable: true },
      { key: 'is_published', label: 'Published', render: boolRender },
    ],
    fields: [
      { key: 'title', label: 'Title', type: 'text', required: true },
      { key: 'module', label: 'Module', type: 'fk', fkEndpoint: 'modules', fkLabel: 'title', required: true },
      { key: 'content_type', label: 'Type', type: 'select', options: CONTENT_TYPE_OPTIONS, required: true },
      { key: 'content_body', label: 'Content', type: 'textarea' },
      { key: 'order', label: 'Order', type: 'number', defaultValue: 0 },
      { key: 'is_published', label: 'Published', type: 'checkbox' },
    ],
    displayField: 'title',
  },
  {
    key: 'courseVersions',
    label: 'Course Version',
    labelPlural: 'Course Versions',
    endpoint: 'course-versions',
    searchable: false,
    group: 'Courses & Content',
    readOnly: true,
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'course', label: 'Course', render: (v) => v?.code || v },
      { key: 'version_number', label: 'Version', sortable: true },
      { key: 'state', label: 'State' },
      { key: 'created_by', label: 'Created By', render: (v) => v ? `${v.first_name} ${v.last_name}` : '—' },
      { key: 'created_at', label: 'Created', render: datetimeRender, sortable: true },
    ],
    fields: [],
    displayField: 'version_number',
  },
  // -- Enrollments --
  {
    key: 'enrollments',
    label: 'Enrollment',
    labelPlural: 'Enrollments',
    endpoint: 'enrollments',
    searchable: false,
    group: 'Enrollment & Grades',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'student', label: 'Student', render: (v) => v?.get_full_name || v?.email || v },
      { key: 'course_offering', label: 'Offering', render: (v) => v?.course?.code ? `${v.course.code} — ${v.section}` : v },
      { key: 'status', label: 'Status', sortable: true, render: (v) => (
        <span className={`px-2 py-0.5 rounded-full text-xs ${v === 'active' ? 'bg-green-50 text-green-700' : 'bg-neutral-100 text-neutral-600'}`}>{v}</span>
      )},
      { key: 'enrollment_source', label: 'Source' },
      { key: 'enrolled_at', label: 'Enrolled', render: datetimeRender, sortable: true },
    ],
    fields: [
      { key: 'student', label: 'Student', type: 'fk', fkEndpoint: 'admin/users', fkLabel: 'email', required: true },
      { key: 'course_offering', label: 'Course Offering', type: 'fk', fkEndpoint: 'offerings', fkLabel: 'section', required: true },
      { key: 'status', label: 'Status', type: 'select', options: STATUS_OPTIONS, defaultValue: 'active' },
      { key: 'enrollment_source', label: 'Source', type: 'text' },
    ],
    displayField: 'status',
  },
  {
    key: 'enrollmentAudits',
    label: 'Enrollment Audit',
    labelPlural: 'Enrollment Audits',
    endpoint: 'admin/enrollment-audits',
    group: 'Enrollment & Grades',
    readOnly: true,
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'student_name', label: 'Student', sortable: true },
      { key: 'course_code', label: 'Course', sortable: true },
      { key: 'action', label: 'Action', sortable: true, render: (v) => <span className="capitalize">{v}</span> },
      { key: 'prior_status', label: 'Prior Status' },
      { key: 'new_status', label: 'New Status' },
      { key: 'actor_name', label: 'Actor' },
      { key: 'timestamp', label: 'Timestamp', render: datetimeRender, sortable: true },
    ],
    fields: [],
    displayField: 'action',
  },
  {
    key: 'addDropRequests',
    label: 'Add/Drop Request',
    labelPlural: 'Add/Drop Requests',
    endpoint: 'add-drop-requests',
    searchable: false,
    group: 'Enrollment & Grades',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'student', label: 'Student', render: (v) => v?.email || v },
      { key: 'course_offering', label: 'Offering', render: (v) => v?.course?.code || v },
      { key: 'request_type', label: 'Type', sortable: true, render: (v) => <span className="capitalize">{v}</span> },
      { key: 'status', label: 'Status', sortable: true, render: (v) => (
        <span className={`px-2 py-0.5 rounded-full text-xs ${v === 'approved' ? 'bg-green-50 text-green-700' : v === 'denied' ? 'bg-red-50 text-red-700' : 'bg-yellow-50 text-yellow-700'}`}>{v}</span>
      )},
      { key: 'created_at', label: 'Created', render: datetimeRender, sortable: true },
    ],
    fields: [
      { key: 'student', label: 'Student', type: 'fk', fkEndpoint: 'admin/users', fkLabel: 'email', required: true },
      { key: 'course_offering', label: 'Course Offering', type: 'fk', fkEndpoint: 'offerings', fkLabel: 'section', required: true },
      { key: 'request_type', label: 'Type', type: 'select', options: REQUEST_TYPE_OPTIONS, required: true },
      { key: 'status', label: 'Status', type: 'select', options: REQUEST_STATUS_OPTIONS, required: true },
      { key: 'reason', label: 'Reason', type: 'textarea' },
    ],
    displayField: 'request_type',
  },
  // -- Gradebook --
  {
    key: 'assessmentComponents',
    label: 'Assessment Component',
    labelPlural: 'Assessment Components',
    endpoint: 'assessment-components',
    searchable: false,
    group: 'Enrollment & Grades',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'name', label: 'Name', sortable: true },
      { key: 'course_offering', label: 'Offering', render: (v) => v?.course?.code || v },
      { key: 'max_score', label: 'Max Score' },
      { key: 'weight', label: 'Weight %' },
      { key: 'order', label: 'Order' },
    ],
    fields: [
      { key: 'name', label: 'Name', type: 'text', required: true, placeholder: 'e.g. Midterm Exam' },
      { key: 'course_offering', label: 'Course Offering', type: 'fk', fkEndpoint: 'offerings', fkLabel: 'section', required: true },
      { key: 'description', label: 'Description', type: 'textarea' },
      { key: 'max_score', label: 'Max Score', type: 'number', defaultValue: 100 },
      { key: 'weight', label: 'Weight %', type: 'number', defaultValue: 100 },
      { key: 'order', label: 'Order', type: 'number', defaultValue: 0 },
    ],
    displayField: 'name',
  },
  {
    key: 'scoreEntries',
    label: 'Score Entry',
    labelPlural: 'Score Entries',
    endpoint: 'score-entries',
    searchable: false,
    group: 'Enrollment & Grades',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'student_name', label: 'Student', sortable: true },
      { key: 'component_name', label: 'Component', sortable: true },
      { key: 'earned_score', label: 'Score' },
      { key: 'status', label: 'Status', render: (v) => <span className="capitalize">{v}</span> },
      { key: 'is_moderated', label: 'Moderated', render: boolRender },
      { key: 'graded_at', label: 'Graded', render: datetimeRender },
    ],
    fields: [
      { key: 'student', label: 'Student', type: 'fk', fkEndpoint: 'admin/users', fkLabel: 'email', required: true },
      { key: 'component', label: 'Component', type: 'fk', fkEndpoint: 'assessment-components', fkLabel: 'name', required: true },
      { key: 'earned_score', label: 'Score', type: 'number', required: true },
      { key: 'status', label: 'Status', type: 'select', options: SCORE_STATUS_OPTIONS, defaultValue: 'pending' },
      { key: 'notes', label: 'Notes', type: 'textarea' },
    ],
    displayField: 'earned_score',
  },
  {
    key: 'gradeRecords',
    label: 'Grade Record',
    labelPlural: 'Grade Records',
    endpoint: 'grade-records',
    searchable: false,
    group: 'Enrollment & Grades',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'student_name', label: 'Student', sortable: true },
      { key: 'course_code', label: 'Course', sortable: true },
      { key: 'total_score', label: 'Total Score' },
      { key: 'letter_grade', label: 'Grade' },
      { key: 'state', label: 'State', render: (v) => <span className="capitalize">{v}</span> },
      { key: 'version', label: 'Version' },
      { key: 'published_at', label: 'Published', render: datetimeRender },
    ],
    fields: [
      { key: 'student', label: 'Student', type: 'fk', fkEndpoint: 'admin/users', fkLabel: 'email', required: true },
      { key: 'course_offering', label: 'Course Offering', type: 'fk', fkEndpoint: 'offerings', fkLabel: 'section', required: true },
      { key: 'total_score', label: 'Total Score', type: 'number' },
      { key: 'letter_grade', label: 'Letter Grade', type: 'text' },
      { key: 'state', label: 'State', type: 'select', options: GRADING_STATE_OPTIONS, defaultValue: 'draft' },
      { key: 'correction_reason', label: 'Correction Reason', type: 'textarea' },
    ],
    displayField: 'letter_grade',
  },
];
