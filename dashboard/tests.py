from datetime import timedelta
from unittest.mock import patch

from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import CustomUser

from .models import Course, Deadline, Enrollment, Section, Task, TaskEvent, calculate_priority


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


def local_input(dt):
    """Formats a datetime the way the browser's date and time picker sends it."""
    return timezone.localtime(dt).strftime("%Y-%m-%dT%H:%M")


class PriorityFormulaTests(TestCase):
    """BR-18 with 1 + days. The numbers match the table in the PD2 notes."""

    def score(self, hours, rating):
        return float(calculate_priority(timezone.now() + timedelta(hours=hours), rating))

    def test_scores(self):
        self.assertAlmostEqual(self.score(-5, 5), 73.00, places=1)  # overdue counts as 0 days
        self.assertAlmostEqual(self.score(6, 5), 59.00, places=1)
        self.assertAlmostEqual(self.score(24, 1), 50.00, places=1)
        self.assertAlmostEqual(self.score(24, 5), 38.00, places=1)
        self.assertAlmostEqual(self.score(720, 1), 17.26, places=1)

    def test_hard_task_due_soon_beats_easy_task_due_later(self):
        self.assertGreater(self.score(6, 5), self.score(720, 1))

    def test_easier_task_wins_when_due_at_the_same_time(self):
        self.assertGreater(self.score(48, 1), self.score(48, 5))


class TaskTestCase(DeadlineTestCase):
    def setUp(self):
        super().setUp()
        Enrollment.objects.create(student=self.student, section=self.section)
        self.client.force_login(self.student)

    def make_task(self, **extra):
        data = {"student": self.student, "title": "Read chapter 3", "due_at": in_days(2), "approachability": 3}
        data.update(extra)
        return Task.objects.create(**data)

    def task_data(self, **overrides):
        data = {"title": "Read chapter 3", "section": "", "due_at": local_input(in_days(2)), "approachability": 2, "notes": ""}
        data.update(overrides)
        return data


class TaskCrudTests(TaskTestCase):
    def test_create_personal_task(self):
        response = self.client.post(reverse("task_create"), self.task_data(), follow=True)
        self.assertContains(response, "Task added")
        task = Task.objects.get(title="Read chapter 3")
        self.assertEqual((task.student, task.deadline, task.status), (self.student, None, "pending"))
        self.assertGreater(task.priority_score, 0)
        self.assertTrue(task.events.filter(event_type="created").exists())

    def test_required_fields(self):
        response = self.client.post(reverse("task_create"), {})
        # Title, due date and rating are required. Course and notes are optional.
        self.assertContains(response, "This field is required", count=3)

    def test_rating_must_be_1_to_5(self):
        response = self.client.post(reverse("task_create"), self.task_data(approachability=6))
        self.assertContains(response, "Select a valid choice")

    def test_due_date_must_be_in_the_future(self):
        response = self.client.post(reverse("task_create"), self.task_data(due_at=local_input(in_days(-1))))
        self.assertContains(response, "must be in the future")

    def test_cannot_pick_a_section_i_did_not_join(self):
        response = self.client.post(reverse("task_create"), self.task_data(section=self.other_section.pk))
        self.assertContains(response, "Select a valid choice")

    def test_list_shows_open_tasks_by_priority(self):
        self.make_task(title="Hard and far", due_at=in_days(20), approachability=5)
        self.make_task(title="Easy and soon", due_at=in_days(1), approachability=1)
        content = self.client.get(reverse("task_list")).content.decode()
        self.assertLess(content.index("Easy and soon"), content.index("Hard and far"))

    def test_edit_personal_task_recalculates_score(self):
        task = self.make_task(approachability=5)
        old_score = task.priority_score
        self.client.post(reverse("task_update", args=[task.pk]), self.task_data(title="New title", approachability=1))
        task.refresh_from_db()
        self.assertEqual(task.title, "New title")
        self.assertGreater(task.priority_score, old_score)

    def test_delete_task(self):
        task = self.make_task()
        self.client.post(reverse("task_delete", args=[task.pk]))
        self.assertFalse(Task.objects.filter(pk=task.pk).exists())


class TaskFromDeadlineTests(TaskTestCase):
    def add(self, deadline, rating=4):
        url = reverse("task_from_deadline", args=[deadline.pk])
        return self.client.post(url, {"approachability": rating, "notes": ""}, follow=True)

    def test_add_deadline_to_my_tasks(self):
        self.assertContains(self.add(self.deadline), "Deadline added to your tasks")
        task = Task.objects.get(deadline=self.deadline)
        self.assertEqual((task.title, task.section, task.due_at), ("Midterm project", self.section, self.deadline.due_at))

    def test_cannot_add_the_same_deadline_twice(self):
        self.add(self.deadline)
        self.assertContains(self.add(self.deadline), "already in your tasks")
        self.assertEqual(Task.objects.filter(deadline=self.deadline).count(), 1)

    def test_cannot_add_deadline_from_a_section_i_did_not_join(self):
        other = Deadline.objects.create(section=self.other_section, title="Not mine", due_at=in_days(2))
        url = reverse("task_from_deadline", args=[other.pk])
        self.assertEqual(self.client.post(url, {"approachability": 3}).status_code, 404)

    def test_cannot_add_a_past_deadline(self):
        Deadline.objects.filter(pk=self.deadline.pk).update(created_at=in_days(-5), due_at=in_days(-1))
        self.assertContains(self.add(self.deadline), "already passed")
        self.assertFalse(Task.objects.exists())

    def test_linked_task_only_changes_rating_and_notes(self):
        self.add(self.deadline, rating=4)
        task = Task.objects.get(deadline=self.deadline)
        data = {"title": "Changed", "due_at": local_input(in_days(9)), "approachability": 1, "notes": "Start early"}
        self.client.post(reverse("task_update", args=[task.pk]), data)
        task.refresh_from_db()
        self.assertEqual((task.title, task.approachability, task.notes), ("Midterm project", 1, "Start early"))
        self.assertEqual(task.due_at, self.deadline.due_at)

    def test_deadline_list_shows_add_button_then_in_your_tasks(self):
        self.assertContains(self.client.get(reverse("student_deadlines")), "Add to my tasks")
        self.add(self.deadline)
        self.assertContains(self.client.get(reverse("student_deadlines")), "In your tasks")

    def test_changed_deadline_moves_unfinished_linked_tasks(self):
        # BR-11
        self.add(self.deadline)
        done_student = CustomUser.objects.create_user(username="stud3", email="stud3@example.com", password="x")
        Enrollment.objects.create(student=done_student, section=self.section)
        done = self.make_task(student=done_student, deadline=self.deadline, due_at=self.deadline.due_at)
        done.complete()
        open_task = Task.objects.get(student=self.student, deadline=self.deadline)
        old_score = open_task.priority_score

        self.client.force_login(self.instructor)
        new_due = in_days(10).replace(second=0, microsecond=0)
        data = {"section": self.section.pk, "title": "Midterm project", "deadline_type": "project",
                "due_at": local_input(new_due), "description": ""}
        self.client.post(reverse("deadline_update", args=[self.deadline.pk]), data)

        open_task.refresh_from_db()
        done.refresh_from_db()
        self.assertEqual(open_task.due_at, new_due)
        self.assertLess(open_task.priority_score, old_score)  # later due date, lower score
        self.assertNotEqual(done.due_at, new_due)  # completed tasks keep their date

    def test_deleted_deadline_leaves_a_personal_task(self):
        self.add(self.deadline)
        self.deadline.delete()
        task = Task.objects.get(student=self.student)
        self.assertIsNone(task.deadline)
        self.assertEqual(task.title, "Midterm project")


class TaskStatusTests(TaskTestCase):
    def act(self, task, action):
        return self.client.post(reverse("task_status", args=[task.pk, action]), follow=True)

    def test_start_complete_reopen_with_event_log(self):
        task = self.make_task()
        self.act(task, "start")
        task.refresh_from_db()
        self.assertEqual(task.status, "in_progress")
        self.act(task, "complete")
        task.refresh_from_db()
        self.assertEqual(task.status, "completed")
        self.assertIsNotNone(task.completed_at)
        self.act(task, "reopen")
        task.refresh_from_db()
        self.assertEqual((task.status, task.completed_at), ("pending", None))
        self.assertEqual(list(task.events.order_by("pk").values_list("event_type", flat=True)), ["started", "completed", "reopened"])

    def test_impossible_action_shows_error(self):
        task = self.make_task()
        self.assertContains(self.act(task, "reopen"), "not possible")
        self.assertContains(self.act(task, "fly"), "not possible")

    def test_dashboard_counts(self):
        self.make_task()
        self.make_task(title="Done one").complete()
        context = self.client.get(reverse("student_dashboard")).context
        self.assertEqual((context["open_task_count"], context["done_this_week"]), (1, 1))


class TaskDatabaseRuleTests(TaskTestCase):
    def assert_refused(self, **extra):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_task(**extra)

    def test_rating_outside_1_to_5_is_refused(self):
        self.assert_refused(approachability=0)

    def test_completed_task_needs_completed_at(self):
        self.assert_refused(status="completed")

    def test_due_date_before_creation_is_refused(self):
        self.assert_refused(due_at=in_days(-1))

    def test_one_task_per_deadline(self):
        self.make_task(deadline=self.deadline)
        self.assert_refused(deadline=self.deadline)


class TaskAccessTests(TaskTestCase):
    def test_other_students_task_is_not_reachable(self):
        task = self.make_task()
        other = CustomUser.objects.create_user(username="stud2", email="stud2@example.com", password="x")
        self.client.force_login(other)
        for name in ["task_update", "task_delete"]:
            self.assertEqual(self.client.get(reverse(name, args=[task.pk])).status_code, 404, name)
        self.assertEqual(self.client.post(reverse("task_status", args=[task.pk, "complete"])).status_code, 404)
        self.assertEqual(self.client.post(reverse("task_delete", args=[task.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse("task_list")), "Read chapter 3")
        task.refresh_from_db()
        self.assertEqual(task.status, "pending")

    def test_instructor_cannot_use_tasks(self):
        task = self.make_task()
        self.client.force_login(self.instructor)
        for url in [reverse("task_list"), reverse("task_create"), reverse("task_update", args=[task.pk]),
                    reverse("task_from_deadline", args=[self.deadline.pk])]:
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(self.client.post(reverse("task_status", args=[task.pk, "complete"])).status_code, 403)

    def test_logged_out_users_go_to_login(self):
        self.client.logout()
        url = reverse("task_list")
        self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")


class FocusOneTests(TaskTestCase):
    def setUp(self):
        super().setUp()
        self.hard_far = self.make_task(title="Hard and far", due_at=in_days(20), approachability=5)
        self.easy_soon = self.make_task(title="Easy and soon", due_at=in_days(1), approachability=1)

    def focus(self):
        return self.client.get(reverse("focus_one"))

    def test_shows_only_the_top_task(self):
        # BR-19
        response = self.focus()
        self.assertEqual(response.context["task"], self.easy_soon)
        self.assertNotContains(response, "Hard and far")

    def test_skip_shows_next_task_and_logs_it(self):
        self.client.post(reverse("focus_skip", args=[self.easy_soon.pk]))
        self.assertEqual(self.focus().context["task"], self.hard_far)
        self.assertTrue(self.easy_soon.events.filter(event_type="skipped").exists())

    def test_skipping_everything_starts_over(self):
        self.client.post(reverse("focus_skip", args=[self.easy_soon.pk]))
        self.client.post(reverse("focus_skip", args=[self.hard_far.pk]))
        response = self.focus()
        self.assertEqual(response.context["task"], self.easy_soon)
        self.assertContains(response, "You skipped everything")

    def test_done_from_focus_one_shows_the_next_task(self):
        url = reverse("task_status", args=[self.easy_soon.pk, "complete"])
        response = self.client.post(url, {"from": "focus"}, follow=True)
        self.assertRedirects(response, reverse("focus_one"))
        self.assertEqual(response.context["task"], self.hard_far)

    def test_start_from_focus_one(self):
        self.client.post(reverse("task_status", args=[self.easy_soon.pk, "start"]), {"from": "focus"})
        self.easy_soon.refresh_from_db()
        self.assertEqual(self.easy_soon.status, "in_progress")
        self.assertEqual(self.focus().context["task"], self.easy_soon)  # still the top task

    def test_empty_message_when_no_open_tasks(self):
        Task.objects.all().delete()
        response = self.focus()
        self.assertIsNone(response.context["task"])
        self.assertContains(response, "Nothing to do right now")

    def test_dashboard_shows_the_focus_task(self):
        self.assertContains(self.client.get(reverse("student_dashboard")), "Easy and soon")

    def test_other_students_tasks_are_not_shown_or_skipped(self):
        other = CustomUser.objects.create_user(username="stud2", email="stud2@example.com", password="x")
        self.client.force_login(other)
        self.assertIsNone(self.focus().context["task"])
        self.assertEqual(self.client.post(reverse("focus_skip", args=[self.easy_soon.pk])).status_code, 404)

    def test_instructor_cannot_open_focus_one(self):
        self.client.force_login(self.instructor)
        self.assertEqual(self.focus().status_code, 403)
        self.assertEqual(self.client.post(reverse("focus_skip", args=[self.easy_soon.pk])).status_code, 403)


class HardeningTests(TaskTestCase):
    """PD3 hardening tests: error pages, POST-only actions, atomic writes, and edge cases."""

    @override_settings(DEBUG=False, ALLOWED_HOSTS=["testserver"])
    def test_custom_404_page_for_unknown_url(self):
        response = self.client.get("/this-page-does-not-exist/")
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "Page not found", status_code=404)

    def test_custom_500_template_renders_without_context(self):
        html = render_to_string("500.html")
        self.assertIn("Something went wrong", html)

    def test_invalid_record_ids_return_404(self):
        self.assertEqual(self.client.get(reverse("task_update", args=[999999])).status_code, 404)
        self.assertEqual(self.client.post(reverse("focus_skip", args=[999999])).status_code, 404)
        self.client.force_login(self.instructor)
        self.assertEqual(self.client.get(reverse("section_detail", args=[999999])).status_code, 404)
        self.assertEqual(self.client.get(reverse("deadline_update", args=[999999])).status_code, 404)

    def test_post_only_actions_reject_get_with_405(self):
        task = self.make_task()
        self.assertEqual(self.client.get(reverse("focus_skip", args=[task.pk])).status_code, 405)
        self.assertEqual(self.client.get(reverse("task_status", args=[task.pk, "start"])).status_code, 405)
        self.client.force_login(self.instructor)
        self.assertEqual(self.client.get(reverse("section_archive", args=[self.section.pk])).status_code, 405)

    def test_cannot_skip_completed_task(self):
        task = self.make_task()
        task.complete()
        response = self.client.post(reverse("focus_skip", args=[task.pk]), follow=True)
        self.assertContains(response, "Completed tasks cannot be skipped.")
        self.assertFalse(task.events.filter(event_type=TaskEvent.Type.SKIPPED).exists())

    def test_skip_shows_feedback_and_avoids_duplicate_session_ids(self):
        task = self.make_task(title="Quiz review")
        response = self.client.post(reverse("focus_skip", args=[task.pk]), follow=True)
        self.assertContains(response, "Skipped for now: Quiz review")
        self.client.post(reverse("focus_skip", args=[task.pk]))
        self.assertEqual(self.client.session["skipped_tasks"].count(task.pk), 1)

    def test_invalid_form_submission_shows_error_banner(self):
        response = self.client.post(reverse("task_create"), {})
        self.assertContains(response, "Please fix the errors below.")
        self.assertContains(response, "This field is required")

    def test_atomic_task_complete_rolls_back_on_log_failure(self):
        task = self.make_task()
        with patch.object(Task, "log", side_effect=RuntimeError("log failed")):
            with self.assertRaises(RuntimeError):
                task.complete()
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.PENDING)
        self.assertIsNone(task.completed_at)

    def test_atomic_deadline_update_rolls_back_on_linked_task_failure(self):
        task = self.make_task(deadline=self.deadline, section=self.section, due_at=self.deadline.due_at)
        old_due = self.deadline.due_at
        new_due = in_days(10)
        self.client.force_login(self.instructor)
        data = {
            "section": self.section.pk,
            "title": self.deadline.title,
            "deadline_type": self.deadline.deadline_type,
            "due_at": new_due.strftime("%Y-%m-%dT%H:%M"),
            "description": "",
        }
        with patch.object(Task, "save", side_effect=RuntimeError("task save failed")):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("deadline_update", args=[self.deadline.pk]), data)
        self.deadline.refresh_from_db()
        task.refresh_from_db()
        self.assertEqual(self.deadline.due_at, old_due)
        self.assertEqual(task.due_at, old_due)

    def test_section_list_preloads_course_without_extra_queries(self):
        for i in range(3):
            course = Course.objects.create(course_code=f"CS10{i}", course_title=f"Course {i}")
            Section.objects.create(course=course, instructor=self.instructor, section_name="A1", term="S1 AY2627")
        self.client.force_login(self.instructor)
        with self.assertNumQueries(3):
            response = self.client.get(reverse("section_list"))
        self.assertEqual(response.status_code, 200)
