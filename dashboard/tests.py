from django.test import TestCase
from django.urls import reverse

from accounts.models import CustomUser

from .models import Course, Enrollment, Section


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
