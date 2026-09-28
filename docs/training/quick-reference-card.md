# AviatoLMS Quick Reference Card

*One-page printable reference for all user roles. Last updated: July 2026.*

---

## Common URL Patterns

| Path | Description | Access |
|---|---|---|
| `/login` | Sign in page | All users |
| `/` | Role-based dashboard | All authenticated users |
| `/courses` | Course catalog (admin/instructor view) | tenant_admin, instructor |
| `/courses/:id` | Course detail with offerings | tenant_admin, instructor |
| `/learning` | My Courses (student content view) | student |
| `/catalog` | Course catalog with self-enrollment | student |
| `/enrollments` | Enrollment management | tenant_admin |
| `/gradebook` | Gradebook (scoring grid, grades, components) | tenant_admin, instructor, student (view-only) |
| `/srs` | SRS Practice (flashcard decks & review) | All authenticated users |
| `/diagnostics` | Skill profiles and learning paths | All authenticated users |
| `/analytics` | Performance, cohort, instructor analytics | All authenticated users |
| `/ai` | AI Infrastructure (models, evaluations, flags) | tenant_admin only |
| `/announcements` | Course announcements | All authenticated users |
| `/reference` | Reference Data (institutions, departments, etc.) | tenant_admin only |
| `/bulk-import` | Bulk student CSV import | tenant_admin only |
| `/profile` | User profile and account settings | All authenticated users |
| `/tenant-admin/` | Django tenant admin panel (external link) | tenant_admin only |

---

## Role Permission Matrix

| Feature | tenant_admin | instructor | student | registrar | observer |
|---|---|---|---|---|---|
| Dashboard (admin view) | Y | -- | -- | -- | -- |
| Dashboard (instructor view) | -- | Y | -- | -- | -- |
| Dashboard (student view) | -- | -- | Y | -- | -- |
| View course catalog | Y | Y | Y (via /catalog) | Y | Y |
| Create courses | Y | Y (if flag enabled) | -- | -- | -- |
| Create course offerings | Y | Y (if flag enabled) | -- | -- | -- |
| Manage enrollments | Y | -- | -- | Y | -- |
| Self-enroll in courses | -- | -- | Y | -- | -- |
| Gradebook (view) | Y | Y | Y (own) | Y | Y |
| Gradebook (edit scores) | Y | Y | -- | -- | -- |
| Create SRS decks | Y | Y | -- | -- | -- |
| Practice SRS flashcards | Y | Y | Y | -- | -- |
| View diagnostics/skill profiles | Y | Y | Y (own) | -- | Y |
| View analytics (all) | Y | Y (own cohorts) | Y (own) | -- | Y |
| AI Infrastructure | Y | -- | -- | -- | -- |
| AI evaluation override | Y | -- | -- | -- | -- |
| Reference data management | Y | -- | -- | -- | -- |
| Bulk import students | Y | -- | -- | -- | -- |
| Manage announcements | Y | Y | -- | -- | -- |
| Edit own profile | Y | Y | Y | Y | Y |

---

## SM-2 Quality Rating Scale

Used in SRS Practice when reviewing flashcards.

| Rating | Label | Meaning |
|---|---|---|
| 0 | Complete Blackout | No recall at all |
| 1 | Incorrect (recalled after) | Wrong, but you recognized the answer |
| 2 | Incorrect (easy after) | Wrong, but the answer now seems obvious |
| 3 | Correct (with effort) | Right, but took significant mental effort |
| 4 | Correct (smooth) | Right, recalled smoothly |
| 5 | Perfect (effortless) | Right, instant and effortless recall |

**Key rule:** Ratings 3+ advance the interval; ratings 0-2 reset the card.

---

## CEFR Levels

| Level | Name | Rank |
|---|---|---|
| A1 | Beginner | 1 |
| A2 | Elementary | 2 |
| B1 | Intermediate | 3 |
| B2 | Upper Intermediate | 4 |
| C1 | Advanced | 5 |
| C2 | Proficient | 6 |

---

## Language Skills Assessed

| Skill | Code | Description |
|---|---|---|
| Reading | reading | Written text comprehension |
| Writing | writing | Essay and short-response composition |
| Listening | listening | Audio-based comprehension |
| Speaking | speaking | Recorded oral responses |
| Grammar | grammar | Grammar rule application |
| Vocabulary | vocabulary | Word knowledge and usage |

---

## SRS Deck Types

| Type | Content Structure | Example |
|---|---|---|
| Vocabulary | front/back + examples + image + audio | Word translation flashcards |
| Grammar | prompt/answer + explanation + examples | Fill-in-the-blank drills |
| Pronunciation | text/phonetic + audio prompt + tips | Word/phrase pronunciation practice |
| Custom | question/answer + notes | Instructor-created specialized content |

---

## Test Types

| Type | Purpose | Retakable? |
|---|---|---|
| Placement | Initial proficiency level assessment | Usually one attempt |
| Progress | Growth measurement during a course | Yes |
| Mock Exam | Standardized test practice | Yes |
| Diagnostic | Skill gap identification | Yes |

---

## Tenant Status Lifecycle

```
pending → creating → provisioning → active → (suspended via is_active=False) → deleted
                ↓
              failed (check logs, retry)
```

---

## Backup Commands Cheat Sheet

```bash
# Backup a single tenant
python manage.py backup_tenant <schema_name>

# Backup with custom output path
python manage.py backup_tenant <schema_name> --output-dir /backups/weekly/

# Backup with encryption
python manage.py backup_tenant <schema_name> --encrypt --gpg-recipient admin@org.com

# Backup all tenants
python manage.py backup_all_tenants

# Restore a tenant (dry run first!)
python manage.py restore_tenant /backups/schema_20260101_120000.sql.gz --dry-run

# Restore a tenant
python manage.py restore_tenant /backups/schema_20260101_120000.sql.gz

# Restore with table validation
python manage.py restore_tenant /backups/schema_20260101_120000.sql.gz --validate-table accounts_customuser

# Run migrations on a specific schema
python manage.py migrate_schemas --schema <schema_name>
```

---

## AI Infrastructure Quick Reference

| Tab | What It Shows |
|---|---|
| Evaluations | AI-scored submissions with confidence, latency, token usage; override form |
| Feature Flags | Per-capability ON/OFF toggles with scope and audit trail |
| Models | Registered AI models with provider, cost, latency stats, capabilities |
| Prompts | Prompt templates with variables, versions, and active status |
| Usage | Token usage log with cost, latency, success/failure, caching indicators |
| Model Cards | Transparency documentation: purpose, limitations, bias, compliance |

**AI defaults to OFF.** Enable each capability via Feature Flags before AI features will work.

---

## Common Troubleshooting

| Issue | Check |
|---|---|
| Can't log in | Verify email/password; check user is_active and tenant is_active; check correct subdomain URL |
| No SRS cards due | Normal -- SM-2 intervals increase with correct recall; wait for next review date |
| AI evaluations not appearing | Check Feature Flags at `/ai` are ON; verify models are active in Models tab |
| Backup fails | Verify pg_dump installed; schema name format valid; output dir writable; PGPASSWORD set |
| Restore fails | Always dry-run first; verify checksum; check GPG key available for encrypted backups |
| Learning path has no steps | Generate from a skill profile; ensure recommendation rules are active |
| Course not visible | Check enrollment status; confirm course offering is "open" and active |

---

## Support Contact

| Role | Contact |
|---|---|
| Platform issues (server, backups, tenants) | Platform Administrator: [INSERT EMAIL] |
| Course content, tests, grading questions | Your Instructor: [INSERT EMAIL] |
| Account access, password reset | Tenant Administrator: [INSERT EMAIL] |
| Technical bug reports | Support Desk: [INSERT EMAIL / URL] |
| Emergency (system down) | Emergency Line: [INSERT PHONE] |

---

## Keyboard Shortcuts

AviatoLMS currently does not implement custom keyboard shortcuts in the UI. Standard browser shortcuts apply:
- **Tab**: Navigate between form fields
- **Enter**: Submit forms
- **Escape**: Close modals (where supported)
- **Space**: Activate buttons/focused elements

---

*This card covers the most frequently referenced information. For detailed walkthroughs, see the full guides: Platform Administrator Guide, Instructor Guide, and Student Guide.*
