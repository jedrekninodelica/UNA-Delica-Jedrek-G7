from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.contrib.messages.views import SuccessMessageMixin
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.views import View
from django.views.generic import CreateView, DeleteView, DetailView, FormView, ListView, TemplateView, UpdateView

from accounts.models import CustomUser

from .forms import CourseForm, JoinSectionForm, SectionForm
from .models import Course, Enrollment, Section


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


class InstructorRequiredMixin(RoleRequiredMixin):
    required_role = CustomUser.Role.INSTRUCTOR


class StudentRequiredMixin(RoleRequiredMixin):
    required_role = CustomUser.Role.STUDENT


class StudentDashboardView(StudentRequiredMixin, TemplateView):
    template_name = "dashboard/student.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["section_count"] = Enrollment.objects.filter(student=self.request.user).count()
        return context


class InstructorDashboardView(InstructorRequiredMixin, TemplateView):
    template_name = "dashboard/instructor.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        my_sections = Section.objects.filter(instructor=self.request.user, is_active=True)
        context["section_count"] = my_sections.count()
        # distinct: a student in two of my sections is counted once.
        context["student_count"] = (
            Enrollment.objects.filter(section__in=my_sections).values("student").distinct().count()
        )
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
        return (
            Section.objects.filter(instructor=self.request.user)
            .select_related("course")
            .annotate(student_count=Count("enrollments"))
        )


class SectionListView(OwnSectionMixin, ListView):
    template_name = "dashboard/section_list.html"
    context_object_name = "sections"


class SectionDetailView(OwnSectionMixin, DetailView):
    template_name = "dashboard/section_detail.html"
    context_object_name = "section"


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


# ---------- Student: enrollment ----------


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
