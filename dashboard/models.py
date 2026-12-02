import secrets
from decimal import Decimal

from django.conf import settings
from django.db import models, transaction
from django.utils import timezone

# No 0/O or 1/I/L, so a join code is easy to read and type.
JOIN_CODE_CHARS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
JOIN_CODE_LENGTH = 8


def make_join_code():
    return "".join(secrets.choice(JOIN_CODE_CHARS) for _ in range(JOIN_CODE_LENGTH))


class Course(models.Model):
    course_code = models.CharField(max_length=20, unique=True)
    course_title = models.CharField(max_length=120)

    class Meta:
        db_table = "courses"
        ordering = ["course_code"]

    def __str__(self):
        return f"{self.course_code} - {self.course_title}"


class Section(models.Model):
    # PROTECT: a course or instructor that still has sections cannot be deleted.
    course = models.ForeignKey(Course, on_delete=models.PROTECT, related_name="sections")
    instructor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sections_taught"
    )
    section_name = models.CharField(max_length=20)
    term = models.CharField(max_length=20)
    join_code = models.CharField(max_length=JOIN_CODE_LENGTH, unique=True, editable=False)
    is_active = models.BooleanField(default=True)  # False means archived

    students = models.ManyToManyField(
        settings.AUTH_USER_MODEL, through="Enrollment", related_name="sections_joined"
    )

    class Meta:
        db_table = "sections"
        ordering = ["-is_active", "course__course_code", "section_name"]
        constraints = [
            # BR-05
            models.UniqueConstraint(fields=["course", "section_name", "term"], name="unique_section_per_term"),
        ]

    def __str__(self):
        return f"{self.course.course_code} {self.section_name} ({self.term})"

    def save(self, *args, **kwargs):
        # BR-06: a new section gets a join code that no other section uses.
        if not self.join_code:
            self.join_code = make_join_code()
            while Section.objects.filter(join_code=self.join_code).exists():
                self.join_code = make_join_code()
        super().save(*args, **kwargs)


class Enrollment(models.Model):
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="enrollments"
    )
    # PROTECT: a section with students cannot be deleted (BR-08).
    section = models.ForeignKey(Section, on_delete=models.PROTECT, related_name="enrollments")
    enrolled_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "enrollments"
        ordering = ["-enrolled_at"]
        constraints = [
            # BR-07
            models.UniqueConstraint(fields=["student", "section"], name="unique_enrollment"),
        ]

    def __str__(self):
        return f"{self.student} in {self.section}"


class Deadline(models.Model):
    class Type(models.TextChoices):
        ASSIGNMENT = "assignment", "Assignment"
        QUIZ = "quiz", "Quiz"
        PROJECT = "project", "Project"
        EXAM = "exam", "Exam"

    # CASCADE: deleting a section deletes its deadlines.
    # A section with students cannot be deleted at all (BR-08), so no student loses a deadline this way.
    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name="deadlines")
    title = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    deadline_type = models.CharField("type", max_length=15, choices=Type.choices, default=Type.ASSIGNMENT)
    due_at = models.DateTimeField("due date and time")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "deadlines"
        ordering = ["due_at"]
        constraints = [
            # BR-10: the database itself refuses a due date before the posting time.
            models.CheckConstraint(
                condition=models.Q(due_at__gt=models.F("created_at")), name="deadline_due_after_created"
            ),
        ]

    def __str__(self):
        return f"{self.title} ({self.section})"


def calculate_priority(due_at, approachability):
    """BR-18 (changed to days): score = 0.7 x urgency + 0.3 x ease."""
    days_left = (due_at - timezone.now()).total_seconds() / 86400
    days_left = max(days_left, 0)  # an overdue task counts as 0 days left
    urgency = 100 / (1 + days_left)
    ease = (6 - approachability) * 10  # rating 1 (very easy) gives 50, rating 5 (very hard) gives 10
    return round(Decimal(0.7 * urgency + 0.3 * ease), 2)


class Task(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        IN_PROGRESS = "in_progress", "In progress"
        COMPLETED = "completed", "Completed"

    RATING_CHOICES = [
        (1, "1 - Very easy to start"),
        (2, "2 - Easy"),
        (3, "3 - Okay"),
        (4, "4 - Hard"),
        (5, "5 - Very hard to start"),
    ]

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tasks")
    # Both are optional. SET_NULL: if the section or deadline is deleted, the student keeps the task.
    section = models.ForeignKey(Section, on_delete=models.SET_NULL, null=True, blank=True, related_name="tasks")
    deadline = models.ForeignKey(Deadline, on_delete=models.SET_NULL, null=True, blank=True, related_name="tasks")
    title = models.CharField(max_length=150)
    notes = models.TextField(blank=True)
    due_at = models.DateTimeField("due date and time")
    approachability = models.PositiveSmallIntegerField("how hard is it to start?", choices=RATING_CHOICES)
    priority_score = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "tasks"
        ordering = ["-priority_score", "due_at"]  # BR-19: highest score first, ties go to the earlier due date
        constraints = [
            # BR-12: at most one task per student for the same deadline.
            models.UniqueConstraint(fields=["student", "deadline"], name="unique_task_per_deadline"),
            # BR-15
            models.CheckConstraint(condition=models.Q(due_at__gt=models.F("created_at")), name="task_due_after_created"),
            # BR-13
            models.CheckConstraint(
                condition=models.Q(approachability__gte=1, approachability__lte=5), name="task_rating_1_to_5"
            ),
            # BR-16: completed_at is filled in if and only if the task is completed.
            models.CheckConstraint(
                condition=(
                    models.Q(status="completed", completed_at__isnull=False)
                    | (~models.Q(status="completed") & models.Q(completed_at__isnull=True))
                ),
                name="task_completed_at_matches_status",
            ),
        ]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        # BR-18: recalculate the score every time the task is saved.
        self.priority_score = calculate_priority(self.due_at, self.approachability)
        super().save(*args, **kwargs)

    @property
    def is_completed(self):
        return self.status == self.Status.COMPLETED

    @property
    def is_overdue(self):
        return not self.is_completed and self.due_at <= timezone.now()

    def log(self, event_type):
        """BR-20: record what happened to this task."""
        TaskEvent.objects.create(task=self, event_type=event_type)

    def start(self):
        with transaction.atomic():
            self.status = self.Status.IN_PROGRESS
            self.save()
            self.log(TaskEvent.Type.STARTED)

    def complete(self):
        with transaction.atomic():
            self.status = self.Status.COMPLETED
            self.completed_at = timezone.now()
            self.save()
            self.log(TaskEvent.Type.COMPLETED)

    def reopen(self):
        with transaction.atomic():
            self.status = self.Status.PENDING
            self.completed_at = None
            self.save()
            self.log(TaskEvent.Type.REOPENED)

    @classmethod
    def refresh_scores(cls, student):
        """BR-18: urgency changes as time passes, so update the scores of all open tasks."""
        tasks = list(cls.objects.filter(student=student).exclude(status=cls.Status.COMPLETED))
        if not tasks:
            return
        for task in tasks:
            task.priority_score = calculate_priority(task.due_at, task.approachability)
        cls.objects.bulk_update(tasks, ["priority_score"])


class TaskEvent(models.Model):
    class Type(models.TextChoices):
        CREATED = "created", "Created"
        STARTED = "started", "Started"
        SKIPPED = "skipped", "Skipped"
        COMPLETED = "completed", "Completed"
        REOPENED = "reopened", "Reopened"

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="events")
    event_type = models.CharField(max_length=12, choices=Type.choices)
    event_at = models.DateTimeField(auto_now_add=True)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        db_table = "task_events"
        ordering = ["-event_at"]

    def __str__(self):
        return f"{self.task} {self.event_type}"
