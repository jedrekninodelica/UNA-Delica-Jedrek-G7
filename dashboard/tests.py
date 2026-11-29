from datetime import timedelta

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import CustomUser

from .models import Course, Deadline, Enrollment, Section


class DashboardAccessTests(TestCase):
    def setUp(self):
        self.student = CustomUser.objects.create_user(
            username="stud", email="stud@example.com", password="Sturdy-Pass-2026", role=CustomUser.Role.STUDENT
        )
        self.instructor = CustomUser.objects.create_user(
            username="prof", email="prof@example.com", password="Sturdy-Pass-2026", role=CustomUser.Role.INSTRUCTOR
        )

    def test_logged_out_users_go_to_login(self):
        for name in ["dashboard", "student_dashboard", "instructor_dashboard"]:
            url = reverse(name)
            self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}", msg_prefix=name)

    def test_dashboard_redirects_by_role(self):
        self.client.force_login(self.student)
        self.assertRedirects(self.client.get(reverse("dashboard")), reverse("student_dashboard"))
        self.client.force_login(self.instructor)
        self.assertRedirects(self.client.get(reverse("dashboard")), reverse("instructor_dashboard"))

    def test_student_cannot_open_instructor_dashboard(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse("instructor_dashboard")).status_code, 403)

    def test_instructor_cannot_open_student_dashboard(self):
        self.client.force_login(self.instructor)
        self.assertEqual(self.client.get(reverse("student_dashboard")).status_code, 403)


class SectionTestCase(TestCase):
    """Shared data for the section and enrollment tests."""

    def setUp(self):
        self.student = CustomUser.objects.create_user(
            username="stud", email="stud@example.com", password="Sturdy-Pass-2026", role=CustomUser.Role.STUDENT
        )
        self.instructor = CustomUser.objects.create_user(
            username="prof", email="prof@example.com", password="Sturdy-Pass-2026", role=CustomUser.Role.INSTRUCTOR
        )
        self.other_instructor = CustomUser.objects.create_user(
            username="prof2", email="prof2@example.com", password="Sturdy-Pass-2026", role=CustomUser.Role.INSTRUCTOR
        )
        self.course = Course.objects.create(course_code="IT317", course_title="Information Management 2")
        self.section = Section.objects.create(
            course=self.course, instructor=self.instructor, section_name="G7", term="S1 AY2627"
        )


class InstructorSectionTests(SectionTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.instructor)

    def test_create_course(self):
        self.client.post(reverse("course_create"), {"course_code": "cs101", "course_title": "Intro"})
        self.assertTrue(Course.objects.filter(course_code="CS101").exists())

    def test_course_code_must_be_unique(self):
        response = self.client.post(reverse("course_create"), {"course_code": "it317", "course_title": "Copy"})
        self.assertContains(response, "A course with this code already exists")

    def test_create_section_sets_owner_and_join_code(self):
        data = {"course": self.course.pk, "section_name": "g8", "term": "S1 AY2627"}
        response = self.client.post(reverse("section_create"), data, follow=True)
        section = Section.objects.get(section_name="G8")
        self.assertEqual(section.instructor, self.instructor)
        self.assertEqual(len(section.join_code), 8)
        self.assertContains(response, section.join_code)

    def test_section_fields_are_required(self):
        response = self.client.post(reverse("section_create"), {})
        self.assertContains(response, "This field is required", count=3)

    def test_same_section_name_in_same_term_is_rejected(self):
        data = {"course": self.course.pk, "section_name": "G7", "term": "s1 ay2627"}
        response = self.client.post(reverse("section_create"), data)
        self.assertContains(response, "already has a section with that name")
        self.assertEqual(Section.objects.count(), 1)

    def test_edit_section_keeps_join_code(self):
        data = {"course": self.course.pk, "section_name": "G9", "term": "S1 AY2627"}
        self.client.post(reverse("section_update", args=[self.section.pk]), data)
        old_code = self.section.join_code
        self.section.refresh_from_db()
        self.assertEqual(self.section.section_name, "G9")
        self.assertEqual(self.section.join_code, old_code)

    def test_archive_and_restore(self):
        url = reverse("section_archive", args=[self.section.pk])
        self.client.post(url)
        self.section.refresh_from_db()
        self.assertFalse(self.section.is_active)
        self.client.post(url)
        self.section.refresh_from_db()
        self.assertTrue(self.section.is_active)

    def test_delete_empty_section(self):
        self.client.post(reverse("section_delete", args=[self.section.pk]))
        self.assertFalse(Section.objects.exists())

    def test_section_with_students_cannot_be_deleted(self):
        Enrollment.objects.create(student=self.student, section=self.section)
        response = self.client.post(reverse("section_delete", args=[self.section.pk]), follow=True)
        self.assertContains(response, "cannot be deleted")
        self.assertTrue(Section.objects.filter(pk=self.section.pk).exists())

    def test_other_instructors_section_is_not_reachable(self):
        self.client.force_login(self.other_instructor)
        for name in ["section_detail", "section_update", "section_delete"]:
            url = reverse(name, args=[self.section.pk])
            self.assertEqual(self.client.get(url).status_code, 404, name)
        self.assertEqual(self.client.post(reverse("section_delete", args=[self.section.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("section_archive", args=[self.section.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse("section_list")), "G7")
        self.assertTrue(Section.objects.filter(pk=self.section.pk, is_active=True).exists())

    def test_dashboard_counts_only_my_sections_and_students(self):
        Enrollment.objects.create(student=self.student, section=self.section)
        context = self.client.get(reverse("instructor_dashboard")).context
        self.assertEqual((context["section_count"], context["student_count"]), (1, 1))
        self.client.force_login(self.other_instructor)
        context = self.client.get(reverse("instructor_dashboard")).context
        self.assertEqual((context["section_count"], context["student_count"]), (0, 0))


class EnrollmentTests(SectionTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.student)

    def join(self, code):
        return self.client.post(reverse("student_sections"), {"join_code": code}, follow=True)

    def test_join_with_code(self):
        response = self.join(self.section.join_code.lower())
        self.assertContains(response, "You joined")
        self.assertTrue(Enrollment.objects.filter(student=self.student, section=self.section).exists())

    def test_wrong_code_shows_error(self):
        self.assertContains(self.join("WRONG234"), "No active section uses this code")

    def test_empty_code_shows_error(self):
        self.assertContains(self.join(""), "This field is required")

    def test_archived_section_cannot_be_joined(self):
        self.section.is_active = False
        self.section.save()
        self.assertContains(self.join(self.section.join_code), "No active section uses this code")
        self.assertFalse(Enrollment.objects.exists())

    def test_cannot_join_twice(self):
        self.join(self.section.join_code)
        self.assertContains(self.join(self.section.join_code), "You already joined this section")
        self.assertEqual(Enrollment.objects.count(), 1)

    def test_student_sees_only_own_sections(self):
        other = CustomUser.objects.create_user(username="stud2", email="stud2@example.com", password="x")
        Enrollment.objects.create(student=other, section=self.section)
        self.assertContains(self.client.get(reverse("student_sections")), "You have not joined a section yet")


class SectionRoleTests(SectionTestCase):
    def test_student_cannot_open_instructor_pages(self):
        self.client.force_login(self.student)
        for name in ["course_create", "section_list", "section_create"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)
        for name in ["section_detail", "section_update", "section_delete"]:
            self.assertEqual(self.client.get(reverse(name, args=[self.section.pk])).status_code, 403, name)
        self.assertEqual(self.client.post(reverse("section_archive", args=[self.section.pk])).status_code, 403)

    def test_instructor_cannot_join_a_section(self):
        self.client.force_login(self.instructor)
        response = self.client.post(reverse("student_sections"), {"join_code": self.section.join_code})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Enrollment.objects.exists())

    def test_logged_out_users_go_to_login(self):
        for name in ["section_list", "section_create", "student_sections"]:
            url = reverse(name)
            self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}", msg_prefix=name)


def in_days(days):
    return timezone.now() + timedelta(days=days)


class DeadlineTestCase(SectionTestCase):
    def setUp(self):
        super().setUp()
        self.deadline = Deadline.objects.create(section=self.section, title="Midterm project", due_at=in_days(3))
        # A section owned by the other instructor.
        self.other_section = Section.objects.create(
            course=self.course, instructor=self.other_instructor, section_name="G1", term="S1 AY2627"
        )

    def form_data(self, **overrides):
        data = {
            "section": self.section.pk,
            "title": "Quiz 1",
            "deadline_type": "quiz",
            "due_at": timezone.localtime(in_days(5)).strftime("%Y-%m-%dT%H:%M"),
            "description": "",
        }
        data.update(overrides)
        return data


class InstructorDeadlineTests(DeadlineTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.instructor)

    def test_post_deadline(self):
        response = self.client.post(reverse("deadline_create"), self.form_data(), follow=True)
        self.assertContains(response, "Deadline posted")
        self.assertTrue(Deadline.objects.filter(title="Quiz 1", section=self.section, deadline_type="quiz").exists())

    def test_required_fields(self):
        response = self.client.post(reverse("deadline_create"), {})
        # Section, title, type and due date are required. Description is optional.
        self.assertContains(response, "This field is required", count=4)

    def test_due_date_in_the_past_is_rejected(self):
        past = timezone.localtime(in_days(-1)).strftime("%Y-%m-%dT%H:%M")
        response = self.client.post(reverse("deadline_create"), self.form_data(due_at=past))
        self.assertContains(response, "must be in the future")
        self.assertFalse(Deadline.objects.filter(title="Quiz 1").exists())

    def test_cannot_post_in_another_instructors_section(self):
        response = self.client.post(reverse("deadline_create"), self.form_data(section=self.other_section.pk))
        self.assertContains(response, "Select a valid choice")
        self.assertFalse(self.other_section.deadlines.exists())

    def test_cannot_post_in_archived_section(self):
        self.section.is_active = False
        self.section.save()
        response = self.client.post(reverse("deadline_create"), self.form_data())
        self.assertContains(response, "Select a valid choice")

    def test_edit_deadline(self):
        url = reverse("deadline_update", args=[self.deadline.pk])
        self.client.post(url, self.form_data(title="Final project", deadline_type="project"))
        self.deadline.refresh_from_db()
        self.assertEqual((self.deadline.title, self.deadline.deadline_type), ("Final project", "project"))

    def test_cannot_move_deadline_into_archived_section(self):
        archived = Section.objects.create(
            course=self.course, instructor=self.instructor, section_name="G8", term="S1 AY2627", is_active=False
        )
        url = reverse("deadline_update", args=[self.deadline.pk])
        response = self.client.post(url, self.form_data(section=archived.pk))
        self.assertContains(response, "This section is archived")
        self.deadline.refresh_from_db()
        self.assertEqual(self.deadline.section, self.section)

    def test_deadline_in_archived_section_can_still_be_edited(self):
        self.section.is_active = False
        self.section.save()
        self.client.post(reverse("deadline_update", args=[self.deadline.pk]), self.form_data(title="Still editable"))
        self.deadline.refresh_from_db()
        self.assertEqual(self.deadline.title, "Still editable")

    def test_edit_title_of_past_deadline_is_allowed(self):
        # Make the deadline past due without breaking BR-10 (the due date stays after the posting time).
        due = in_days(-2).replace(second=0, microsecond=0)
        Deadline.objects.filter(pk=self.deadline.pk).update(created_at=in_days(-10), due_at=due)
        url = reverse("deadline_update", args=[self.deadline.pk])
        data = self.form_data(title="Renamed", due_at=timezone.localtime(due).strftime("%Y-%m-%dT%H:%M"))
        self.client.post(url, data)
        self.deadline.refresh_from_db()
        self.assertEqual(self.deadline.title, "Renamed")

    def test_delete_deadline(self):
        self.client.post(reverse("deadline_delete", args=[self.deadline.pk]))
        self.assertFalse(Deadline.objects.filter(pk=self.deadline.pk).exists())

    def test_other_instructors_deadline_is_not_reachable(self):
        self.client.force_login(self.other_instructor)
        for name in ["deadline_update", "deadline_delete"]:
            self.assertEqual(self.client.get(reverse(name, args=[self.deadline.pk])).status_code, 404, name)
        self.assertEqual(self.client.post(reverse("deadline_delete", args=[self.deadline.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse("deadline_list")), "Midterm project")
        self.assertTrue(Deadline.objects.filter(pk=self.deadline.pk).exists())

    def test_section_page_lists_its_deadlines(self):
        self.assertContains(self.client.get(reverse("section_detail", args=[self.section.pk])), "Midterm project")

    def test_dashboard_counts_upcoming_deadlines(self):
        self.assertEqual(self.client.get(reverse("instructor_dashboard")).context["upcoming_count"], 1)


class DeadlineDatabaseRuleTests(DeadlineTestCase):
    def test_database_refuses_due_date_before_posting(self):
        # BR-10 is also a CHECK constraint, so even code that skips the form cannot break it.
        with self.assertRaises(IntegrityError), transaction.atomic():
            Deadline.objects.create(section=self.section, title="Bad", due_at=in_days(-1))


class StudentDeadlineTests(DeadlineTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.student)

    def test_student_sees_deadlines_of_joined_sections_only(self):
        Deadline.objects.create(section=self.other_section, title="Other class exam", due_at=in_days(2))
        self.assertNotContains(self.client.get(reverse("student_deadlines")), "Midterm project")
        Enrollment.objects.create(student=self.student, section=self.section)
        response = self.client.get(reverse("student_deadlines"))
        self.assertContains(response, "Midterm project")
        self.assertNotContains(response, "Other class exam")

    def test_student_dashboard_counts_upcoming_deadlines(self):
        Enrollment.objects.create(student=self.student, section=self.section)
        self.assertEqual(self.client.get(reverse("student_dashboard")).context["upcoming_count"], 1)

    def test_student_cannot_manage_deadlines(self):
        urls = [
            reverse("deadline_list"),
            reverse("deadline_create"),
            reverse("deadline_update", args=[self.deadline.pk]),
            reverse("deadline_delete", args=[self.deadline.pk]),
        ]
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(self.client.post(reverse("deadline_create"), self.form_data()).status_code, 403)
        self.assertEqual(self.client.post(reverse("deadline_delete", args=[self.deadline.pk])).status_code, 403)
        self.assertTrue(Deadline.objects.filter(pk=self.deadline.pk).exists())

    def test_instructor_cannot_open_student_deadlines(self):
        self.client.force_login(self.instructor)
        self.assertEqual(self.client.get(reverse("student_deadlines")).status_code, 403)
