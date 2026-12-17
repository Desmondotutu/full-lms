"""
TG-5.1.2 / TG-5.1.3: CEFR-aligned writing and speaking rubrics.

Seed data factory functions — call from a data migration or management command.
Each rubric defines criteria with level descriptors at A1–C2 following the
Common European Framework of Reference for Languages.
"""

# ═══════════════════════════════════════════════════════════════════════════════
# TG-5.1.2: Writing Rubric — 4 criteria, CEFR levels at A1–C2
# ═══════════════════════════════════════════════════════════════════════════════

WRITING_RUBRIC = {
    "title": "CEFR Writing Assessment Rubric",
    "description": (
        "Standard rubric for evaluating writing tasks (essays, letters, reports, "
        "articles) aligned to the Common European Framework of Reference (CEFR) "
        "A1 through C2. Four criteria at 25% weight each."
    ),
    "total_max_score": 100,
    "criteria": [
        {
            "name": "Task Achievement",
            "description": (
                "How fully the candidate addresses the task, develops an argument "
                "or narrative, and meets the communicative purpose."
            ),
            "max_score": 25,
            "weight": 1,
            "sort_order": 1,
            "levels": [
                {
                    "level": 1,
                    "label": "C2 — Mastery",
                    "range": "23–25",
                    "description": (
                        "Fully satisfies all task requirements with sophistication. "
                        "Compelling, fully-developed argument or narrative with "
                        "nuanced treatment of all points. No irrelevant content."
                    ),
                },
                {
                    "level": 2,
                    "label": "C1 — Effective Operational Proficiency",
                    "range": "20–22",
                    "description": (
                        "Addresses all task requirements effectively. Clear, "
                        "well-developed position with relevant supporting detail. "
                        "Minor omissions in fully exploring complex points."
                    ),
                },
                {
                    "level": 3,
                    "label": "B2 — Vantage",
                    "range": "16–19",
                    "description": (
                        "Addresses task requirements adequately. Clear main ideas "
                        "with some development. Occasional irrelevant digression or "
                        "uneven treatment of points."
                    ),
                },
                {
                    "level": 4,
                    "label": "B1 — Threshold",
                    "range": "12–15",
                    "description": (
                        "Addresses the task but may be partially incomplete. Basic "
                        "point of view with limited development. Some relevant "
                        "content mixed with digression."
                    ),
                },
                {
                    "level": 5,
                    "label": "A2 — Waystage",
                    "range": "8–11",
                    "description": (
                        "Attempts the task but addresses only some requirements. "
                        "Simple, repetitive points with little development. "
                        "Noticeable irrelevance or misunderstandings."
                    ),
                },
                {
                    "level": 6,
                    "label": "A1 — Breakthrough",
                    "range": "1–7",
                    "description": (
                        "Minimal task achievement. Isolated words or phrases. "
                        "Fails to construct a coherent response or address the "
                        "prompt meaningfully."
                    ),
                },
            ],
        },
        {
            "name": "Coherence & Cohesion",
            "description": (
                "Logical organization, paragraphing, and use of cohesive devices "
                "(linking words, referencing, substitution)."
            ),
            "max_score": 25,
            "weight": 1,
            "sort_order": 2,
            "levels": [
                {
                    "level": 1,
                    "label": "C2 — Mastery",
                    "range": "23–25",
                    "description": (
                        "Seamless, sophisticated organization. Cohesive devices "
                        "used with mastery — never intrusive. Paragraphing is "
                        "integral to argument structure. Flawless flow."
                    ),
                },
                {
                    "level": 2,
                    "label": "C1 — Effective Operational Proficiency",
                    "range": "20–22",
                    "description": (
                        "Clear, logical progression throughout. Wide range of "
                        "cohesive devices used appropriately. Occasional minor "
                        "over/under-use that does not impede flow."
                    ),
                },
                {
                    "level": 3,
                    "label": "B2 — Vantage",
                    "range": "16–19",
                    "description": (
                        "Clear overall structure with adequate paragraphing. "
                        "Good range of linking words (however, therefore, in "
                        "addition). Some mechanical or repetitive cohesion."
                    ),
                },
                {
                    "level": 4,
                    "label": "B1 — Threshold",
                    "range": "12–15",
                    "description": (
                        "Basic structure and paragraphing. Limited range of "
                        "cohesive devices (and, but, because, then). Linking is "
                        "sometimes faulty but message remains clear."
                    ),
                },
                {
                    "level": 5,
                    "label": "A2 — Waystage",
                    "range": "8–11",
                    "description": (
                        "Simple linear sequence of points. Uses basic connectors "
                        "(and, but). Paragraphing absent or inconsistent. "
                        "Cohesion errors occasionally cause confusion."
                    ),
                },
                {
                    "level": 6,
                    "label": "A1 — Breakthrough",
                    "range": "1–7",
                    "description": (
                        "No discernible organization. Isolated sentences with no "
                        "linking. Unable to connect ideas beyond simple 'and'."
                    ),
                },
            ],
        },
        {
            "name": "Lexical Resource (Vocabulary)",
            "description": (
                "Range, accuracy, and appropriateness of vocabulary including "
                "collocations, idiomatic expressions, and word formation."
            ),
            "max_score": 25,
            "weight": 1,
            "sort_order": 3,
            "levels": [
                {
                    "level": 1,
                    "label": "C2 — Mastery",
                    "range": "23–25",
                    "description": (
                        "Exceptionally wide lexical range with precise, natural "
                        "word choice. Idiomatic and colloquial expressions used "
                        "appropriately. Virtually no lexical errors."
                    ),
                },
                {
                    "level": 2,
                    "label": "C1 — Effective Operational Proficiency",
                    "range": "20–22",
                    "description": (
                        "Wide lexical range with good command of idiomatic "
                        "expressions and collocations. Occasional minor slips in "
                        "word choice that do not obscure meaning."
                    ),
                },
                {
                    "level": 3,
                    "label": "B2 — Vantage",
                    "range": "16–19",
                    "description": (
                        "Good range of vocabulary for most topics. Some awareness "
                        "of style and collocation. Occasional circumlocution for "
                        "unfamiliar words. Errors are noticeable but not "
                        "communication-breaking."
                    ),
                },
                {
                    "level": 4,
                    "label": "B1 — Threshold",
                    "range": "12–15",
                    "description": (
                        "Adequate vocabulary for familiar topics. Can paraphrase "
                        "with simple terms. Frequent errors with less common "
                        "words; meaning generally clear."
                    ),
                },
                {
                    "level": 5,
                    "label": "A2 — Waystage",
                    "range": "8–11",
                    "description": (
                        "Basic vocabulary sufficient for everyday situations. "
                        "Heavy reliance on a narrow word set. Frequent word "
                        "choice errors; sometimes unintelligible."
                    ),
                },
                {
                    "level": 6,
                    "label": "A1 — Breakthrough",
                    "range": "1–7",
                    "description": (
                        "Very limited repertoire of isolated words and memorized "
                        "phrases. Unable to convey more than the simplest meanings."
                    ),
                },
            ],
        },
        {
            "name": "Grammatical Range & Accuracy",
            "description": (
                "Range and control of grammatical structures: sentence types, "
                "tenses, complex structures, and error density."
            ),
            "max_score": 25,
            "weight": 1,
            "sort_order": 4,
            "levels": [
                {
                    "level": 1,
                    "label": "C2 — Mastery",
                    "range": "23–25",
                    "description": (
                        "Full, flexible command of complex structures. Errors are "
                        "rare and only in the most demanding contexts. Sentence "
                        "variety enhances the communication."
                    ),
                },
                {
                    "level": 2,
                    "label": "C1 — Effective Operational Proficiency",
                    "range": "20–22",
                    "description": (
                        "Consistently accurate with complex structures. Occasional "
                        "minor errors that do not obscure meaning. Good range of "
                        "sentence patterns used naturally."
                    ),
                },
                {
                    "level": 3,
                    "label": "B2 — Vantage",
                    "range": "16–19",
                    "description": (
                        "Good control with some complex structures attempted. "
                        "Errors occur but rarely cause comprehension problems. "
                        "Some sentence variety evident."
                    ),
                },
                {
                    "level": 4,
                    "label": "B1 — Threshold",
                    "range": "12–15",
                    "description": (
                        "Reasonable accuracy with simple structures (present, "
                        "past, future). Complex structures attempted but often "
                        "faulty. Errors are frequent but meaning is usually clear."
                    ),
                },
                {
                    "level": 5,
                    "label": "A2 — Waystage",
                    "range": "8–11",
                    "description": (
                        "Uses basic sentence patterns with memorized phrases. "
                        "Frequent basic errors (subject-verb agreement, tense). "
                        "Some errors cause strain for the reader."
                    ),
                },
                {
                    "level": 6,
                    "label": "A1 — Breakthrough",
                    "range": "1–7",
                    "description": (
                        "Limited to a few simple grammatical structures. Errors "
                        "predominate; communication heavily dependent on reader "
                        "effort to reconstruct meaning."
                    ),
                },
            ],
        },
    ],
}


# ═══════════════════════════════════════════════════════════════════════════════
# TG-5.1.3: Speaking Rubric — 4 criteria, CEFR levels at A1–C2
# ═══════════════════════════════════════════════════════════════════════════════

SPEAKING_RUBRIC = {
    "title": "CEFR Speaking Assessment Rubric",
    "description": (
        "Standard rubric for evaluating speaking tasks (interview, monologue, "
        "paired discussion, presentation) aligned to CEFR A1 through C2. "
        "Four criteria at 25% weight each."
    ),
    "total_max_score": 100,
    "criteria": [
        {
            "name": "Fluency & Coherence",
            "description": (
                "Ability to speak at a natural pace with logical flow, effective "
                "use of discourse markers, and minimal hesitation."
            ),
            "max_score": 25,
            "weight": 1,
            "sort_order": 1,
            "levels": [
                {
                    "level": 1,
                    "label": "C2 — Mastery",
                    "range": "23–25",
                    "description": (
                        "Speaks with natural fluency and effortless coherence. "
                        "Pausing is for rhetorical effect, never for language "
                        "retrieval. Discourse is fully cohesive and sophisticated."
                    ),
                },
                {
                    "level": 2,
                    "label": "C1 — Effective Operational Proficiency",
                    "range": "20–22",
                    "description": (
                        "Fluent, spontaneous speech with only occasional pauses "
                        "for conceptually difficult subjects. Clear, smoothly "
                        "flowing discourse with effective use of discourse markers."
                    ),
                },
                {
                    "level": 3,
                    "label": "B2 — Vantage",
                    "range": "16–19",
                    "description": (
                        "Speaks at a fairly even tempo with occasional hesitation "
                        "while searching for patterns or expressions. Some longer "
                        "pauses but communication is sustained. Uses a limited "
                        "range of discourse markers."
                    ),
                },
                {
                    "level": 4,
                    "label": "B1 — Threshold",
                    "range": "12–15",
                    "description": (
                        "Can keep going comprehensibly but pausing for grammatical "
                        "and lexical planning is evident, especially in longer "
                        "stretches. Can link discrete simple elements into a "
                        "connected sequence."
                    ),
                },
                {
                    "level": 5,
                    "label": "A2 — Waystage",
                    "range": "8–11",
                    "description": (
                        "Can make themselves understood in short contributions, "
                        "though pauses, false starts, and reformulation are very "
                        "noticeable. Can link groups of words with simple "
                        "connectors."
                    ),
                },
                {
                    "level": 6,
                    "label": "A1 — Breakthrough",
                    "range": "1–7",
                    "description": (
                        "Can manage very short, isolated, mainly pre-packaged "
                        "utterances with much pausing to search for expressions. "
                        "Cannot sustain connected speech."
                    ),
                },
            ],
        },
        {
            "name": "Lexical Resource (Vocabulary)",
            "description": (
                "Range and precision of vocabulary including idiomatic language, "
                "collocations, paraphrasing ability, and word choice accuracy."
            ),
            "max_score": 25,
            "weight": 1,
            "sort_order": 2,
            "levels": [
                {
                    "level": 1,
                    "label": "C2 — Mastery",
                    "range": "23–25",
                    "description": (
                        "Exceptionally wide lexical repertoire with precise, "
                        "natural, idiomatic usage. Subtle shades of meaning "
                        "conveyed effortlessly. No lexical gaps."
                    ),
                },
                {
                    "level": 2,
                    "label": "C1 — Effective Operational Proficiency",
                    "range": "20–22",
                    "description": (
                        "Good command of a broad lexical repertoire. Gaps are "
                        "readily overcome with circumlocution. Idiomatic "
                        "expressions used naturally. Occasional minor slips."
                    ),
                },
                {
                    "level": 3,
                    "label": "B2 — Vantage",
                    "range": "16–19",
                    "description": (
                        "Good range of vocabulary for both familiar and some "
                        "unfamiliar topics. Can paraphrase effectively. Some "
                        "inappropriate word choices but communication is "
                        "maintained."
                    ),
                },
                {
                    "level": 4,
                    "label": "B1 — Threshold",
                    "range": "12–15",
                    "description": (
                        "Adequate vocabulary to talk about familiar topics and "
                        "express basic opinions. Frequent circumlocution. Errors "
                        "occur but meaning is generally clear."
                    ),
                },
                {
                    "level": 5,
                    "label": "A2 — Waystage",
                    "range": "8–11",
                    "description": (
                        "Sufficient vocabulary for simple everyday transactions "
                        "and basic personal information. Heavy reliance on a "
                        "narrow word set. Frequent errors in word choice."
                    ),
                },
                {
                    "level": 6,
                    "label": "A1 — Breakthrough",
                    "range": "1–7",
                    "description": (
                        "Very basic repertoire of words and simple phrases "
                        "related to personal details and concrete situations. "
                        "Cannot express beyond memorized chunks."
                    ),
                },
            ],
        },
        {
            "name": "Grammatical Range & Accuracy",
            "description": (
                "Control of grammatical structures: tenses, sentence patterns, "
                "complexity, and error frequency."
            ),
            "max_score": 25,
            "weight": 1,
            "sort_order": 3,
            "levels": [
                {
                    "level": 1,
                    "label": "C2 — Mastery",
                    "range": "23–25",
                    "description": (
                        "Maintains consistent grammatical control of even the "
                        "most complex language. Errors are extremely rare and "
                        "difficult to spot. Grammar enhances communication."
                    ),
                },
                {
                    "level": 2,
                    "label": "C1 — Effective Operational Proficiency",
                    "range": "20–22",
                    "description": (
                        "Consistently maintains a high degree of grammatical "
                        "accuracy. Errors are rare and difficult to spot. Good "
                        "command of complex structures."
                    ),
                },
                {
                    "level": 3,
                    "label": "B2 — Vantage",
                    "range": "16–19",
                    "description": (
                        "Shows a relatively high degree of grammatical control. "
                        "Does not make errors that cause misunderstanding. Some "
                        "complex structures are attempted with mixed success."
                    ),
                },
                {
                    "level": 4,
                    "label": "B1 — Threshold",
                    "range": "12–15",
                    "description": (
                        "Uses reasonably accurately a repertoire of frequently "
                        "used 'routines' and patterns. Noticeable errors in more "
                        "complex structures but meaning is usually clear."
                    ),
                },
                {
                    "level": 5,
                    "label": "A2 — Waystage",
                    "range": "8–11",
                    "description": (
                        "Uses some simple structures correctly but still "
                        "systematically makes basic mistakes (e.g., verb forms, "
                        "articles). Meaning is sometimes obscured by errors."
                    ),
                },
                {
                    "level": 6,
                    "label": "A1 — Breakthrough",
                    "range": "1–7",
                    "description": (
                        "Shows only limited control of a few simple grammatical "
                        "structures and sentence patterns. Errors dominate; "
                        "communication is heavily dependent on listener effort."
                    ),
                },
            ],
        },
        {
            "name": "Pronunciation",
            "description": (
                "Clarity of individual sounds, word stress, sentence rhythm, "
                "intonation patterns, and overall intelligibility."
            ),
            "max_score": 25,
            "weight": 1,
            "sort_order": 4,
            "levels": [
                {
                    "level": 1,
                    "label": "C2 — Mastery",
                    "range": "23–25",
                    "description": (
                        "Near-native pronunciation with natural intonation and "
                        "stress patterns. L1 accent has no effect on "
                        "intelligibility. Full command of connected speech "
                        "features."
                    ),
                },
                {
                    "level": 2,
                    "label": "C1 — Effective Operational Proficiency",
                    "range": "20–22",
                    "description": (
                        "Can vary intonation and place stress correctly to "
                        "express finer shades of meaning. L1 accent is present "
                        "but never impedes intelligibility."
                    ),
                },
                {
                    "level": 3,
                    "label": "B2 — Vantage",
                    "range": "16–19",
                    "description": (
                        "Has a clear, natural pronunciation and intonation. "
                        "Occasional L1 transfer but intelligibility is not "
                        "affected. Good stress and rhythm."
                    ),
                },
                {
                    "level": 4,
                    "label": "B1 — Threshold",
                    "range": "12–15",
                    "description": (
                        "Pronunciation is generally intelligible though L1 "
                        "influence is noticeable. Can use intonation to signal "
                        "basic meanings. Occasional mispronunciations require "
                        "listener effort."
                    ),
                },
                {
                    "level": 5,
                    "label": "A2 — Waystage",
                    "range": "8–11",
                    "description": (
                        "Pronunciation is generally clear enough to be understood "
                        "despite a noticeable foreign accent. Frequent "
                        "mispronunciations require listener effort."
                    ),
                },
                {
                    "level": 6,
                    "label": "A1 — Breakthrough",
                    "range": "1–7",
                    "description": (
                        "Pronunciation of a very limited repertoire of learned "
                        "words and phrases can be understood with some effort by "
                        "listeners used to dealing with L1 speakers. "
                        "Intelligibility is frequently compromised."
                    ),
                },
            ],
        },
    ],
}


# ── Factory Functions ───────────────────────────────────────────────────────


def create_cefr_writing_rubric(created_by=None) -> "Rubric":  # noqa: F821
    """
    Create the CEFR Writing Rubric with all 4 criteria and level descriptors.

    Args:
        created_by: CustomUser instance (optional).

    Returns:
        Rubric instance (already saved to DB).
    """
    from assessment.models.scoring import Rubric, RubricCriterion

    rubric = Rubric.objects.create(
        title=WRITING_RUBRIC["title"],
        description=WRITING_RUBRIC["description"],
        total_max_score=WRITING_RUBRIC["total_max_score"],
        created_by=created_by,
        is_active=True,
    )

    for criterion_data in WRITING_RUBRIC["criteria"]:
        RubricCriterion.objects.create(
            rubric=rubric,
            name=criterion_data["name"],
            description=criterion_data["description"],
            max_score=criterion_data["max_score"],
            weight=criterion_data["weight"],
            sort_order=criterion_data["sort_order"],
            levels=criterion_data["levels"],
        )

    return rubric


def create_cefr_speaking_rubric(created_by=None) -> "Rubric":  # noqa: F821
    """
    Create the CEFR Speaking Rubric with all 4 criteria and level descriptors.

    Args:
        created_by: CustomUser instance (optional).

    Returns:
        Rubric instance (already saved to DB).
    """
    from assessment.models.scoring import Rubric, RubricCriterion

    rubric = Rubric.objects.create(
        title=SPEAKING_RUBRIC["title"],
        description=SPEAKING_RUBRIC["description"],
        total_max_score=SPEAKING_RUBRIC["total_max_score"],
        created_by=created_by,
        is_active=True,
    )

    for criterion_data in SPEAKING_RUBRIC["criteria"]:
        RubricCriterion.objects.create(
            rubric=rubric,
            name=criterion_data["name"],
            description=criterion_data["description"],
            max_score=criterion_data["max_score"],
            weight=criterion_data["weight"],
            sort_order=criterion_data["sort_order"],
            levels=criterion_data["levels"],
        )

    return rubric


def seed_cefr_rubrics(created_by=None) -> dict:
    """
    Seed both CEFR writing and speaking rubrics. Idempotent — skips if
    a rubric with the same title already exists.

    Returns:
        {"writing": Rubric | None, "speaking": Rubric | None}
    """
    from assessment.models.scoring import Rubric

    result = {"writing": None, "speaking": None}

    if not Rubric.objects.filter(title=WRITING_RUBRIC["title"]).exists():
        result["writing"] = create_cefr_writing_rubric(created_by=created_by)

    if not Rubric.objects.filter(title=SPEAKING_RUBRIC["title"]).exists():
        result["speaking"] = create_cefr_speaking_rubric(created_by=created_by)

    return result
