from django import forms
from django.utils import timezone

from .models import Course, Deadline, Enrollment, Section


class CourseForm(forms.ModelForm):
    class Meta:
        model = Course
        fields = ("course_code", "course_title")
        widgets = {
            "course_code": forms.TextInput(attrs={"placeholder": "IT317"}),
            "course_title": forms.TextInput(attrs={"placeholder": "Information Management 2"}),
        }

    def clean_course_code(self):
        # BR-05: "it317" and "IT317" are the same course.
        code = self.cleaned_data["course_code"].strip().upper()
        if Course.objects.filter(course_code=code).exists():
            raise forms.ValidationError("A course with this code already exists.")
        return code


class SectionForm(forms.ModelForm):
    class Meta:
        model = Section
        fields = ("course", "section_name", "term")
        widgets = {
            "section_name": forms.TextInput(attrs={"placeholder": "G7"}),
            "term": forms.TextInput(attrs={"placeholder": "S1 AY2627"}),
        }

    def clean_section_name(self):
        return self.cleaned_data["section_name"].strip().upper()

    def clean_term(self):
        return self.cleaned_data["term"].strip().upper()

    def clean(self):
        # BR-05: a section name is unique within the same course and term.
        data = super().clean()
        same = Section.objects.filter(
            course=data.get("course"), section_name=data.get("section_name"), term=data.get("term")
        ).exclude(pk=self.instance.pk)
        if same.exists():
            raise forms.ValidationError("This course already has a section with that name in that term.")
        return data


class JoinSectionForm(forms.Form):
    join_code = forms.CharField(
        max_length=8,
        widget=forms.TextInput(attrs={"placeholder": "8-character code", "autocomplete": "off"}),
    )

    def __init__(self, *args, student=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.student = student
        self.section = None

    def clean_join_code(self):
        code = self.cleaned_data["join_code"].strip().upper()
        # BR-06: the code must belong to an active section.
        self.section = Section.objects.filter(join_code=code, is_active=True).first()
        if self.section is None:
            raise forms.ValidationError("No active section uses this code. Check it with your instructor.")
        # BR-07: a student can join a section only once.
        if Enrollment.objects.filter(student=self.student, section=self.section).exists():
            raise forms.ValidationError("You already joined this section.")
        return code


class DeadlineForm(forms.ModelForm):
    class Meta:
        model = Deadline
        fields = ("section", "title", "deadline_type", "due_at", "description")
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "Midterm project"}),
            # The browser shows a date and time picker.
            "due_at": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
            "description": forms.Textarea(attrs={"rows": 3, "placeholder": "Optional details or instructions"}),
        }

    def __init__(self, *args, instructor=None, **kwargs):
        super().__init__(*args, **kwargs)
        # BR-09: the list only shows the instructor's own sections.
        if self.instance.pk:
            # Editing: all my sections, so a deadline in an archived section can still be edited.
            sections = Section.objects.filter(instructor=instructor)
        else:
            # New deadline: only my active sections (BR-08).
            sections = Section.objects.filter(instructor=instructor, is_active=True)
        self.fields["section"].queryset = sections

    def clean_section(self):
        section = self.cleaned_data["section"]
        # BR-08: a deadline cannot be moved into an archived section.
        if not section.is_active and section.pk != self.instance.section_id:
            raise forms.ValidationError("This section is archived, so it cannot get new deadlines.")
        return section

    def clean_due_at(self):
        due_at = self.cleaned_data["due_at"]
        # BR-10: a new or changed due date must be in the future.
        # Editing only the title of an old deadline is still allowed.
        changed = self.instance.pk is None or due_at != self.instance.due_at
        if changed and due_at <= timezone.now():
            raise forms.ValidationError("The due date and time must be in the future.")
        return due_at
