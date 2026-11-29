from django import forms

from .models import Course, Enrollment, Section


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
