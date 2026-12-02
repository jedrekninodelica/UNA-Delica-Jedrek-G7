from datetime import datetime, time, timedelta

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.contrib.messages.views import SuccessMessageMixin
from django.db import IntegrityError, transaction
from django.db.models import Count
from django.db.models.deletion import ProtectedError
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, DeleteView, DetailView, FormView, ListView, TemplateView, UpdateView

from accounts.models import CustomUser

from .forms import CourseForm, DeadlineForm, JoinSectionForm, LinkedTaskForm, SectionForm, TaskForm
from .models import Course, Deadline, Enrollment, Section, Task, TaskEvent


def split_by_due(deadlines):
    """Splits deadlines into (upcoming, past). Upcoming: soonest first. Past: most recent first."""
    now = timezone.now()
    upcoming = [d for d in deadlines if d.due_at > now]
    past = [d for d in deadlines if d.due_at <= now]
    past.reverse()
    return upcoming, past


class RoleRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """
    Logged-out users are sent to the login page.
    Logged-in users with the wrong role get a 403 "Access denied" page.
    """

    required_role = None

    def test_func(self):
        return self.request.user.role == self.required_role


class DashboardView(LoginRequiredMixin, View):
    """After login, send each user to the dashboard for their role."""

    def get(self, request, *args, **kwargs):
        return redirect(request.user.dashboard_url_name)


# Order of parent classes: the role check comes first, so a wrong role is
# stopped before anything else runs. The Django view (CreateView, ...) comes last.


class InstructorRequiredMixin(RoleRequiredMixin):
    required_role = CustomUser.Role.INSTRUCTOR


class StudentRequiredMixin(RoleRequiredMixin):
    required_role = CustomUser.Role.STUDENT


class FormErrorMessageMixin:
    """Shows a clear error banner whenever a form fails server-side validation."""

    def form_invalid(self, form):
        messages.error(self.request, "Please fix the errors below.")
        return super().form_invalid(form)


class StudentDashboardView(StudentRequiredMixin, TemplateView):
    template_name = "dashboard/student.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["section_count"] = Enrollment.objects.filter(student=self.request.user).count()
        context["upcoming_count"] = Deadline.objects.filter(
            section__students=self.request.user, due_at__gt=timezone.now()
        ).count()
        my_tasks = Task.objects.filter(student=self.request.user)
        context["open_task_count"] = my_tasks.exclude(status=Task.Status.COMPLETED).count()
        Task.refresh_scores(self.request.user)
        context["focus_task"] = (
            my_tasks.exclude(status=Task.Status.COMPLETED).select_related("section__course").first()
        )
        # This week starts on Monday at midnight (BR-23).
        today = timezone.localdate()
        week_start = timezone.make_aware(datetime.combine(today - timedelta(days=today.weekday()), time.min))
        context["done_this_week"] = my_tasks.filter(completed_at__gte=week_start).count()
        return context


class InstructorDashboardView(InstructorRequiredMixin, TemplateView):
    template_name = "dashboard/instructor.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        my_sections = Section.objects.filter(instructor=self.request.user, is_active=True)
        context["section_count"] = my_sections.count()
        # distinct(): a student in two of my sections is counted once.
        context["student_count"] = CustomUser.objects.filter(sections_joined__in=my_sections).distinct().count()
        context["upcoming_count"] = Deadline.objects.filter(
            section__instructor=self.request.user, due_at__gt=timezone.now()
        ).count()
        return context


# ---------- Instructor: courses and sections ----------


class CourseCreateView(InstructorRequiredMixin, FormErrorMessageMixin, SuccessMessageMixin, CreateView):
    form_class = CourseForm
    template_name = "dashboard/course_form.html"
    success_url = reverse_lazy("section_create")
    success_message = "Course %(course_code)s was added. Now create a section for it."


class OwnSectionMixin(InstructorRequiredMixin):
    """Instructors only reach their own sections. Any other section gives a 404."""

    def get_queryset(self):
        return Section.objects.filter(instructor=self.request.user).select_related("course")


class SectionListView(OwnSectionMixin, ListView):
    template_name = "dashboard/section_list.html"
    context_object_name = "sections"

    def get_queryset(self):
        return super().get_queryset().annotate(student_count=Count("enrollments"))


class SectionDetailView(OwnSectionMixin, DetailView):
    template_name = "dashboard/section_detail.html"
    context_object_name = "section"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["upcoming"], context["past"] = split_by_due(self.object.deadlines.all())
        return context


class SectionCreateView(InstructorRequiredMixin, FormErrorMessageMixin, SuccessMessageMixin, CreateView):
    form_class = SectionForm
    template_name = "dashboard/section_form.html"
    success_message = "Section created. Share the join code with your students."

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["has_courses"] = Course.objects.exists()
        return context

    def form_valid(self, form):
        # The logged-in instructor owns the new section.
        form.instance.instructor = self.request.user
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("section_detail", args=[self.object.pk])


class SectionUpdateView(OwnSectionMixin, FormErrorMessageMixin, SuccessMessageMixin, UpdateView):
    form_class = SectionForm
    template_name = "dashboard/section_form.html"
    success_message = "Section updated."

    def get_success_url(self):
        return reverse("section_detail", args=[self.object.pk])


class SectionArchiveView(InstructorRequiredMixin, View):
    """Archives an active section, or restores an archived one. POST only."""

    def post(self, request, pk):
        section = get_object_or_404(Section, pk=pk, instructor=request.user)
        section.is_active = not section.is_active
        section.save()
        if section.is_active:
            messages.success(request, "Section restored. Students can join again.")
        else:
            messages.success(request, "Section archived. Students can no longer join.")
        return redirect("section_detail", pk=section.pk)


class SectionDeleteView(OwnSectionMixin, DeleteView):
    template_name = "dashboard/section_confirm_delete.html"
    context_object_name = "section"
    success_url = reverse_lazy("section_list")

    def form_valid(self, form):
        # BR-08: a section with students can only be archived.
        if self.object.enrollments.exists():
            messages.error(self.request, "This section has students, so it cannot be deleted. Archive it instead.")
            return redirect("section_detail", pk=self.object.pk)
        try:
            response = super().form_valid(form)
        except ProtectedError:
            messages.error(self.request, "This section has students, so it cannot be deleted. Archive it instead.")
            return redirect("section_detail", pk=self.object.pk)
        messages.success(self.request, "Section deleted.")
        return response


# ---------- Instructor: deadlines ----------


class OwnDeadlineMixin(InstructorRequiredMixin):
    """BR-09: instructors only reach deadlines in their own sections. Others give a 404."""

    def get_queryset(self):
        return Deadline.objects.filter(section__instructor=self.request.user).select_related("section__course")


class DeadlineListView(OwnDeadlineMixin, ListView):
    template_name = "dashboard/deadline_list.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["upcoming"], context["past"] = split_by_due(self.object_list)
        return context


class DeadlineCreateView(InstructorRequiredMixin, FormErrorMessageMixin, SuccessMessageMixin, CreateView):
    form_class = DeadlineForm
    template_name = "dashboard/deadline_form.html"
    success_message = "Deadline posted. Students in the section can see it now."

    def get_form_kwargs(self):
        # The form needs the instructor to list only their own sections.
        kwargs = super().get_form_kwargs()
        kwargs["instructor"] = self.request.user
        return kwargs

    def get_initial(self):
        # "Post deadline" on a section page fills in that section.
        return {"section": self.request.GET.get("section")}

    def get_success_url(self):
        return reverse("section_detail", args=[self.object.section_id])


class DeadlineUpdateView(OwnDeadlineMixin, FormErrorMessageMixin, SuccessMessageMixin, UpdateView):
    form_class = DeadlineForm
    template_name = "dashboard/deadline_form.html"
    success_message = "Deadline updated."

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instructor"] = self.request.user
        return kwargs

    def form_valid(self, form):
        with transaction.atomic():
            response = super().form_valid(form)
            # BR-11: unfinished tasks linked to this deadline get the new due date.
            # save() also recalculates each task's priority score.
            for task in self.object.tasks.exclude(status=Task.Status.COMPLETED):
                task.due_at = self.object.due_at
                task.save()
        return response

    def get_success_url(self):
        return reverse("section_detail", args=[self.object.section_id])


class DeadlineDeleteView(OwnDeadlineMixin, SuccessMessageMixin, DeleteView):
    template_name = "dashboard/deadline_confirm_delete.html"
    context_object_name = "deadline"
    success_message = "Deadline deleted."

    def get_success_url(self):
        return reverse("section_detail", args=[self.object.section_id])


# ---------- Student: enrollment and deadlines ----------


class StudentSectionsView(StudentRequiredMixin, FormErrorMessageMixin, FormView):
    """Lists the sections a student joined, with the join code form on top."""

    form_class = JoinSectionForm
    template_name = "dashboard/student_sections.html"
    success_url = reverse_lazy("student_sections")

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["student"] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["enrollments"] = Enrollment.objects.filter(student=self.request.user).select_related(
            "section__course", "section__instructor"
        )
        return context

    def form_valid(self, form):
        try:
            with transaction.atomic():
                Enrollment.objects.create(student=self.request.user, section=form.section)
        except IntegrityError:
            messages.error(self.request, "You already joined this section.")
            return redirect("student_sections")
        messages.success(self.request, f"You joined {form.section}.")
        return super().form_valid(form)


class StudentDeadlineListView(StudentRequiredMixin, ListView):
    """Deadlines from the sections this student joined."""

    template_name = "dashboard/student_deadlines.html"

    def get_queryset(self):
        return Deadline.objects.filter(section__students=self.request.user).select_related("section__course")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["upcoming"], context["past"] = split_by_due(self.object_list)
        # Deadlines already in this student's tasks show "In your tasks" instead of "Add".
        context["added_ids"] = set(
            Task.objects.filter(student=self.request.user, deadline__isnull=False).values_list("deadline_id", flat=True)
        )
        return context


# ---------- Student: tasks ----------


class OwnTaskMixin(StudentRequiredMixin):
    """BR-14: students only reach their own tasks. Any other task gives a 404."""

    def get_queryset(self):
        return Task.objects.filter(student=self.request.user)


class TaskListView(OwnTaskMixin, ListView):
    template_name = "dashboard/task_list.html"

    def get_queryset(self):
        Task.refresh_scores(self.request.user)
        return super().get_queryset().select_related("section__course")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Open tasks are already sorted by priority score (see Task.Meta.ordering).
        context["open_tasks"] = [t for t in self.object_list if not t.is_completed]
        context["done_tasks"] = [t for t in self.object_list if t.is_completed]
        return context


class TaskCreateView(StudentRequiredMixin, FormErrorMessageMixin, SuccessMessageMixin, CreateView):
    """Creates a personal task."""

    form_class = TaskForm
    template_name = "dashboard/task_form.html"
    success_url = reverse_lazy("task_list")
    success_message = "Task added."

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["student"] = self.request.user
        return kwargs

    def form_valid(self, form):
        form.instance.student = self.request.user
        with transaction.atomic():
            response = super().form_valid(form)
            self.object.log(TaskEvent.Type.CREATED)
        return response


class TaskFromDeadlineView(StudentRequiredMixin, FormErrorMessageMixin, SuccessMessageMixin, CreateView):
    """Adds an instructor's deadline to the student's tasks. The student only gives a rating and notes."""

    form_class = LinkedTaskForm
    template_name = "dashboard/task_form.html"
    success_url = reverse_lazy("task_list")
    success_message = "Deadline added to your tasks."

    def check_deadline(self):
        """Finds the deadline. Returns a redirect if it cannot be added, or None if it can."""
        # BR-12: only deadlines from sections this student joined. Other deadlines give a 404.
        self.deadline = get_object_or_404(Deadline, pk=self.kwargs["pk"], section__students=self.request.user)
        if Task.objects.filter(student=self.request.user, deadline=self.deadline).exists():
            messages.error(self.request, "This deadline is already in your tasks.")
            return redirect("task_list")
        if self.deadline.due_at <= timezone.now():
            messages.error(self.request, "This deadline has already passed.")
            return redirect("student_deadlines")
        return None

    # get() and post() run after the role check, so only students reach check_deadline().
    def get(self, request, *args, **kwargs):
        return self.check_deadline() or super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        return self.check_deadline() or super().post(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["deadline"] = self.deadline
        return context

    def form_valid(self, form):
        task = form.instance
        task.student = self.request.user
        task.deadline = self.deadline
        task.section = self.deadline.section
        task.title = self.deadline.title
        task.due_at = self.deadline.due_at
        try:
            with transaction.atomic():
                response = super().form_valid(form)
                self.object.log(TaskEvent.Type.CREATED)
        except IntegrityError:
            messages.error(self.request, "This deadline is already in your tasks.")
            return redirect("task_list")
        return response


class TaskUpdateView(OwnTaskMixin, FormErrorMessageMixin, SuccessMessageMixin, UpdateView):
    template_name = "dashboard/task_form.html"
    success_url = reverse_lazy("task_list")
    success_message = "Task updated."

    def get_form_class(self):
        # A linked task only lets the student change the rating and notes.
        return LinkedTaskForm if self.object.deadline_id else TaskForm

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        if not self.object.deadline_id:
            kwargs["student"] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["deadline"] = self.object.deadline
        return context


class TaskDeleteView(OwnTaskMixin, SuccessMessageMixin, DeleteView):
    template_name = "dashboard/task_confirm_delete.html"
    context_object_name = "task"
    success_url = reverse_lazy("task_list")
    success_message = "Task deleted."


class TaskStatusView(StudentRequiredMixin, View):
    """Starts, completes or reopens a task. POST only."""

    def post(self, request, pk, action):
        task = get_object_or_404(Task, pk=pk, student=request.user)
        if action == "start" and task.status == Task.Status.PENDING:
            task.start()
            messages.success(request, f"Started: {task.title}")
        elif action == "complete" and not task.is_completed:
            task.complete()
            messages.success(request, f"Done: {task.title}")
        elif action == "reopen" and task.is_completed:
            task.reopen()
            messages.success(request, f"Reopened: {task.title}")
        else:
            messages.error(request, "That action is not possible for this task.")
        # Buttons on the Focus One page send from=focus, so the student stays there.
        if request.POST.get("from") == "focus":
            return redirect("focus_one")
        return redirect("task_list")


# ---------- Student: Focus One ----------


def due_phrase(task):
    """A short sentence for the Focus One page, like "It's due today."."""
    if task.is_overdue:
        return "It's overdue."
    days = (timezone.localdate(task.due_at) - timezone.localdate()).days
    if days == 0:
        return "It's due today."
    if days == 1:
        return "It's due tomorrow."
    return f"It's due in {days} days."


class FocusOneView(StudentRequiredMixin, TemplateView):
    """BR-19: shows only the open task with the highest priority score."""

    template_name = "dashboard/focus_one.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        Task.refresh_scores(self.request.user)
        open_tasks = Task.objects.filter(student=self.request.user).exclude(status=Task.Status.COMPLETED)

        # Skipped tasks are remembered until the student logs out.
        skipped = self.request.session.get("skipped_tasks", [])
        task = open_tasks.exclude(pk__in=skipped).select_related("section__course").first()
        if task is None and skipped:
            # Everything was skipped, so start again from the top.
            self.request.session["skipped_tasks"] = []
            task = open_tasks.select_related("section__course").first()
            context["started_over"] = True

        context["task"] = task
        context["open_count"] = open_tasks.count()
        if task:
            context["due_phrase"] = due_phrase(task)
        return context


class FocusSkipView(StudentRequiredMixin, View):
    """Skips the Focus One task and shows the next one. POST only."""

    def post(self, request, pk):
        task = get_object_or_404(Task, pk=pk, student=request.user)
        if task.is_completed:
            messages.error(request, "Completed tasks cannot be skipped.")
            return redirect("focus_one")
        task.log(TaskEvent.Type.SKIPPED)  # BR-20
        skipped = request.session.get("skipped_tasks", [])
        if task.pk not in skipped:
            skipped.append(task.pk)
        request.session["skipped_tasks"] = skipped
        messages.info(request, f"Skipped for now: {task.title}")
        return redirect("focus_one")
