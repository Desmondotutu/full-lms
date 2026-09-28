# AviatoLMS Instructor Guide

## Overview

As an instructor on AviatoLMS, you create and manage language tests, build SRS decks, review AI-generated evaluations, interpret diagnostic results, and track student progress through analytics. This guide covers all instructor workflows using the actual UI pages available at your tenant's URL.

**Your role:** `instructor` -- you have access to the Dashboard, Courses, Gradebook, SRS Practice, Diagnostics, Analytics, and Announcements pages. You do not have access to Reference Data, Bulk Import, or the AI Infrastructure page (those are tenant_admin only).

---

## Getting Started

### Logging In

1. Go to your institution's AviatoLMS URL (e.g., `https://springfield-high.yourdomain.com`).
2. Enter your email and password on the login page.
3. After authenticating, you land on the **Instructor Dashboard** showing your teaching overview.

### Instructor Dashboard Overview

At `/`, you see:
- **Welcome message** with your name
- **My Courses** and **Active Students** stat cards
- **My Course Offerings** list: each card shows course code, course title, section, term, enrollment count, capacity, schedule, and location
- **My Students** list: each student enrolled in your courses with their name, course code, and enrollment status

### Navigation Sidebar

Your sidebar includes these entries: Dashboard, Courses, Gradebook, SRS Practice, Diagnostics, Analytics, Announcements.

---

## Creating and Managing Language Tests

Language tests are core to AviatoLMS. They assess student proficiency across up to six skill dimensions and map results to CEFR levels (A1 through C2).

### Test Types

| Type | Purpose |
|---|---|
| **Placement** | Determine initial proficiency level for course placement |
| **Progress** | Measure growth during a course (can be retaken) |
| **Mock Exam** | Practice for standardized language exams |
| **Diagnostic** | Identify specific skill gaps for personalized learning |

### Supported Languages

English (en), French (fr), German (de), Spanish (es), Italian (it), Portuguese (pt), Chinese (zh), Japanese (ja), Korean (ko), Arabic (ar), Russian (ru).

### Test Structure

Each `LanguageTest` contains one or more `LanguageTestSection` records, each targeting a skill:
- **Reading** -- comprehension questions
- **Writing** -- essay or short-response questions
- **Listening** -- audio-based comprehension
- **Speaking** -- recorded audio responses
- **Grammar** -- grammar rule exercises
- **Vocabulary** -- word knowledge and usage

### Creating a Test (via Django Admin or API)

Tests are linked to a **Course Offering**. To create one:
1. Navigate to the Courses page (`/courses`) and select a course.
2. In the Course Detail view, configure Language Tests for the relevant offering.
3. Set the following fields:
   - **Title**: e.g., "English Placement Test Q3 2026"
   - **Test Type**: placement, progress, mock, or diagnostic
   - **Language**: Target language
   - **Target Level**: The CEFR level this test targets (A1, A2, B1, B2, C1, C2)
   - **Total Max Score**: e.g., 100.00
   - **Passing Score %**: e.g., 60.00

### Creating Test Sections

For each test, configure sections:
1. Add a section for each skill you want to assess.
2. Set the **weight** (all sections should sum to 1.0). E.g., Reading 0.25, Writing 0.25, Listening 0.25, Speaking 0.25.
3. Set the **max score** per section (e.g., 25.00 if all four skills are equal weight).
4. Add **instructions** text, audio URLs, or video URLs for section directions.
5. Optionally attach media files to section instructions.

### Configuring CEFR Mappings

Each test needs CEFR score thresholds. For each level (A1 through C2):
1. Set **min_score_pct** and **max_score_pct** for the level.
2. Set **evidence_level**: `official` (from standardized tables), `advisory` (internal calibration), or `experimental` (not validated).
3. Optionally set **skill_thresholds** as JSON: `{"reading": 60, "writing": 55}` to require minimum per-skill scores.
4. Add a **level_description** explaining what this CEFR level means for this specific test.
5. Each mapping is versioned -- modifying creates a new version.

### Configuring Score Conversions

Score conversion tables map raw scores to scaled scores. Each table is versioned:
1. Define `conversion_table` as a JSON array of entries: `[{"raw_min": 0, "raw_max": 10, "scaled": 0}, ...]`.
2. Optionally set `skill_overrides` for per-skill conversion tables.
3. Version is auto-incremented on changes; results are never retroactively modified.

---

## Setting Up SRS Decks and Card Items

The SRS (Spaced Repetition System) practice engine uses the SM-2 algorithm for flashcard scheduling.

### Accessing the SRS Page

Navigate to `/srs`. You see:
- **Deck Browser**: Grid of all available decks showing title, deck type, item count, target CEFR level, and language.
- **+ New Deck** button (visible to instructors and tenant admins).

### Creating a Deck

1. Click **+ New Deck**.
2. Fill in the modal:
   - **Title**: e.g., "Business English Vocabulary -- B1"
   - **Description**: What this deck covers
   - **Type**: Vocabulary, Grammar, Pronunciation, or Mixed
   - **Language**: Target language
   - **Target CEFR**: The proficiency level this deck is designed for (A1-C2)
3. Click **Create Deck**.

Deck types determine what content structure items use:
- **vocabulary**: Front/back cards with examples
- **grammar**: Prompt/answer with explanations
- **pronunciation**: Text/phonetic with audio prompts
- **custom**: Question/answer with notes

### Adding Card Items

Cards are added through the API or admin interface. Each card contains:
- **item_type**: vocabulary, grammar, pronunciation, or custom
- **content** (JSON): The card's front/back, prompt/answer, text/phonetic, or question/answer data
- **tags**: Optional labels for categorization
- **difficulty**: elementary through advanced

### How the SM-2 Algorithm Works

The system uses the SM-2 algorithm for scheduling reviews:
- Students rate each card on a **0-5 quality scale** after reviewing:
  - 0 = Complete blackout (no recall)
  - 1 = Incorrect, but recalled after seeing answer
  - 2 = Incorrect, but answer seemed easy once seen
  - 3 = Correct, but required significant effort
  - 4 = Correct, recalled smoothly
  - 5 = Perfect, effortless recall
- Ratings >= 3 increase the interval; ratings < 3 reset the card
- Ease factor starts at 2.5 and adjusts based on quality
- Cards with 5+ repetitions and ease >= 2.5 are marked as **Mastered**

### Monitoring Student SRS Progress

- View **MasteryCurve** snapshots (generated daily) showing: items seen, items mastered, items due today, average ease, average quality, and streak days.
- Use the analytics dashboard to track class-wide SRS engagement.

---

## Reviewing AI Evaluations and Using the Override Workflow

### Accessing the AI Infrastructure Page

The **AI Infrastructure** page at `/ai` is available to **tenant admins only**. If you are an instructor and need to review or override AI evaluations, coordinate with your tenant admin. The tenant admin can:
1. Navigate to `/ai`.
2. Select the **Evaluations** tab to see all AI evaluation results.

### Understanding AI Evaluation Results

Each evaluation card displays:
- **Evaluation type** (writing_evaluation, speaking_evaluation, etc.) and model used
- **Status**: pending, in_progress, completed, failed, overridden, or cancelled
- **Score**: The AI-assigned score
- **Confidence score**: AI's self-assessed confidence (as a percentage)
- **Confidence threshold warning**: Shown when confidence is below the required threshold (orange warning)
- **Prompt name and rubric version**: Which prompt template and rubric were used
- **Latency**: Response time in milliseconds
- **Token usage**: Input + output token counts
- **Feedback text**: AI-generated written feedback for the student

### The Override Workflow (QA-GATE-5.2)

When an AI evaluation is completed and has not yet been overridden, instructors (via tenant admin access) can override the score:

1. Find the evaluation in the Evaluations tab.
2. Click **Override score** below the evaluation card.
3. An inline form appears with two fields:
   - **New Score**: Enter the corrected numeric score
   - **Reason**: Explain why the AI score was overridden (required for audit trail)
4. Click **Override** to save.
5. The evaluation card updates with a yellow banner showing:
   - Who overrode the score (overridden_by_name)
   - Original AI score vs. new overridden score
   - The override reason

**Important:** Overrides are auditable. The original AI score is preserved in `original_score`. You cannot override an already-overridden evaluation.

### AI Model Cards

The **Model Cards** tab at `/ai` provides transparency documentation for each AI model:
- Purpose and intended use
- Limitations and known failure modes
- Bias analysis
- Appropriate use cases
- Compliance badges: Human Oversight Required, Legal Reviewed, Privacy Reviewed

---

## Interpreting Diagnostic Results and Learning Paths

### Accessing the Diagnostics Page

Navigate to `/diagnostics`. The page has two panels:
- **Skill Profiles** (left): List of student skill profiles from diagnostic tests
- **Learning Paths** (right): Generated learning paths from skill profiles

### Understanding Skill Profiles

Each skill profile card shows:
- **Student name** and **language** (uppercase language code)
- **Generated date**: When the profile was created
- **Primary Weakness** (red badge): The weakest skill area
- **Secondary Weakness** (orange badge): Second-weakest skill
- **Recommended Focus**: Suggested focus area (e.g., "vocabulary_focus")

Click **View skills** to open a detail modal showing:
- Per-skill scores with progress bars and CEFR levels
- Language and weakness summary
- **Generate Learning Path** button

### How Skill Profiles Are Generated

1. A student completes a Diagnostic-type `LanguageTest`.
2. The system generates a `SkillProfile` from the attempt results using `SkillProfile.from_attempt()`.
3. Per-skill CEFR levels are determined by matching section scores against the test's active `CEFRMapping` records.
4. Skills with scores below `weak_threshold_pct` (default 50%) are classified as weak.
5. Skills with scores above `strong_threshold_pct` (default 75%) are classified as strong.
6. Confidence levels are assigned: high (> 60%), medium (> 40%), low (<= 40%).

### Learning Paths

From a skill profile, click **Generate Learning Path** to create a `LearningPath` with sequenced steps:

1. The system evaluates active `RecommendationRule` records.
2. Steps are ordered by weakness severity (lowest-scored skills first).
3. Each step targets one weak skill area with:
   - **Title**: e.g., "Improve Grammar"
   - **Description**: Reason and suggested action
   - **Target Skill**: The skill being addressed
   - **Linked Decks**: Matching SRS decks automatically assigned based on skill type
4. Steps have prerequisite chains: step 2 cannot start until step 1 is completed.
5. Students can **Start**, **Mark Complete**, or skip steps.
6. Path status: Active, Completed, or Abandoned.

### Recommendation Rules

Rules are configured by tenant admins. Each rule maps:
- **Condition**: e.g., `{"skill": "grammar", "score_lt": 60, "cefr_max": "B1"}`
- **Action**: recommend_deck, suggest_focus, unlock_items, or adjust_interval
- **Priority**: Higher-priority rules are evaluated first

---

## Using the Analytics Dashboard

The Analytics page at `/analytics` has three tabs (instructors see all three):

### My Performance Tab

Shows individual student performance snapshots:
- **Stat cards**: Current CEFR, Overall Score %, Assessments Count, Best Score %
- **Snapshot History** table: Date, Test, CEFR badge, Score %, Change (green up / red down), Attempts, Time (minutes)
- **Latest Skill Breakdown**: Per-skill progress bars with percentage scores

### Cohorts Tab

Aggregated performance for entire course offering cohorts:
- **Offering name** with snapshot date
- Completion rate: completed_count / student_count
- Pass rate percentage
- **Stats**: Average Score, Median, Standard Deviation, Score Range
- **CEFR Distribution**: Bar chart showing count of students at each CEFR level (A1 through C2)

### Instructor Tab

Your teaching analytics:
- **Active Students** count
- **Average Attendance** percentage
- **Completion Rate** percentage
- **Grading Turnaround** time in hours (average time from submission to grading)
- **Assessments Created** count
- **At-Risk Count** (red badge when > 0): Students below the score threshold who need intervention

---

## Managing Speaking Test Prompts and Reviewing Audio Submissions

### Speaking Test Flow

Students access speaking tests through the language assessment flow. The `SpeakingTest` page (`/speaking-test`, rendered as part of a language test attempt) shows:

1. **Test Info header**: Test title and attempt status
2. **Start button**: Begins the speaking exercise
3. **Prompt card** with:
   - Prompt text (e.g., "Describe your daily routine...")
   - Preparation countdown (default 30 seconds) with progress bar
   - Speaking time limit (e.g., 120 seconds)
4. **Audio Recorder** component: Browser-based MediaRecorder API
5. Submission uploads to the server

### Audio Recording Model

Each recording stores:
- **File key**: Storage path for the audio file
- **Format**: webm by default (browser native)
- **File size** and **duration** in seconds
- **Resumable upload support**: upload_id for interrupted uploads
- **Browser/device info**: user agent, browser name/version, OS, device type
- **Status**: uploading -> processing -> ready for review -> error

### Reviewing Audio Submissions

1. Navigate to the relevant language test attempt.
2. Audio recordings are linked to the `LanguageTestAttempt` and specific `LanguageTestSection`.
3. Play back recordings using the built-in audio player.
4. AI evaluation results for speaking are visible in the AI Infrastructure Evaluations tab (if AI evaluation is enabled for speaking).

---

## FAQ

**Q: How do I know if my students are keeping up with SRS reviews?**
A: Check the Analytics > Instructor tab for SRS-related metrics. MasteryCurve snapshots show per-student streak days and items due. Low average quality scores indicate students are struggling with the material.

**Q: Can I add my own SRS cards to an auto-generated deck?**
A: Yes. Decks have an `is_auto_generated` flag. If false, you can add custom cards. Auto-generated decks can also be supplemented with instructor-created cards.

**Q: What happens if a student abandons a test attempt?**
A: The attempt status changes to "abandoned." Partial data (skill_scores, timing) is preserved. A student can create a new attempt since the `unique_together` constraint only checks for the combination of test + student.

**Q: How are CEFR levels determined from section scores?**
A: The system matches `skill_scores` against the test's active `CEFRMapping` records. If per-skill thresholds are configured (`skill_thresholds`), the student must meet the minimum score for each skill to qualify for that CEFR level. Otherwise, the overall percentage score determines the level.

**Q: Why isn't a student's learning path showing recommended decks?**
A: The path generator searches for active decks matching the target skill type and language. If no decks exist for that combination, no decks are linked. Create vocabulary, grammar, or pronunciation decks for the relevant CEFR level and language.

**Q: Can I see which students are at risk of failing?**
A: Yes. The Analytics > Instructor tab shows an "at risk" count and a list of struggling students. The threshold is configurable (default: below 60%). The `AnalyticsQuerySet.struggling_students_detection()` method returns up to 50 students sorted by score, ascending.

**Q: What content types can I add to course modules?**
A: Rich text, video embed, video link, document upload, external link, and activity. The StudentLearning page renders each type with appropriate controls (HTML rendering for rich text, embedded links for videos, download buttons for documents).
