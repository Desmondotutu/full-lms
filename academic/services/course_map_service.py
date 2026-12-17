"""Course Map service (§7 of the consolidated scope).

Derived data only: a per-learner, per-module covered/remaining view computed
from ContentProgress (started/completed) and, where a module's completion
depends on a graded item, the gradebook. Never hand-entered.
"""

from academic.models.content_delivery import ContentProgress
from academic.models.course import ContentItem, Course, CourseModule
from academic.models.enrollment import Enrollment

# D5 covered-rule options (configurable, not hard-coded).
D5_OPTION_A = "optionA"
D5_OPTION_B = "optionB"
D5_OPTION_C = "optionC"
DEFAULT_COVERED_RULE = D5_OPTION_A

PASS_MARK = 70  # percentage for Option C


def _covered_rule(items, progress_by_item):
    """Default rule (a): a module is covered when every one of its content
    items has a completed progress record. A module with no items is covered
    vacuously (nothing to complete)."""
    if not items:
        return "covered"
    for ci in items:
        p = progress_by_item.get(ci.id)
        if not (p and p.completed_at):
            return "remaining"
    return "covered"


def learner_course_map(course_id, user):
    course = Course.objects.get(pk=course_id)
    modules = list(CourseModule.objects.filter(course=course).order_by("order", "id"))
    items_by_module = {}
    for m in modules:
        items_by_module[m.id] = list(ContentItem.objects.filter(module=m).order_by("order", "id"))

    # Find the learner's enrollment in one of this course's offerings.
    enrollment = Enrollment.objects.filter(
        student=user, course_offering__course=course, status="active"
    ).first()
    progress_by_item = {}
    if enrollment is not None:
        for p in ContentProgress.objects.filter(enrollment=enrollment):
            progress_by_item[p.content_item_id] = p

    module_rows = []
    covered = 0
    for m in modules:
        items = items_by_module[m.id]
        status = _covered_rule(items, progress_by_item)
        if status == "covered":
            covered += 1
        module_rows.append(
            {
                "id": m.id,
                "title": m.title,
                "order": m.order,
                "container_type": getattr(m, "container_type", "learning_module"),
                "status": status,
                "items": [
                    {
                        "id": ci.id,
                        "title": ci.title,
                        "status": (
                            progress_by_item.get(ci.id).status
                            if progress_by_item.get(ci.id)
                            else "not_started"
                        ),
                    }
                    for ci in items
                ],
            }
        )

    next_remaining = None
    for mr in module_rows:
        if mr["status"] == "remaining":
            next_remaining = mr["id"]
            break

    return {
        "course_id": course.id,
        "user_id": getattr(user, "id", None),
        "modules": module_rows,
        "covered_count": covered,
        "total_count": len(module_rows),
        "next_remaining_module_id": next_remaining,
    }


def instructor_course_map(course_id):
    course = Course.objects.get(pk=course_id)
    enrollments = Enrollment.objects.filter(
        course_offering__course=course, status="active"
    ).select_related("student")
    learners = []
    for enr in enrollments:
        m = learner_course_map(course_id, enr.student)
        learners.append({"user_id": enr.student_id, "email": enr.student.email, "map": m})
    # cohort summary
    total_modules = CourseModule.objects.filter(course=course).count()
    per_module_covered = {}
    for lr in learners:
        for mr in lr["map"]["modules"]:
            per_module_covered.setdefault(
                mr["id"], {"title": mr["title"], "covered": 0, "total": 0}
            )
            per_module_covered[mr["id"]]["total"] += 1
            if mr["status"] == "covered":
                per_module_covered[mr["id"]]["covered"] += 1
    cohort = [
        {
            "module_id": mid,
            "title": v["title"],
            "covered_count": v["covered"],
            "total_count": v["total"],
        }
        for mid, v in per_module_covered.items()
    ]
    return {
        "course_id": course.id,
        "learners": learners,
        "cohort": cohort,
        "total_modules": total_modules,
    }


def admin_course_map(course_id):
    return instructor_course_map(course_id)


# ---------------------------------------------------------------------------
# CourseMapService — configurable covered-rule engine (UTOP §7.2)
# ---------------------------------------------------------------------------


class CourseMapService:
    """Configurable covered/remaining engine for course maps.

    The "covered" rule is selectable per call (optionA/optionB/optionC) so
    the D5 decision can be applied by configuration rather than a rewrite.
    """

    D5_OPTION_A = D5_OPTION_A
    D5_OPTION_B = D5_OPTION_B
    D5_OPTION_C = D5_OPTION_C
    DEFAULT_COVERED_RULE = DEFAULT_COVERED_RULE

    def __init__(self, covered_rule=None):
        self.covered_rule = covered_rule or DEFAULT_COVERED_RULE

    # -- helpers -----------------------------------------------------------

    @staticmethod
    def _graded_components(course, offering):
        """AssessmentComponents for this offering whose name matches a content
        item title in the course (i.e. a graded item tied to a module)."""
        from academic.models.gradebook import AssessmentComponent

        if offering is None:
            return []
        item_titles = {
            ci.title
            for m in CourseModule.objects.filter(course=course)
            for ci in m.content_items.all()
        }
        return [
            c
            for c in AssessmentComponent.objects.filter(course_offering=offering)
            if c.name in item_titles
        ]

    @staticmethod
    def _module_graded_components(module, graded_components):
        item_titles = {ci.title for ci in module.content_items.all()}
        return [c for c in graded_components if c.name in item_titles]

    def _module_status(self, module, items, progress_by_item, student, offering, graded_components):
        """Return (status, remaining_work_list)."""
        # Content part.
        content_remaining = []
        for ci in items:
            p = progress_by_item.get(ci.id)
            if self.covered_rule == D5_OPTION_B:
                if not (p and p.started_at):
                    content_remaining.append(ci.title)
            else:  # A or C require completion
                if not (p and p.completed_at):
                    content_remaining.append(ci.title)

        if content_remaining:
            return "remaining", content_remaining

        # Content complete — check graded dependency (A and C only).
        if self.covered_rule not in (D5_OPTION_A, D5_OPTION_C):
            return "covered", []

        module_graded = self._module_graded_components(module, graded_components)
        if not module_graded:
            return "covered", []

        from academic.models.gradebook import ScoreEntry

        graded_remaining = []
        for comp in module_graded:
            entry = ScoreEntry.objects.filter(
                student=student,
                component=comp,
                status="graded",
            ).first()
            if self.covered_rule == D5_OPTION_A:
                if entry is None:
                    graded_remaining.append(comp.name)
            else:  # C — requires a passing score (>= PASS_MARK %)
                if entry is None:
                    graded_remaining.append(comp.name)
                else:
                    score = entry.earned_score
                    max_score = comp.max_score
                    if max_score and score is not None:
                        pct = (score / max_score) * 100
                        if pct < PASS_MARK:
                            graded_remaining.append(comp.name)
                    else:
                        graded_remaining.append(comp.name)

        if graded_remaining:
            return "remaining", graded_remaining
        return "covered", []

    # -- public API -------------------------------------------------------

    def for_student(self, course, student):
        enrollment = Enrollment.objects.filter(
            student=student,
            course_offering__course=course,
            status="active",
        ).first()
        if enrollment is None:
            return {
                "course_id": course.id,
                "modules": [],
                "summary": {"covered": 0, "remaining": 0, "total": 0},
                "covered_rule": self.covered_rule,
            }

        modules = list(CourseModule.objects.filter(course=course).order_by("order", "id"))
        if not modules:
            return {
                "course_id": course.id,
                "modules": [],
                "summary": {"covered": 0, "remaining": 0, "total": 0},
                "covered_rule": self.covered_rule,
            }

        progress_by_item = {
            p.content_item_id: p for p in ContentProgress.objects.filter(enrollment=enrollment)
        }
        offering = enrollment.course_offering
        graded_components = self._graded_components(course, offering)

        module_rows = []
        covered = 0
        remaining = 0
        for m in modules:
            items = list(m.content_items.all().order_by("order", "id"))
            status, rw = self._module_status(
                m,
                items,
                progress_by_item,
                student,
                offering,
                graded_components,
            )
            if status == "covered":
                covered += 1
            else:
                remaining += 1
            module_rows.append(
                {
                    "title": m.title,
                    "status": status,
                    "remaining_work": rw,
                }
            )

        return {
            "course_id": course.id,
            "modules": module_rows,
            "summary": {"covered": covered, "remaining": remaining, "total": len(module_rows)},
            "covered_rule": self.covered_rule,
        }

    def for_instructor(self, course, instructor):
        enrollments = Enrollment.objects.filter(
            course_offering__course=course,
            status="active",
        ).select_related("student")
        learners = []
        for enr in enrollments:
            m = self.for_student(course, enr.student)
            learners.append(
                {
                    "student_id": enr.student_id,
                    "email": enr.student.email,
                    "map": m,
                }
            )
        return {
            "course_id": course.id,
            "learners": learners,
            "cohort": [],
            "total_modules": CourseModule.objects.filter(course=course).count(),
        }

    def for_course_cohort(self, course):
        enrollments = Enrollment.objects.filter(
            course_offering__course=course,
            status="active",
        ).select_related("student")
        learner_maps = [self.for_student(course, enr.student) for enr in enrollments]
        modules_list = list(CourseModule.objects.filter(course=course).order_by("order", "id"))
        cohort_modules = []
        total_learners = len(learner_maps)
        for m in modules_list:
            covered_count = 0
            for lm in learner_maps:
                mod_row = next((x for x in lm["modules"] if x["title"] == m.title), None)
                if mod_row and mod_row["status"] == "covered":
                    covered_count += 1
            cohort_modules.append(
                {
                    "title": m.title,
                    "covered_count": covered_count,
                    "remaining_count": total_learners - covered_count,
                    "total": total_learners,
                    "covered_proportion": (covered_count / total_learners)
                    if total_learners
                    else 0.0,
                }
            )
        return {
            "course_id": course.id,
            "modules": cohort_modules,
            "total_modules": len(modules_list),
        }

    def _learner_view_for_preview(self, course):
        """Preview helper used by CourseMapView.preview_map."""
        from academic.api.content_delivery_views import _learner_view_for_preview as _lv

        return _lv(course)

    def admin_dashboard_map(self, covered_rule=None):
        """Institutional admin dashboard: all active courses with per-student
        and per-instructor completion rates and status."""
        rule = covered_rule or self.covered_rule
        courses = Course.objects.filter(is_active=True).order_by("code")
        result = []
        for course in courses:
            enrollments = Enrollment.objects.filter(
                course_offering__course=course,
                status="active",
            ).select_related("student", "course_offering")
            # distinct students
            seen_students = set()
            students = []
            for enr in enrollments:
                if enr.student_id in seen_students:
                    continue
                seen_students.add(enr.student_id)
                m = self.for_student(course, enr.student)
                total = m["summary"]["total"]
                covered = m["summary"]["covered"]
                rate = (covered / total) if total else 0.0
                students.append(
                    {
                        "student_id": enr.student_id,
                        "email": enr.student.email,
                        "first_name": enr.student.first_name,
                        "last_name": enr.student.last_name,
                        "modules_covered": covered,
                        "modules_total": total,
                        "completion_rate": rate,
                        "status": "completed"
                        if (total and covered == total)
                        else ("in_progress" if covered > 0 else "not_started"),
                    }
                )
            # instructors
            from academic.models.teaching import TeachingAssignment

            instructor_ids = set()
            instructors = []
            # primary instructors from offerings
            for offering in course.offerings.all():
                if offering.instructor_id:
                    instructor_ids.add(offering.instructor_id)
            for ta in TeachingAssignment.objects.filter(
                offering__course=course,
                role__in=["instructor", "course_builder"],
            ):
                instructor_ids.add(ta.user_id)
            for iid in instructor_ids:
                from accounts.models.custom_user import CustomUser

                user = CustomUser.objects.filter(pk=iid).first()
                if not user:
                    continue
                # avg completion rate across this instructor's students
                [s for s in students]  # all students in course for simplicity
                # filter students enrolled in offerings taught by this instructor
                taught_offerings = set(
                    Enrollment.objects.filter(
                        course_offering__course=course,
                        course_offering__instructor_id=iid,
                        status="active",
                    ).values_list("student_id", flat=True)
                )
                relevant = (
                    [s for s in students if s["student_id"] in taught_offerings]
                    if taught_offerings
                    else students
                )
                if not relevant:
                    relevant = students
                avg_rate = (
                    (sum(s["completion_rate"] for s in relevant) / len(relevant))
                    if relevant
                    else 0.0
                )
                instructors.append(
                    {
                        "instructor_id": iid,
                        "email": user.email,
                        "first_name": user.first_name,
                        "last_name": user.last_name,
                        "student_count": len(relevant),
                        "avg_completion_rate": avg_rate,
                    }
                )
            total_modules = CourseModule.objects.filter(course=course).count()
            overall_rate = (
                (sum(s["completion_rate"] for s in students) / len(students)) if students else 0.0
            )
            result.append(
                {
                    "course_id": course.id,
                    "code": course.code,
                    "title": course.title,
                    "is_active": course.is_active,
                    "total_modules": total_modules,
                    "total_students": len(students),
                    "total_instructors": len(instructors),
                    "overall_completion_rate": overall_rate,
                    "students": students,
                    "instructors": instructors,
                }
            )
        return {"courses": result, "covered_rule": rule}
