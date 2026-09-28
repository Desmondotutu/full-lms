# AviatoLMS Student Guide

## Overview

AviatoLMS is your language learning platform. You will take assessments, practice vocabulary and grammar with spaced repetition flashcards, complete speaking exercises, track your skill profile, and monitor your progress toward CEFR proficiency levels. This guide walks you through everything you need to do as a student.

**Your role:** `student` -- you can access the Dashboard, My Courses, Course Catalog, SRS Practice, Diagnostics, Analytics, Announcements, and Grades pages.

---

## Getting Started

### Logging In

1. Open your institution's AviatoLMS URL (your school will provide this).
2. Enter your email and password on the login page.
3. You will arrive at the **Student Dashboard** (`/`).

### Student Dashboard Overview

The dashboard at `/` gives you an at-a-glance summary:

- **Welcome message** with your name and current term
- **Download Transcript (PDF)** button: Export your official transcript
- **Export Grades (CSV)** button: Download your grades as a spreadsheet
- **Stat cards**: Active Courses, Courses Completed, GPA (highlighted in the primary color)
- **Upcoming Deadlines**: Yellow alert cards showing what is due and when
- **Active Courses**: Each course shows course code, course title, enrollment status (green badge), term, credits, and section
- **Completed Grades**: Past courses with total score percentage and letter grade

### Navigation Sidebar

Your sidebar has: Dashboard, My Courses, Catalog, SRS Practice, Diagnostics, Analytics, Announcements, Grades.

---

## Taking a Language Assessment

Language assessments measure your proficiency across multiple skills: reading, writing, listening, speaking, grammar, and vocabulary. Results determine your CEFR level (A1 through C2) and generate your skill profile.

### Starting an Assessment

1. Your instructor will assign a language test linked to your course.
2. Navigate to **My Courses** (`/learning`) and find your course.
3. Expand the course to see modules and content items.
4. Look for assessment items (marked with the activity icon).

### During the Assessment

- Each section targets a different language skill.
- Follow the section instructions (text, audio, or video).
- Complete all questions in each section.
- For **writing** sections: submit your written response.
- For **speaking** sections: you'll be directed through a recording workflow (see "Completing Speaking Test Recordings" below).
- Your attempt is saved as "In Progress" and auto-saved periodically -- you don't need to finish in one sitting.

### After the Assessment

1. Once you submit, your attempt status changes to "Completed."
2. The system calculates:
   - **Total raw score**: Sum of section raw scores
   - **Total scaled score**: Converted via the test's score conversion table
   - **Total percentage**: Your overall percentage
   - **CEFR level**: Determined from percentage against the test's CEFR mappings
   - **Per-skill scores**: Individual breakdown with raw, scaled, and CEFR per skill
3. A **LanguageTestReport** is generated with your results, strengths, weaknesses, and progress comparison.
4. You can download the report as a PDF from your profile or grades page.

---

## Using the SRS Practice Engine

The Spaced Repetition System (SRS) helps you memorize vocabulary, grammar rules, and pronunciation through scientifically-timed flashcard reviews. It uses the SM-2 algorithm, which schedules cards based on how well you remember them.

### Accessing SRS Practice

Navigate to `/srs`. You see the **Deck Browser** -- a grid of available flashcard decks.

Each deck card shows:
- **Title**: e.g., "French Vocabulary -- A2"
- **Deck type**: vocabulary, grammar, pronunciation, or custom
- **Card count**: Number of items in the deck
- **CEFR target**: e.g., "CEFR A2"
- **Language**: Two-letter language code

### Starting a Practice Session

1. Click any deck card to open it.
2. You see a summary: number of due cards and a **Start Practice Session** button.
3. If no cards are due, the button is disabled -- check back later when your review schedule brings cards back.
4. Click **Start Practice Session** to begin.

### The Flashcard Review Experience

During a session:

1. **Card display**: A large centered card shows the front (question/prompt) with the item type label at the top.
2. **Tap to reveal**: Click the card to flip it and see the answer. The card border turns green.
3. **Answer side shows**:
   - The back/answer in green text
   - An example sentence (if available)
   - Tags for categorization
4. **SM-2 Quality Rating**: After revealing the answer, rate your recall using the 0-5 scale:

| Rating | Label | Description |
|---|---|---|
| 0 | Complete Blackout | You couldn't recall the answer at all |
| 1 | Incorrect (recall) | Wrong answer, but you recognized the correct one |
| 2 | Incorrect (easy after) | Wrong, but the correct answer seemed obvious |
| 3 | Correct (hard) | Right answer, but it took significant effort |
| 4 | Correct (smooth) | Right answer, recalled smoothly |
| 5 | Perfect (effortless) | Right answer, instant and effortless |

5. **Progress bar** at the top shows: "Card X of Y" with a completion bar.
6. **Your historical stats**: X/Y correct (X%), and "Mastered" badge if you've achieved mastery on this card.

**Important:** Be honest with your self-rating. The SM-2 algorithm uses your ratings to schedule when you'll see this card again. Over-rating cards leads to too-sparse reviews; under-rating keeps easy cards in rotation.

### Session Completion

- After the last card, the session ends and records your session stats (items reviewed, correct count, average quality, duration).
- The `MasteryCurve` snapshot updates daily, reflecting your progress.

### Understanding Your SRS Progress

- **Items seen**: Total unique cards you've reviewed in this deck.
- **Items mastered**: Cards with 5+ correct repetitions and ease factor >= 2.5.
- **Items due today**: Cards scheduled for review today.
- **Streak days**: Consecutive days you've done at least one practice session in this deck.

---

## Completing Speaking Test Recordings

### Accessing the Speaking Test

The Speaking Test page (`/speaking-test`) is typically accessed as part of a language assessment that includes a speaking section. You'll be directed to it automatically when reaching the speaking section of a test.

### Before Recording

The page shows:
- **Test info**: The test title and your attempt status
- **Start button**: "Start Speaking"

### The Prompt and Preparation Phase

1. Click **Start Speaking**.
2. A prompt card appears with:
   - **Prompt text**: e.g., "Describe your daily routine. What do you typically do from morning to evening?"
   - **Preparation countdown**: Default 30 seconds. Use this time to organize your thoughts.
   - A yellow progress bar counts down the preparation time.
3. Recording begins automatically when preparation time ends.

### Recording Your Response

1. The **Audio Recorder** component activates using your browser's MediaRecorder API.
2. A timer shows your remaining speaking time.
3. Speak clearly into your microphone. Ensure:
   - Your browser has permission to access the microphone.
   - You're in a quiet environment with minimal background noise.
   - Your microphone is working and not muted.
4. The maximum recording duration is displayed (e.g., "Speak for up to 2 minutes").

### Submitting Your Recording

1. When you stop recording or time runs out, the audio file uploads automatically.
2. The upload status shows: uploading -> processing -> ready for review.
3. If upload is interrupted, the system supports resumable uploads -- you can resume without re-recording.
4. After successful upload, you proceed to the next test section or complete the test.

### Recording Details Stored

The system logs:
- Your browser type, version, and operating system
- Device type (desktop, mobile, tablet)
- File size and duration
- Upload progress and any errors

---

## Viewing Your Skill Profile and Learning Path

### Accessing the Diagnostics Page

Navigate to `/diagnostics`. You see two panels:

### Your Skill Profile

After completing a diagnostic-type language test, a `SkillProfile` is generated:

1. Find your profile in the **Skill Profiles** list (shows your name, language, and generation date).
2. Your profile card shows:
   - **Primary Weakness** (red badge): Your weakest skill
   - **Secondary Weakness** (orange badge): Second weakest
   - **Recommended Focus**: Suggested area to concentrate on
3. Click **View skills** to open the detail modal showing:
   - Per-skill progress bars with percentage scores and CEFR levels
   - Confidence level per skill (high / medium / low)
   - Language summary

### What the Skill Profile Tells You

Each skill is classified:
- **Weak** (< 50%): Needs significant improvement
- **Medium** (50-75%): On track but needs practice
- **Strong** (> 75%): Proficient in this area

### Your Learning Path

From your skill profile, click **Generate Learning Path** to create a personalized study plan:

1. The system evaluates recommendation rules based on your weaknesses.
2. A `LearningPath` is created with sequenced steps:
   - Step 1 targets your weakest skill
   - Subsequent steps address remaining weak areas in priority order
3. Each step shows:
   - **Step number and title**: e.g., "Step 1: Improve Grammar"
   - **Status**: Locked, Available, In Progress, or Completed
   - **Target skill**: The skill this step addresses
   - **Linked SRS decks**: Automatically assigned practice decks
   - **Action buttons**: Start (changes status to In Progress), Mark Complete (sets status to Completed)

**Prerequisite chain:** Steps must be completed in order. Step 2 unlocks only after Step 1 is completed.

---

## Tracking Your Progress

### CEFR Levels Reference

| Level | Name | Description |
|---|---|---|
| A1 | Beginner | Can understand and use basic phrases. Can introduce themselves. |
| A2 | Elementary | Can communicate in simple, routine tasks. Can describe background. |
| B1 | Intermediate | Can handle most travel situations. Can produce connected text on familiar topics. |
| B2 | Upper Intermediate | Can interact fluently with native speakers. Can produce clear, detailed text. |
| C1 | Advanced | Can express ideas fluently and spontaneously. Can use language flexibly. |
| C2 | Proficient | Can understand virtually everything. Can summarize and reconstruct arguments. |

### Using the Analytics Page

Navigate to `/analytics` to see your performance data. The **My Performance** tab shows:

1. **Summary stat cards**:
   - Current CEFR level (highlighted)
   - Overall Score percentage
   - Number of assessments completed
   - Best Score achieved

2. **Snapshot History table**:
   - **Date**: When the snapshot was taken
   - **Test**: Which language test
   - **CEFR level** with color-coded badge
   - **Score %**: Your score
   - **Change**: Green up arrow for improvement, red down for decline, or dash for no prior data
   - **Attempts**: How many times you took this test
   - **Time (min)**: Total time spent

3. **Latest Skill Breakdown**: Six horizontal progress bars showing your percentage score for each skill (Reading, Writing, Listening, Speaking, Grammar, Vocabulary).

### Viewing Your Grades

Navigate to `/gradebook` to see your grades for completed courses. The Grades tab is read-only for students -- you can view but not edit.

From your Dashboard, you can also:
- **Download Transcript (PDF)**: A formal document listing all completed courses with letter grades and GPA
- **Export Grades (CSV)**: A spreadsheet for your own records

### Enrolling in Courses

To browse available courses:
1. Navigate to **Catalog** (`/catalog`).
2. Browse the course cards showing course code, title, credits, department, and level.
3. Click **View Offerings** on any course to see available sections.
4. Each offering shows:
   - Section number and term
   - Schedule days and times
   - Location
   - Enrollment capacity bar (green/yellow/red)
   - Current enrollment count
5. Click **Enroll** on an open section to submit an enrollment request.
6. You'll see a confirmation: "Enrollment request submitted! An administrator will review it."
7. If you're already enrolled in that offering, you'll see a green "Enrolled" badge instead.

---

## FAQ

**Q: Why can't I see any flashcards when I go to SRS Practice?**
A: Either no decks have been assigned to you, or all your cards have been reviewed recently and aren't due yet. The SM-2 algorithm schedules reviews at increasing intervals -- if you rated cards highly, they may be scheduled days or weeks in the future. Check back on your next due date.

**Q: What happens if I rate cards inconsistently?**
A: The SM-2 ease factor adjusts based on each rating. Over-rating easy cards makes them appear less frequently; under-rating hard cards keeps them in frequent rotation. Be consistent and honest for the best results. Your ease factor has a floor of 1.3 to prevent cards from becoming too densely scheduled.

**Q: Can I retake a language assessment?**
A: Yes, most test types (progress, mock) can be retaken. Placement tests may be restricted to one attempt. Each new attempt generates a new `LanguageTestAttempt` record, and your `PerformanceSnapshot` will show the score change between your first and latest attempt.

**Q: Why does my CEFR level say something different from what I expected?**
A: CEFR levels are determined by your score against the test's active `CEFRMapping` thresholds. If the test has per-skill thresholds, you must meet the minimum for ALL required skills to achieve a level. Check the Analytics > Latest Skill Breakdown to see which skills may be holding you back.

**Q: What if my audio recording doesn't upload?**
A: The system supports resumable uploads. If your internet connection drops during upload, the partial upload is tracked via `upload_id`. When you reconnect, the upload resumes from where it left off. If the recording shows status "error," check the error message and try again. Contact your instructor if the issue persists.

**Q: How do learning path steps get marked as complete?**
A: You mark them yourself using the "Mark Complete" button, or the system auto-completes them when all criteria are met (e.g., min_correct: 10, min_quality: 4, all_mastered: true). The completion criteria are shown in the step details.

**Q: Can I access my course content offline?**
A: Content is web-based and requires an internet connection. You can download documents and transcripts as PDFs for offline reference. Video and rich text content is only available while connected.

**Q: How do I know if I'm on track?**
A: Check the Analytics page regularly. If your CEFR level is improving and your score change is positive (green), you're progressing. If scores are declining (red), focus on the skill areas shown in your Skill Profile weaknesses and complete your Learning Path steps.
