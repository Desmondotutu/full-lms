/**
 * Admin model configurations — defines columns, form fields, filters, and
 * relations for every model exposed in the admin frontend.
 *
 * Adding a new admin model = adding one entry here. No new components needed.
 */

export interface FieldConfig {
  key: string;
  label: string;
  type: 'text' | 'email' | 'number' | 'select' | 'checkbox' | 'textarea' | 'date' | 'datetime' | 'fk';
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
  ['tenant_admin', 'Tenant Administrator'],
  ['compliance_officer', 'Compliance Officer'],
  ['ai_administrator', 'AI Administrator'],
  ['transcript_officer', 'Transcript Officer'],
  ['training_coordinator', 'Training Coordinator'],
  ['course_admin', 'Course Admin'],
  ['user_admin', 'User Admin'],
  ['chief_flight_instructor', 'Chief Flight Instructor'],
  ['examiner', 'Examiner'],
  ['instructor', 'Instructor'],
  ['student', 'Student'],
  ['guest', 'Guest'],
];

const STATUS_OPTIONS: [string, string][] = [
  ['active', 'Active'],
  ['inactive', 'Inactive'],
  ['dropped', 'Dropped'],
  ['completed', 'Completed'],
  ['waitlisted', 'Waitlisted'],
];

const EDITION_OPTIONS: [string, string][] = [
  ['starter', 'Starter'],
  ['professional', 'Professional'],
  ['institutional', 'Institutional'],
  ['enterprise', 'Enterprise'],
];

const TENANT_STATUS_OPTIONS: [string, string][] = [
  ['pending', 'Pending'],
  ['creating', 'Creating'],
  ['provisioning', 'Provisioning'],
  ['active', 'Active'],
  ['failed', 'Failed'],
];

const COURSE_LEVEL_OPTIONS: [string, string][] = [
  ['remedial', 'Remedial'],
  ['undergraduate', 'Undergraduate'],
  ['graduate', 'Graduate'],
  ['doctoral', 'Doctoral'],
  ['professional', 'Professional'],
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

const SCALE_TYPE_OPTIONS: [string, string][] = [
  ['letter', 'Letter'],
  ['numeric', 'Numeric'],
  ['pass_fail', 'Pass/Fail'],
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
  {
    key: 'tenants',
    label: 'Tenant',
    labelPlural: 'Tenants',
    endpoint: 'admin/tenants',
    group: 'Platform',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'organization_name', label: 'Organization', sortable: true },
      { key: 'subdomain', label: 'Subdomain', sortable: true },
      { key: 'organization_email', label: 'Email' },
      { key: 'edition', label: 'Edition', sortable: true, render: (v) => <span className="capitalize">{v}</span> },
      { key: 'status', label: 'Status', sortable: true, render: (v) => (
        <span className={`px-2 py-0.5 rounded-full text-xs ${v === 'active' ? 'bg-green-50 text-green-700' : v === 'failed' ? 'bg-red-50 text-red-700' : 'bg-yellow-50 text-yellow-700'}`}>{v}</span>
      )},
      { key: 'is_active', label: 'Active', render: boolRender },
      { key: 'created_at', label: 'Created', render: dateRender, sortable: true },
    ],
    fields: [
      { key: 'subdomain', label: 'Subdomain', type: 'text', required: true, placeholder: 'e.g. demo' },
      { key: 'organization_name', label: 'Organization Name', type: 'text', required: true },
      { key: 'organization_email', label: 'Email', type: 'email' },
      { key: 'first_name', label: 'Contact First Name', type: 'text' },
      { key: 'last_name', label: 'Contact Last Name', type: 'text' },
      { key: 'phone_number', label: 'Phone', type: 'text' },
      { key: 'edition', label: 'Edition', type: 'select', options: EDITION_OPTIONS, defaultValue: 'starter' },
      { key: 'status', label: 'Status', type: 'select', options: TENANT_STATUS_OPTIONS, defaultValue: 'pending' },
      { key: 'is_active', label: 'Active', type: 'checkbox', defaultValue: true },
      { key: 'allow_instructor_course_creation', label: 'Allow Instructor Course Creation', type: 'checkbox', defaultValue: false },
    ],
    displayField: 'organization_name',
  },
  {
    key: 'groups',
    label: 'Group',
    labelPlural: 'Groups',
    endpoint: 'admin/groups',
    group: 'Access Control',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'name', label: 'Name', sortable: true },
      { key: 'permissions_count', label: 'Permissions', sortable: true },
    ],
    fields: [
      { key: 'name', label: 'Name', type: 'text', required: true },
    ],
    displayField: 'name',
  },
];

export const TENANT_ADMIN_MODELS: ModelConfig[] = [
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
      { key: 'department', label: 'Department', type: 'fk', fkEndpoint: 'departments', fkLabel: 'name' },
      { key: 'program_type', label: 'Type', type: 'text' },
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
      { key: 'is_default', label: 'Default', type: 'checkbox' },
    ],
    displayField: 'name',
  },
  {
    key: 'gradePoints',
    label: 'Grade Point',
    labelPlural: 'Grade Points',
    endpoint: 'grade-points',
    group: 'Grading',
    columns: [
      { key: 'id', label: 'ID', sortable: true, width: 'w-16' },
      { key: 'letter_grade', label: 'Letter Grade', sortable: true },
      { key: 'grade_point', label: 'Grade Point', sortable: true },
      { key: 'min_percentage', label: 'Min %' },
      { key: 'max_percentage', label: 'Max %' },
      { key: 'grading_scale', label: 'Scale', render: (v) => v?.name || v },
      { key: 'sort_order', label: 'Order' },
    ],
    fields: [
      { key: 'grading_scale', label: 'Grading Scale', type: 'fk', fkEndpoint: 'grading-scales', fkLabel: 'name', required: true },
      { key: 'letter_grade', label: 'Letter Grade', type: 'text', required: true, placeholder: 'e.g. A+' },
      { key: 'grade_point', label: 'Grade Point', type: 'number', required: true, placeholder: 'e.g. 4.0' },
      { key: 'min_percentage', label: 'Min %', type: 'number' },
      { key: 'max_percentage', label: 'Max %', type: 'number' },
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
