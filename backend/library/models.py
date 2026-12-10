from django.db import models
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.utils.html import MAX_URL_LENGTH
from accounts.models import UserProfile, EducationLevel, year_level_validator
from django.contrib.postgres.fields import ArrayField
from pgvector.django import VectorField

# Dimension of the Libby embedding vectors; must match LIBBY_EMBED_DIM and the vector(n) columns.
EMBED_DIM = 1536

class StatusChoices(models.TextChoices):
    ACTIVE = 'Active'
    DUE = 'Due'
    OVERDUE = 'Overdue'
    PENDING = 'Pending'
    RETURNED = 'Returned'
    CANCELLED = 'Cancelled'
    COMPLETED = 'Completed'

class ItemType(models.TextChoices):
    BOOK = 'book', 'Book'
    THESIS = 'thesis', 'Thesis' # hard-bound student capstone research

class ConditionChoices(models.TextChoices):
    GOOD = 'good', 'Good'
    LOST = 'lost', 'Lost'
    DAMAGED = 'damaged', 'Damaged'

# Manages books
class Books(models.Model):
    item_type = models.CharField(
        max_length=20,
        choices=ItemType.choices,
        default=ItemType.BOOK,
    )

    is_archived = models.BooleanField(
        default=False
    )

    call_number = models.CharField(
        max_length=50,
        unique=True
    )

    # Theses usually have no ISBN, so never use it as an item's identity; use the primary key.
    isbn = models.CharField(
        max_length=13,
        blank=True,
    )

    # title/author feed the generated books.search_tsv column (migration 0021_libby_search); changing their type
    # needs that column dropped and re-added in the same migration.
    title = models.CharField(
        max_length=300
    )

    author = models.CharField(
        max_length=100
    )

    edition = models.CharField(
        max_length=50,
        blank=True
    )

    description = models.TextField(
        blank=True,
        null=True
    )

    tags = models.JSONField(
        default=list,
        blank=True
    )

    publisher = models.CharField(
        max_length=100
    )

    year_published = models.CharField(
        max_length=4
    )

    pages = models.CharField(
        max_length=50
    )

    #Media
    cover_url = models.CharField(
        max_length=2048,
        blank=True,
        null=True,
    )

    # Libby embedding of title/author/tags/description; written only by the embed_books command.
    embedding = VectorField(dimensions=EMBED_DIM, null=True, blank=True)
    embedding_model = models.CharField(max_length=100, null=True, blank=True)
    embedding_hash = models.CharField(max_length=64, null=True, blank=True)

    class Meta:
        db_table = 'books'
        constraints = [
            # Many items may lack an ISBN; a present ISBN still identifies one title.
            models.UniqueConstraint(
                fields=['isbn'],
                condition=~models.Q(isbn=''),
                name='books_isbn_unique_nonblank',
            ),
        ]

# One physical item of a title; condition and acquisition belong to the item, not the title.
class BookCopy(models.Model):
    book = models.ForeignKey(
        Books,
        on_delete=models.CASCADE,
        related_name='copies'
    )

    # Shown as "c.2"; never reused, so archived copies keep their number.
    copy_number = models.PositiveIntegerField()

    # The barcode. Blank until the library supplies one; never invent values.
    accession_number = models.CharField(
        max_length=50,
        blank=True
    )

    # Lost or damaged copies leave the circulating collection until restored to good.
    condition = models.CharField(
        max_length=20,
        choices=ConditionChoices.choices,
        default=ConditionChoices.GOOD,
    )

    date_acquired = models.CharField(
        max_length=100,
        blank=True
    )

    # A withdrawn copy; kept so its loan history survives.
    is_archived = models.BooleanField(
        default=False
    )

    class Meta:
        db_table = 'book_copies'
        constraints = [
            models.UniqueConstraint(
                fields=['book', 'copy_number'],
                name='book_copy_number_unique',
            ),
            models.UniqueConstraint(
                fields=['accession_number'],
                condition=~models.Q(accession_number=''),
                name='book_copy_accession_unique_nonblank',
            ),
        ]

    def __str__(self):
        return f'{self.book_id} c.{self.copy_number}'

# Precomputed "books to recommend" for a title; rebuilt explicitly, never by signals.
class BookRecommendation(models.Model):
    book = models.ForeignKey(
        Books,
        on_delete=models.CASCADE,
        related_name='recommendations'
    )

    recommended = models.ForeignKey(
        Books,
        on_delete=models.CASCADE,
        related_name='+'
    )

    rank = models.PositiveSmallIntegerField()

    score = models.FloatField()

    matched_terms = models.JSONField(
        default=list
    )

    class Meta:
        db_table = 'book_recommendations'
        ordering = ['book_id', 'rank']
        constraints = [
            models.UniqueConstraint(
                fields=['book', 'rank'],
                name='book_recommendation_rank_unique',
            ),
            models.UniqueConstraint(
                fields=['book', 'recommended'],
                name='book_recommendation_pair_unique',
            ),
            models.CheckConstraint(
                condition=~models.Q(book=models.F('recommended')),
                name='book_recommendation_not_self',
            ),
        ]

class BorrowRecords(models.Model):
    user = models.ForeignKey(
        UserProfile,
        on_delete=models.CASCADE
    )

    # A loan names the exact item; the title is reached through copy__book.
    copy = models.ForeignKey(
        BookCopy,
        on_delete=models.CASCADE,
        related_name='loans'
    )

    borrow_date = models.DateTimeField(
        blank=True,
        null=True,
    )

    return_date = models.DateField(
        blank=True,
        null=True
    )

    due_date = models.DateField(
        blank=True,
        null=True
    )

    status = models.CharField(
        max_length=20,
        choices=StatusChoices.choices,
        default=StatusChoices.PENDING,
    )

    class Meta:
        db_table = 'borrow_records'
        indexes = [models.Index(fields=['user', 'borrow_date'], name='loan_user_borrow_idx')]
        constraints = [
            # A copy can be requested or out to one borrower at a time.
            models.UniqueConstraint(
                fields=['copy'],
                condition=models.Q(status__in=[
                    StatusChoices.PENDING, StatusChoices.ACTIVE, StatusChoices.DUE, StatusChoices.OVERDUE,
                ]),
                name='loan_one_open_per_copy',
            ),
        ]

    # Read-only convenience for non-ORM code (e.g. the CSV export); queries use copy__book.
    @property
    def book(self):
        return self.copy.book

class RoomReservation(models.Model):
    user = models.ForeignKey(
        UserProfile,
        on_delete=models.CASCADE
    )

    campus = models.CharField(max_length=100)
    department = models.CharField(max_length=100)

    participants = ArrayField(
        models.CharField(max_length=100),
        default=list,
        blank=True,
    )

    lrc = models.CharField(max_length=100)
    room = models.CharField(max_length=100)
    start_time = models.TimeField()
    end_time = models.TimeField()

    status = models.CharField(
        max_length=20,
        choices=StatusChoices.choices,
        default=StatusChoices.PENDING,
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at= models.DateTimeField(auto_now=True)

class AttendanceRecords(models.Model):
    user = models.ForeignKey(
        UserProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    );

    guest_id = models.CharField(
        max_length=11,
        null=True,
        blank=True
    )

    time = models.TimeField(auto_now_add=True)
    date = models.DateField(auto_now_add=True)

    class Meta:
        db_table = 'attendance_records'


def effective_academic_terms(terms, year_level):
    """Choose cohort overrides before filtering dates, including future overrides."""
    selected = {}
    for term in terms:
        key = (term.academic_year, term.semester)
        if term.year_level == year_level and year_level:
            selected[key] = term
        elif not term.year_level and (key not in selected or not selected[key].year_level):
            selected[key] = term
    return list(selected.values())

class AcademicYear(models.Model):
    """The full academic-year timeline for an education level and optional cohort."""

    academic_year = models.CharField(max_length=50)
    education_level = models.CharField(max_length=50, choices=EducationLevel.choices)
    year_level = models.CharField(
        max_length=50, blank=True, null=True, validators=[year_level_validator],
    )
    start_date = models.DateField()
    end_date = models.DateField()

    class Meta:
        db_table = 'academic_year'
        constraints = [
            models.UniqueConstraint(
                fields=['academic_year', 'education_level', 'year_level'],
                name='unique_academic_year_scope',
            ),
            models.UniqueConstraint(
                fields=['academic_year', 'education_level'],
                condition=models.Q(year_level__isnull=True) | models.Q(year_level=''),
                name='unique_academic_year_default',
            ),
            models.CheckConstraint(
                condition=models.Q(end_date__gte=models.F('start_date')),
                name='academic_year_valid_dates',
            ),
        ]

    def validate_semester(self, semester):
        """Keep the existing semester metadata consistent with its year timeline."""
        if (semester.academic_year != self.academic_year
                or semester.education_level != self.education_level
                or (self.year_level and semester.year_level != self.year_level)):
            raise ValidationError('Semester scope must match its academic-year timeline.')
        if semester.start_date < self.start_date or semester.end_date > self.end_date:
            raise ValidationError('Semester dates must fall within the academic-year timeline.')

    def clean(self):
        super().clean()
        if not self.start_date or not self.end_date:
            return
        if self.end_date < self.start_date:
            raise ValidationError({'end_date': 'End date must be on or after start date.'})
        if self.pk:
            for semester in self.semesters.all():
                self.validate_semester(semester)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.academic_year} / {self.education_level} / {self.year_level or "all years"}'


class AcademicTerm(models.Model):
    """One semester's calendar for an education level and optional cohort."""

    academic_year = models.CharField(
        max_length=50
    )

    # Existing semester calendars can be linked after full-year dates are configured.
    academic_year_timeline = models.ForeignKey(
        AcademicYear, on_delete=models.PROTECT, related_name='semesters',
        blank=True, null=True,
    )

    semester = models.CharField(
        max_length=50
    )
    education_level = models.CharField(
        max_length=50, choices=EducationLevel.choices
    )

    year_level = models.CharField( #optional for cases where one specific year level
        max_length=50,            #has a different Academic year schedule
        blank=True,
        null=True,
        validators=[year_level_validator],
    )

    start_date = models.DateField()

    end_date = models.DateField()

    def __str__(self):
        return f'{self.academic_year} / {self.semester} / {self.education_level} / {self.year_level or "all years"}'

    def clean(self):
        super().clean()
        if not self.start_date or not self.end_date:
            return
        if self.end_date < self.start_date:
            raise ValidationError({'end_date': 'End date must be on or after start date.'})
        if self.academic_year_timeline_id:
            timeline = AcademicYear.objects.filter(pk=self.academic_year_timeline_id).first()
            if timeline is not None:
                timeline.validate_semester(self)
        terms = list(type(self).objects.filter(education_level=self.education_level).exclude(pk=self.pk))
        terms.append(self)
        for year in {None, *(term.year_level for term in terms if term.year_level)}:
            effective = effective_academic_terms(terms, year)
            if self not in effective:
                continue
            for other in effective:
                if other is not self and self.start_date <= other.end_date and other.start_date <= self.end_date:
                    raise ValidationError('Effective academic terms cannot overlap for the same student cohort.')

    class Meta:
        db_table = 'academics_term'
        constraints = [
            models.UniqueConstraint(
                fields=['academic_year', 'semester', 'education_level', 'year_level'],
                name='unique_academic_term_scope',
            ),
            # Both NULL and an empty string represent the default year-level scope.
            models.UniqueConstraint(
                fields=['academic_year', 'semester', 'education_level'],
                condition=models.Q(year_level__isnull=True) | models.Q(year_level=''),
                name='unique_academic_term_default',
            ),
            models.CheckConstraint(
                condition=models.Q(end_date__gte=models.F('start_date')),
                name='academic_term_valid_dates',
            ),
        ]


class LoanFine(models.Model):
    """Recorded totals in PHP; returning a loan does not settle its fine."""

    loan = models.OneToOneField(BorrowRecords,
        on_delete=models.PROTECT,
        related_name='fine'
    )
    amount_assessed = models.DecimalField(max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(0)]
    )

    amount_paid = models.DecimalField(max_digits=10,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0)]
    )

    note = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'loan_fine'
        constraints = [
            models.CheckConstraint(condition=models.Q(amount_assessed__gte=0), name='fine_assessed_nonnegative'),
            models.CheckConstraint(condition=models.Q(amount_paid__gte=0), name='fine_paid_nonnegative'),
            models.CheckConstraint(condition=models.Q(amount_paid__lte=models.F('amount_assessed')), name='fine_paid_not_above_assessed'),
        ]

    def clean(self):
        super().clean()
        if self.loan_id and (not self.loan.borrow_date or self.loan.status in (StatusChoices.PENDING, StatusChoices.CANCELLED)):
            raise ValidationError({'loan': 'Fines require an actual checkout.'})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f'Loan {self.loan_id}: PHP {self.amount_assessed} assessed, {self.amount_paid} paid'


class PolicyChunk(models.Model):
    """One section of the LRC policy document, embedded for Libby's policy search."""
    source_doc = models.CharField(max_length=100)
    section = models.CharField(max_length=100)
    title = models.CharField(max_length=255)
    text = models.TextField()
    text_hash = models.CharField(max_length=64)
    embedding = VectorField(dimensions=EMBED_DIM, null=True, blank=True)
    embedding_model = models.CharField(max_length=100, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'policy_chunks'
        constraints = [
            models.UniqueConstraint(fields=['source_doc', 'section'], name='policy_chunk_doc_section_unique'),
        ]


class LibbyStatus(models.TextChoices):
    OK = 'ok'
    FALLBACK = 'fallback'
    REFUSED = 'refused'
    ERROR = 'error'
    RATE_LIMITED = 'rate_limited'


class LibbyMessageLog(models.Model):
    """One row per chat message; holds the question and answer text for the retention period."""
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    question = models.TextField()
    answer = models.TextField(blank=True)
    tools = models.JSONField(default=list)
    input_tokens = models.PositiveIntegerField(default=0)
    cached_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    reasoning_tokens = models.PositiveIntegerField(default=0)
    embed_tokens = models.PositiveIntegerField(default=0)
    latency_ms = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, choices=LibbyStatus.choices)
    model = models.CharField(max_length=100, blank=True)
    reasoning_effort = models.CharField(max_length=20, blank=True)

    class Meta:
        db_table = 'libby_message_log'


class LibbyDailyUsage(models.Model):
    """Messages a user has sent on one Manila day; the daily cap counter."""
    user = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='+')
    day = models.DateField()
    count = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = 'libby_daily_usage'
        constraints = [
            models.UniqueConstraint(fields=['user', 'day'], name='libby_usage_user_day_unique'),
        ]
