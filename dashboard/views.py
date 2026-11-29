from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.contrib.messages.views import SuccessMessageMixin
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, DeleteView, DetailView, FormView, ListView, TemplateView, UpdateView

from accounts.models import CustomUser

from .forms import CourseForm, DeadlineForm, JoinSectionForm, SectionForm
from .models import Course, Deadline, Enrollment, Section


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


class StudentDashboardView(StudentRequiredMixin, TemplateView):
    template_name = "dashboard/student.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["section_count"] = Enrollment.objects.filter(student=self.request.user).count()
        context["upcoming_count"] = Deadline.objects.filter(
            section__students=self.request.user, due_at__gt=timezone.now()
        ).count()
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


class CourseCreateView(InstructorRequiredMixin, SuccessMessageMixin, CreateView):
    form_class = CourseForm
    template_name = "dashboard/course_form.html"
    success_url = reverse_lazy("section_create")
    success_message = "Course %(course_code)s was added. Now create a section for it."


class OwnSectionMixin(InstructorRequiredMixin):
    """Instructors only reach their own sections. Any other section gives a 404."""

    def get_queryset(self):
        return Section.objects.filter(instructor=self.request.user)


class SectionListView(OwnSectionMixin, ListView):
    template_name = "dashboard/section_list.html"
    context_object_name = "sections"


class SectionDetailView(OwnSectionMixin, DetailView):
    template_name = "dashboard/section_detail.html"
    context_object_name = "section"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["upcoming"], context["past"] = split_by_due(self.object.deadlines.all())
        return context


class SectionCreateView(InstructorRequiredMixin, SuccessMessageMixin, CreateView):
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


class SectionUpdateView(OwnSectionMixin, SuccessMessageMixin, UpdateView):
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
        messages.success(self.request, "Section deleted.")
        return super().form_valid(form)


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


class DeadlineCreateView(InstructorRequiredMixin, SuccessMessageMixin, CreateView):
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


class DeadlineUpdateView(OwnDeadlineMixin, SuccessMessageMixin, UpdateView):
    form_class = DeadlineForm
    template_name = "dashboard/deadline_form.html"
    success_message = "Deadline updated."

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instructor"] = self.request.user
        return kwargs

    def get_success_url(self):
        return reverse("section_detail", args=[self.object.section_id])


class DeadlineDeleteView(OwnDeadlineMixin, SuccessMessageMixin, DeleteView):
    template_name = "dashboard/deadline_confirm_delete.html"
    context_object_name = "deadline"
    success_message = "Deadline deleted."

    def get_success_url(self):
        return reverse("section_detail", args=[self.object.section_id])


# ---------- Student: enrollment and deadlines ----------


class StudentSectionsView(StudentRequiredMixin, FormView):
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
        Enrollment.objects.create(student=self.request.user, section=form.section)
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
        return context
