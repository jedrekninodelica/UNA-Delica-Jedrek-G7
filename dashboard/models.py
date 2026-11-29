import secrets

from django.conf import settings
from django.db import models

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
