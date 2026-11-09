import secrets
import string
import uuid
from datetime import timedelta

from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.core.validators import FileExtensionValidator, MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.utils import timezone
from django.utils.text import slugify

from .countries import COUNTRY_CHOICES, COUNTRY_DIAL_CODES, COUNTRY_NAMES, country_flag, infer_country_code_from_number, masked_phone_number
from .storage import PrivateApplicationStorage


def make_referral_code():
    alphabet = string.ascii_uppercase + string.digits
    return "CINE" + "".join(secrets.choice(alphabet) for _ in range(6))


def default_deposit_activity_amount_bands():
    return [
        {"min_amount": "50", "max_amount": "500", "probability": "70"},
        {"min_amount": "1000", "max_amount": "3000", "probability": "20"},
        {"min_amount": "4000", "max_amount": "10000", "probability": "7"},
        {"min_amount": "10000", "max_amount": "40000", "probability": "3"},
    ]


def default_chat_reactions():
    return ["like", "heart", "fire", "clap", "dislike"]


DEMO_CHAT_COUNTRY_CODES = ("SY", "LB", "JO", "IQ", "SD", "AE", "SA", "YE")

# International mobile numbering prefixes and the number of random subscriber
# digits after each prefix. These are synthetic display identities, not accounts
# that can receive calls or messages.
DEMO_CHAT_MOBILE_PREFIXES = {
    "SY": tuple((prefix, 7) for prefix in ("91", "92", "93", "94", "95", "96", "98", "99")),
    "LB": tuple((prefix, 6) for prefix in ("3", "70", "71", "76", "78", "79", "81")),
    "JO": tuple((prefix, 6) for prefix in (
        "770", "771", "772", "775", "776", "777", "778", "779",
        "780", "781", "782", "785", "786", "787", "788", "789",
        "790", "791", "792", "795", "796", "797", "798", "799",
    )),
    "IQ": tuple((prefix, 6) for prefix in (
        *(f"75{range_digit}{unit_digit}" for range_digit in "01" for unit_digit in "0123456789"),
        "7520",
        *(f"77{range_digit}{unit_digit}" for range_digit in "01234567" for unit_digit in "0123456789"),
        "7780", "7781",
        *(f"78{range_digit}{unit_digit}" for range_digit in "01234567" for unit_digit in "0123456789"),
        *(f"788{unit_digit}" for unit_digit in "012345678"),
        *(f"790{unit_digit}" for unit_digit in "123456"),
    )),
    "SD": tuple((prefix, 7) for prefix in ("91", "92", "93", "95", "96", "99")) + (("101", 6),),
    "AE": tuple((prefix, 7) for prefix in ("50", "52", "54", "55", "56", "58")),
    "SA": tuple((prefix, 7) for prefix in ("50", "51", "53", "54", "55", "56", "57", "58", "59")),
    "YE": tuple((prefix, 7) for prefix in ("70", "71", "72", "73", "77")),
}


def make_demo_customer_number(country_code=None):
    country_code = country_code if country_code in DEMO_CHAT_COUNTRY_CODES else make_demo_country_code()
    dial_code = COUNTRY_DIAL_CODES[country_code]
    prefix, subscriber_digits = secrets.choice(DEMO_CHAT_MOBILE_PREFIXES[country_code])
    national_number = prefix + f"{secrets.randbelow(10 ** subscriber_digits):0{subscriber_digits}d}"
    return f"+{dial_code}{national_number}"


def make_demo_country_code():
    return secrets.choice(DEMO_CHAT_COUNTRY_CODES)


def join_application_photo_path(instance, filename):
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else "jpg"
    return f"join-applications/{instance.user_id}/{uuid.uuid4().hex}.{extension}"


def chat_group_image_path(instance, filename):
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else "webp"
    return f"group-chat/group-images/{uuid.uuid4().hex}.{extension}"


def chat_message_upload_path(instance, filename):
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else "bin"
    return f"group-chat/{instance.group_id}/messages/{uuid.uuid4().hex}.{extension}"


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, phone, password, **extra_fields):
        if not phone:
            raise ValueError("يجب إدخال رقم الهاتف")
        user = self.model(phone=phone.strip(), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, phone, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(phone, password, **extra_fields)

    def create_superuser(self, phone, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)
        if extra_fields.get("is_staff") is not True:
            raise ValueError("يجب أن يكون is_staff=True")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("يجب أن يكون is_superuser=True")
        return self._create_user(phone, password, **extra_fields)


class User(AbstractUser):
    username = None
    phone = models.CharField("رقم الهاتف", max_length=20, unique=True)
    country_code = models.CharField("الدولة", max_length=2, choices=COUNTRY_CHOICES, blank=True, default="")
    APPROVAL_STATUS = (
        ("approved", "مقبول"),
        ("pending", "قيد المراجعة"),
        ("rejected", "مرفوض"),
        ("blocked", "محظور"),
    )
    approval_status = models.CharField("حالة طلب الانضمام", max_length=12, choices=APPROVAL_STATUS, default="approved")
    is_fake_account = models.BooleanField("حساب وهمي", default=False)
    blocked_from_status = models.CharField(
        "الحالة قبل الحظر",
        max_length=12,
        choices=APPROVAL_STATUS,
        blank=True,
        default="",
    )
    block_reason = models.TextField("سبب الحظر", blank=True)
    balance = models.DecimalField("الرصيد", max_digits=20, decimal_places=6, default=0)
    earnings_balance = models.DecimalField("الأرباح المتاحة للسحب", max_digits=14, decimal_places=2, default=0)
    total_earned = models.DecimalField("إجمالي الأرباح", max_digits=14, decimal_places=2, default=0)
    referral_code = models.CharField("كود الدعوة", max_length=12, unique=True, blank=True)
    referred_by = models.ForeignKey("self", verbose_name="تمت دعوته بواسطة", null=True, blank=True, on_delete=models.SET_NULL, related_name="referrals")

    USERNAME_FIELD = "phone"
    REQUIRED_FIELDS = []
    objects = UserManager()

    class Meta:
        verbose_name = "مستخدم"
        verbose_name_plural = "المستخدمون"

    def save(self, *args, **kwargs):
        if not self.referral_code:
            code = make_referral_code()
            while User.objects.filter(referral_code=code).exists():
                code = make_referral_code()
            self.referral_code = code
        super().save(*args, **kwargs)

    def __str__(self):
        return self.phone

    @property
    def resolved_country_code(self):
        return self.country_code or infer_country_code_from_number(self.phone)

    @property
    def country_flag(self):
        return country_flag(self.resolved_country_code)

    @property
    def country_name(self):
        return COUNTRY_NAMES.get(self.resolved_country_code, "")

    @property
    def masked_phone(self):
        return masked_phone_number(self.phone, self.resolved_country_code)


class JoinApplication(models.Model):
    GENDER_CHOICES = (("male", "ذكر"), ("female", "أنثى"))
    MARITAL_STATUS_CHOICES = (
        ("single", "أعزب / عزباء"),
        ("married", "متزوج / متزوجة"),
        ("divorced", "مطلق / مطلقة"),
        ("widowed", "أرمل / أرملة"),
    )
    FINANCIAL_STATUS_CHOICES = (
        ("limited", "محدود"),
        ("moderate", "متوسط"),
        ("good", "جيد"),
        ("prefer_not_to_say", "أفضل عدم الإفصاح"),
    )

    user = models.OneToOneField(User, verbose_name="المتقدم", on_delete=models.CASCADE, related_name="join_application")
    full_name = models.CharField("الاسم والنسبة", max_length=160)
    father_name = models.CharField("اسم الأب", max_length=120)
    mother_name = models.CharField("اسم الأم", max_length=120)
    age = models.PositiveSmallIntegerField(
        "العمر",
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(120)],
    )
    gender = models.CharField("الجنس", max_length=12, choices=GENDER_CHOICES)
    marital_status = models.CharField("الوضع العائلي", max_length=20, choices=MARITAL_STATUS_CHOICES)
    financial_status = models.CharField("الوضع المادي", max_length=24, choices=FINANCIAL_STATUS_CHOICES)
    profile_image = models.ImageField(
        "الصورة الشخصية",
        upload_to=join_application_photo_path,
        validators=[FileExtensionValidator(("jpg", "jpeg", "png", "webp"))],
        storage=PrivateApplicationStorage(),
    )
    submitted_at = models.DateTimeField("تاريخ الإرسال", auto_now_add=True)
    updated_at = models.DateTimeField("آخر تعديل", auto_now=True)
    reviewed_at = models.DateTimeField("تاريخ المراجعة", null=True, blank=True)
    reviewed_by = models.ForeignKey(
        User,
        verbose_name="راجع الطلب",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reviewed_join_applications",
    )
    rejection_reason = models.TextField("سبب الرفض", blank=True)

    class Meta:
        ordering = ("-submitted_at", "-pk")
        verbose_name = "طلب انضمام"
        verbose_name_plural = "طلبات الانضمام"

    def __str__(self):
        return f"{self.full_name} — {self.user.phone}"


class UserNotification(models.Model):
    recipient = models.ForeignKey(
        User,
        verbose_name="المستلم",
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    related_withdrawal = models.OneToOneField(
        "WithdrawalRequest",
        verbose_name="طلب السحب المرتبط",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="completion_notification",
    )
    sender = models.ForeignKey(
        User,
        verbose_name="المرسل من الإدارة",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="sent_notifications",
    )
    title = models.CharField("العنوان", max_length=180)
    body_html = models.TextField("محتوى HTML")
    is_read = models.BooleanField("مقروء", default=False)
    created_at = models.DateTimeField("تاريخ الإرسال", auto_now_add=True)
    read_at = models.DateTimeField("تاريخ القراءة", null=True, blank=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        indexes = [
            models.Index(fields=("recipient", "is_read", "created_at"), name="notif_user_read_time_idx"),
        ]
        verbose_name = "إشعار مستخدم"
        verbose_name_plural = "إشعارات المستخدمين"

    def __str__(self):
        return f"{self.title} — {self.recipient.phone}"


class PlatformSettings(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    support_url = models.URLField("رابط الدعم الفني", max_length=500, blank=True, default="")
    minimum_deposit_amount = models.DecimalField(
        "الحد الأدنى للإيداع (USDT)",
        max_digits=20,
        decimal_places=6,
        default=100,
        validators=[MinValueValidator(0.000001)],
        help_text="الإيداعات الأقل من هذا المبلغ تسجل كرصيد غير متوقع ولا تضاف تلقائياً إلى رصيد العميل.",
    )
    default_voucher_count = models.PositiveIntegerField("القسائم المجانية عند التسجيل", default=3)
    default_voucher_amount = models.DecimalField("قيمة القسيمة الافتراضية", max_digits=12, decimal_places=2, default=100, validators=[MinValueValidator(0.01)])
    withdrawal_cooldown_enabled = models.BooleanField("تفعيل فترة الانتظار للسحب", default=True)
    withdrawal_interval_days = models.PositiveIntegerField("أيام الانتظار بين عمليات السحب", default=10)
    withdrawal_referral_gate_enabled = models.BooleanField(
        "اشتراط دعوات بعد عدد من عمليات السحب",
        default=True,
        help_text="عند التفعيل، يجب استيفاء عدد الدعوات المحدد بعد بلوغ حد السحوبات المدفوعة.",
    )
    withdrawal_referral_rules = models.TextField(
        "مراحل السحب وعدد المدعوين المطلوب",
        default="3:2",
        blank=True,
        help_text="اكتب كل مرحلة بصيغة عدد السحوبات:عدد المدعوين، مثال: 3:2, 5:4, 9:6.",
    )
    withdrawal_tax_enabled = models.BooleanField("تفعيل ضريبة السحب", default=True)
    withdrawal_tax_percent = models.DecimalField("ضريبة السحب (%)", max_digits=5, decimal_places=2, default=10, validators=[MinValueValidator(0), MaxValueValidator(100)])
    withdrawal_minimum_enabled = models.BooleanField("تفعيل الحد الأدنى للسحب", default=True)
    withdrawal_minimum_amount = models.DecimalField(
        "الحد الأدنى للسحب (USDT)",
        max_digits=12,
        decimal_places=2,
        default=5,
        validators=[MinValueValidator(0.01)],
    )
    referral_deposit_percent = models.DecimalField("عمولة الدعوة من الإيداع (%)", max_digits=5, decimal_places=2, default=1, validators=[MinValueValidator(0), MaxValueValidator(100)])
    referral_profit_percent = models.DecimalField("عمولة الدعوة من الأرباح (%)", max_digits=5, decimal_places=2, default=10, validators=[MinValueValidator(0), MaxValueValidator(100)])
    online_counter_enabled = models.BooleanField("تفعيل عداد المتصلين التجريبي", default=True)
    online_counter_min = models.PositiveIntegerField("الحد الأدنى لعداد المتصلين", default=12000)
    online_counter_max = models.PositiveIntegerField("الحد الأعلى لعداد المتصلين", default=15000)
    online_counter_step_min = models.PositiveIntegerField("أقل مقدار للتغير", default=1, validators=[MinValueValidator(1)])
    online_counter_step_max = models.PositiveIntegerField("أكبر مقدار للتغير", default=30, validators=[MinValueValidator(1)])
    online_counter_current = models.PositiveIntegerField("قيمة عداد المتصلين الحالية", default=0, editable=False)
    online_counter_updated_at = models.DateTimeField("آخر تحديث لعداد المتصلين", null=True, blank=True, editable=False)
    deposit_activity_enabled = models.BooleanField("إظهار إشعار النشاط التجريبي", default=True)
    deposit_activity_examples = models.TextField(
        "بيانات إشعار النشاط التجريبي",
        default="سوريا|0963980***|100\nالعراق|0770123***|150\nالأردن|0791234***|200\nالسودان|0912345***|300\nلبنان|031234***|250",
        help_text="سطر لكل إشعار بالصيغة الدولة|رقم الهاتف|المبلغ. هذه بيانات عرض تجريبية وليست إيداعات حقيقية.",
    )
    deposit_activity_interval_seconds = models.PositiveIntegerField(
        "الفاصل بين إشعارات النشاط (ثوانٍ)",
        default=10,
        validators=[MinValueValidator(5), MaxValueValidator(120)],
    )
    deposit_activity_min_amount = models.DecimalField(
        "أقل مبلغ لإشعار النشاط (USDT)",
        max_digits=12,
        decimal_places=2,
        default=50,
        validators=[MinValueValidator(50), MaxValueValidator(1000000)],
    )
    deposit_activity_max_amount = models.DecimalField(
        "أعلى مبلغ لإشعار النشاط (USDT)",
        max_digits=12,
        decimal_places=2,
        default=40000,
        validators=[MinValueValidator(50), MaxValueValidator(1000000)],
    )
    deposit_activity_min_interval_seconds = models.PositiveIntegerField(
        "أقل فترة بين إشعارات النشاط (ثوانٍ)",
        default=3,
        validators=[MinValueValidator(1), MaxValueValidator(300)],
    )
    deposit_activity_max_interval_seconds = models.PositiveIntegerField(
        "أعلى فترة بين إشعارات النشاط (ثوانٍ)",
        default=8,
        validators=[MinValueValidator(1), MaxValueValidator(300)],
    )
    deposit_activity_amount_bands = models.JSONField(
        "شرائح مبالغ إشعار النشاط واحتمالاتها",
        default=default_deposit_activity_amount_bands,
    )

    class Meta:
        verbose_name = "إعدادات المنصة"
        verbose_name_plural = "إعدادات المنصة"

    def __str__(self):
        return "إعدادات المنصة"


class SupportOption(models.Model):
    title = models.CharField("اسم العرض", max_length=100)
    url = models.URLField("الرابط", max_length=500)
    image = models.ImageField("الصورة", upload_to="support_options/", blank=True)
    image_url = models.URLField("رابط الصورة", max_length=500, blank=True)
    sort_order = models.PositiveIntegerField("ترتيب العرض", default=0)
    is_active = models.BooleanField("مفعّل", default=True)
    show_on_auth_pages = models.BooleanField(
        "إظهاره في تسجيل الدخول والتسجيل",
        default=False,
        help_text="يعرض هذا الخيار في صفحتي تسجيل الدخول وإنشاء الحساب عند تفعيله.",
    )
    created_at = models.DateTimeField("تاريخ الإضافة", auto_now_add=True)

    class Meta:
        ordering = ("sort_order", "pk")
        verbose_name = "خيار دعم فني"
        verbose_name_plural = "خيارات الدعم الفني"

    def __str__(self):
        return self.title


class Film(models.Model):
    class DurationUnit(models.TextChoices):
        SECONDS = "seconds", "ثوانٍ"
        MINUTES = "minutes", "دقائق"
        HOURS = "hours", "ساعات"
        DAYS = "days", "أيام"

    class ExpiryUnit(models.TextChoices):
        MINUTES = "minutes", "دقائق"
        HOURS = "hours", "ساعات"
        DAYS = "days", "أيام"

    title = models.CharField("اسم الفيلم", max_length=180)
    description = models.TextField("نبذة", blank=True)
    image_url = models.URLField("رابط صورة الفيلم", max_length=500, blank=True)
    external_url = models.URLField("رابط الفيلم المطلوب للاستثمار", max_length=500)
    investment_code = models.CharField("كود الاستثمار", max_length=48)
    waiting_duration = models.PositiveIntegerField("مدة الاستثمار", default=10, validators=[MinValueValidator(1)])
    waiting_unit = models.CharField("وحدة مدة الاستثمار", max_length=8, choices=DurationUnit.choices, default=DurationUnit.DAYS)
    profit_percent = models.DecimalField("نسبة الربح (%)", max_digits=6, decimal_places=2, default=3, validators=[MinValueValidator(0), MaxValueValidator(100)])
    minimum_investment_amount = models.DecimalField(
        "الحد الأدنى للاستثمار من الرصيد (USDT)",
        max_digits=12,
        decimal_places=2,
        default=100,
        validators=[MinValueValidator(0.01)],
        help_text="يُطبّق عند اختيار الاستثمار من الرصيد. القيمة الافتراضية 100 USDT.",
    )
    link_expiry_duration = models.PositiveIntegerField(
        "مدة صلاحية الرابط",
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        help_text="اتركها فارغة ليبقى الرابط صالحاً دون انتهاء محدد.",
    )
    link_expiry_unit = models.CharField("وحدة صلاحية الرابط", max_length=8, choices=ExpiryUnit.choices, default=ExpiryUnit.DAYS)
    link_expires_at = models.DateTimeField("انتهاء صلاحية الرابط", null=True, blank=True, editable=False)
    active = models.BooleanField("متاح للاستثمار", default=True)
    created_at = models.DateTimeField("تاريخ الإضافة", auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        verbose_name = "فيلم"
        verbose_name_plural = "الأفلام"

    def __str__(self):
        return self.title

    @property
    def is_expired(self):
        return self.link_expires_at is not None and timezone.now() >= self.link_expires_at

    def save(self, *args, **kwargs):
        expiry_changed = self._state.adding
        if not expiry_changed and self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                "link_expiry_duration", "link_expiry_unit"
            ).first()
            expiry_changed = previous is not None and (
                previous["link_expiry_duration"] != self.link_expiry_duration
                or previous["link_expiry_unit"] != self.link_expiry_unit
            )
        if expiry_changed:
            if self.link_expiry_duration:
                self.link_expires_at = timezone.now() + timedelta(
                    **{self.link_expiry_unit: self.link_expiry_duration}
                )
            else:
                self.link_expires_at = None
            update_fields = kwargs.get("update_fields")
            if update_fields is not None:
                kwargs["update_fields"] = set(update_fields) | {"link_expires_at"}
        super().save(*args, **kwargs)


class InvestmentAutoPostLink(models.Model):
    class Status(models.TextChoices):
        AVAILABLE = "available", "في السلة"
        USED = "used", "تم النشر"

    title = models.CharField("اسم الفيلم", max_length=180)
    description = models.TextField("نبذة الفيلم", blank=True)
    external_url = models.URLField("رابط الاستثمار", max_length=500)
    image_url = models.URLField("رابط صورة خارجي", max_length=500, blank=True)
    image = models.ImageField(
        "صورة الفيلم",
        upload_to="investment_link_basket/",
        blank=True,
        validators=[FileExtensionValidator(("jpg", "jpeg", "png", "webp"))],
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.AVAILABLE)
    created_by = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_investment_auto_post_links",
    )
    used_film = models.ForeignKey(
        Film,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="auto_post_source_links",
    )
    used_at = models.DateTimeField("وقت الاستخدام", null=True, blank=True)
    created_at = models.DateTimeField("تاريخ الإضافة", auto_now_add=True)

    class Meta:
        ordering = ("status", "created_at", "pk")
        verbose_name = "رابط جاهز للنشر"
        verbose_name_plural = "سلة روابط الاستثمار"

    def __str__(self):
        return f"{self.title} — {self.get_status_display()}"


class InvestmentAutoPostSchedule(models.Model):
    name = models.CharField("اسم الجدولة", max_length=120)
    enabled = models.BooleanField("مفعّلة", default=False)
    group = models.ForeignKey("ChatGroup", verbose_name="مجموعة النشر", on_delete=models.PROTECT, related_name="investment_auto_post_schedules")
    sender = models.ForeignKey(User, verbose_name="الناشر", on_delete=models.PROTECT, related_name="investment_auto_post_schedules")
    timezone_name = models.CharField("المنطقة الزمنية", max_length=64, default="Asia/Damascus")
    publish_times = models.JSONField("أوقات النشر اليومية", default=list)
    waiting_duration = models.PositiveIntegerField("مدة الاستثمار", default=10, validators=[MinValueValidator(1)])
    waiting_unit = models.CharField("وحدة مدة الاستثمار", max_length=8, choices=Film.DurationUnit.choices, default=Film.DurationUnit.DAYS)
    minimum_investment_amount = models.DecimalField("الحد الأدنى للاستثمار (USDT)", max_digits=12, decimal_places=2, default=100, validators=[MinValueValidator(0.01)])
    profit_percent = models.DecimalField("نسبة الربح (%)", max_digits=6, decimal_places=2, default=3, validators=[MinValueValidator(0), MaxValueValidator(100)])
    link_expiry_duration = models.PositiveIntegerField("مدة صلاحية الرابط", null=True, blank=True, default=1, validators=[MinValueValidator(1)])
    link_expiry_unit = models.CharField("وحدة صلاحية الرابط", max_length=8, choices=Film.ExpiryUnit.choices, default=Film.ExpiryUnit.DAYS)
    message_template = models.TextField(
        "قالب رسالة المجموعة",
        default="أهلاً بكم\nهذا هو رابط الاستثمار: {link}\nكود الاستثمار: {code}\nمدة الاستثمار: {duration}\nالحد الأدنى: {minimum} USDT",
    )
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="created_investment_auto_post_schedules")
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    updated_at = models.DateTimeField("آخر تعديل", auto_now=True)

    class Meta:
        ordering = ("name", "pk")
        verbose_name = "جدولة نشر استثمار"
        verbose_name_plural = "جداول نشر الاستثمارات"

    def __str__(self):
        return self.name


class InvestmentAutoPostRun(models.Model):
    class Status(models.TextChoices):
        SENT = "sent", "تم النشر"
        FAILED = "failed", "فشل النشر"

    schedule = models.ForeignKey(InvestmentAutoPostSchedule, on_delete=models.CASCADE, related_name="runs")
    scheduled_at = models.DateTimeField("موعد النشر المحدد")
    status = models.CharField("الحالة", max_length=8, choices=Status.choices)
    link_item = models.ForeignKey(InvestmentAutoPostLink, null=True, blank=True, on_delete=models.SET_NULL, related_name="runs")
    film = models.ForeignKey(Film, null=True, blank=True, on_delete=models.SET_NULL, related_name="auto_post_runs")
    message = models.ForeignKey("ChatMessage", null=True, blank=True, on_delete=models.SET_NULL, related_name="investment_auto_post_runs")
    error = models.TextField("تفاصيل الخطأ", blank=True)
    created_at = models.DateTimeField("وقت التنفيذ", auto_now_add=True)

    class Meta:
        ordering = ("-scheduled_at", "-pk")
        constraints = [models.UniqueConstraint(fields=("schedule", "scheduled_at"), name="auto_post_sched_slot_uniq")]
        verbose_name = "تنفيذ نشر استثمار مجدول"
        verbose_name_plural = "سجل نشر الاستثمارات المجدول"


class InvestmentVoucher(models.Model):
    class Status(models.TextChoices):
        AVAILABLE = "available", "متاحة"
        USED = "used", "مستخدمة"
        REVOKED = "revoked", "ملغاة"

    user = models.ForeignKey(User, verbose_name="المستخدم", on_delete=models.CASCADE, related_name="vouchers")
    amount = models.DecimalField("قيمة القسيمة", max_digits=12, decimal_places=2, validators=[MinValueValidator(0.01)])
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.AVAILABLE)
    created_at = models.DateTimeField("تاريخ الإصدار", auto_now_add=True)
    used_at = models.DateTimeField("تاريخ الاستخدام", null=True, blank=True)

    class Meta:
        ordering = ("created_at",)
        verbose_name = "قسيمة استثمار"
        verbose_name_plural = "قسائم الاستثمار"

    def __str__(self):
        return f"{self.user.phone} — {self.amount} USDT ({self.get_status_display()})"


class Investment(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "قيد الاستثمار"
        COMPLETED = "completed", "مكتمل"

    class FundingSource(models.TextChoices):
        VOUCHER = "voucher", "قسيمة استثمار"
        BALANCE = "balance", "الرصيد"

    user = models.ForeignKey(User, verbose_name="المستخدم", on_delete=models.CASCADE, related_name="investments")
    film = models.ForeignKey(Film, verbose_name="الفيلم", on_delete=models.PROTECT, related_name="investments")
    voucher = models.OneToOneField(InvestmentVoucher, verbose_name="القسيمة", null=True, blank=True, on_delete=models.PROTECT, related_name="investment")
    funding_source = models.CharField("طريقة الاستثمار", max_length=10, choices=FundingSource.choices, default=FundingSource.VOUCHER)
    film_title = models.CharField("اسم الفيلم", max_length=180)
    film_image_url = models.URLField("صورة الفيلم", max_length=500, blank=True)
    film_url = models.URLField("رابط الفيلم", max_length=500)
    amount = models.DecimalField("مبلغ الاستثمار", max_digits=20, decimal_places=6)
    profit_percent = models.DecimalField("نسبة الربح وقت الاستثمار (%)", max_digits=6, decimal_places=2)
    expected_profit = models.DecimalField("الربح المتوقع", max_digits=12, decimal_places=2)
    realized_profit = models.DecimalField("الربح المحقق", max_digits=12, decimal_places=2, default=0)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.ACTIVE)
    invested_at = models.DateTimeField("تاريخ الاستثمار", default=timezone.now)
    matures_at = models.DateTimeField("موعد اكتمال الاستثمار")
    settled_at = models.DateTimeField("تاريخ احتساب الربح", null=True, blank=True)

    class Meta:
        ordering = ("-invested_at",)
        verbose_name = "استثمار"
        verbose_name_plural = "الاستثمارات"

    def __str__(self):
        return f"{self.film_title} — {self.user.phone}"


class DemoInvestment(models.Model):
    class Status(models.TextChoices):
        COMPLETED = "completed", "مكتمل"

    user = models.ForeignKey(User, verbose_name="حساب الاختبار", on_delete=models.CASCADE, related_name="demo_investments")
    film_title = models.CharField("اسم الفيلم", max_length=180)
    amount = models.DecimalField("مبلغ الاستثمار", max_digits=20, decimal_places=6)
    profit_percent = models.DecimalField("نسبة الربح (%)", max_digits=6, decimal_places=2)
    realized_profit = models.DecimalField("الربح التجريبي", max_digits=20, decimal_places=2)
    profit_credited = models.BooleanField("أضيف إلى رصيد الأرباح", default=False, editable=False)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.COMPLETED, editable=False)
    invested_at = models.DateTimeField("تاريخ الاستثمار")
    created_by = models.ForeignKey(
        User,
        verbose_name="أنشأه",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_demo_investments",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)

    class Meta:
        ordering = ("-invested_at", "-pk")
        constraints = [
            models.UniqueConstraint(fields=("user", "film_title"), name="demo_user_film_title_uniq"),
        ]
        verbose_name = "استثمار تجريبي"
        verbose_name_plural = "الاستثمارات التجريبية"

    def __str__(self):
        return f"{self.film_title} — {self.user.phone} (تجريبي)"

    @property
    def is_demo(self):
        return True

    @property
    def film_image_url(self):
        return ""

    @property
    def expected_profit(self):
        return self.realized_profit

    @property
    def matures_at(self):
        return self.invested_at


class Wallet(models.Model):
    user = models.OneToOneField(User, verbose_name="المستخدم", on_delete=models.CASCADE, related_name="wallet")
    address = models.CharField("عنوان TRON TRC20", max_length=64, unique=True)
    encrypted_private_key = models.TextField("المفتاح الخاص المشفر")
    usdt_balance = models.DecimalField("رصيد USDT على الشبكة", max_digits=20, decimal_places=6, default=0)
    balance_checked_at = models.DateTimeField("آخر تحديث للرصيد", null=True, blank=True)
    created_at = models.DateTimeField("تاريخ إنشاء المحفظة", auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        verbose_name = "محفظة TRON"
        verbose_name_plural = "محافظ TRON"

    def __str__(self):
        return f"{self.user.phone} — {self.address}"


class WalletSyncRun(models.Model):
    class Status(models.TextChoices):
        RUNNING = "running", "جارٍ"
        SUCCEEDED = "succeeded", "ناجح"
        PARTIAL = "partial", "اكتمل مع أخطاء"
        FAILED = "failed", "فشل"

    class Trigger(models.TextChoices):
        SCHEDULED = "scheduled", "مجدول"
        MANUAL = "manual", "يدوي"

    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.RUNNING)
    trigger = models.CharField("طريقة التشغيل", max_length=12, choices=Trigger.choices, default=Trigger.SCHEDULED)
    requested_by = models.ForeignKey(
        User,
        verbose_name="طلب المزامنة بواسطة",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="wallet_sync_runs",
    )
    started_at = models.DateTimeField("وقت البدء", default=timezone.now)
    completed_at = models.DateTimeField("وقت الانتهاء", null=True, blank=True)
    total_wallets = models.PositiveIntegerField("عدد المحافظ", default=0)
    updated_wallets = models.PositiveIntegerField("المحافظ التي تمت مزامنتها", default=0)
    imported_deposits = models.PositiveIntegerField("الإيداعات المكتشفة", default=0)
    failed_wallets = models.PositiveIntegerField("المحافظ التي تعذر تحديثها", default=0)
    errors = models.JSONField("تفاصيل الأخطاء", default=list, blank=True)

    class Meta:
        ordering = ("-started_at", "-pk")
        verbose_name = "عملية مزامنة محافظ"
        verbose_name_plural = "عمليات مزامنة المحافظ"


class ServiceHeartbeat(models.Model):
    component = models.CharField("المكوّن", max_length=40, unique=True)
    last_seen_at = models.DateTimeField("آخر نبضة", default=timezone.now)
    details = models.CharField("تفاصيل", max_length=240, blank=True)

    class Meta:
        verbose_name = "نبضة خدمة"
        verbose_name_plural = "نبضات الخدمات"


class Deposit(models.Model):
    class Source(models.TextChoices):
        MANUAL = "manual", "يدوي"
        TRON = "tron", "TRON TRC20"

    class Status(models.TextChoices):
        PENDING = "pending", "قيد المراجعة"
        UNEXPECTED = "unexpected", "أقل من الحد الأدنى — رصيد غير متوقع"
        APPROVED = "approved", "مقبول"
        REJECTED = "rejected", "مرفوض"

    user = models.ForeignKey(User, verbose_name="المستخدم", on_delete=models.CASCADE, related_name="deposits")
    wallet = models.ForeignKey(Wallet, verbose_name="المحفظة", null=True, blank=True, on_delete=models.SET_NULL, related_name="deposits")
    amount = models.DecimalField("المبلغ", max_digits=20, decimal_places=6, validators=[MinValueValidator(0.000001)])
    reference = models.CharField("مرجع التحويل", max_length=180, blank=True)
    transaction_id = models.CharField("معرّف معاملة TRON", max_length=128, unique=True, null=True, blank=True)
    source = models.CharField("مصدر الإيداع", max_length=12, choices=Source.choices, default=Source.MANUAL)
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.PENDING)
    occurred_at = models.DateTimeField("وقت التحويل على الشبكة", null=True, blank=True)
    created_at = models.DateTimeField("تاريخ الإضافة", auto_now_add=True)
    processed_at = models.DateTimeField("تاريخ المعالجة", null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        verbose_name = "إيداع"
        verbose_name_plural = "الإيداعات"

    def __str__(self):
        return f"{self.user.phone} — {self.amount} USDT"


class InternalBalanceCredit(models.Model):
    user = models.ForeignKey(
        User,
        verbose_name="المستخدم",
        on_delete=models.CASCADE,
        related_name="internal_balance_credits",
    )
    admin = models.ForeignKey(
        User,
        verbose_name="منفذ العملية",
        on_delete=models.PROTECT,
        related_name="issued_internal_balance_credits",
    )
    amount = models.DecimalField(
        "المبلغ",
        max_digits=20,
        decimal_places=6,
        validators=[MinValueValidator(0.000001)],
    )
    internal_note = models.CharField("ملاحظة داخلية", max_length=240, blank=True)
    created_at = models.DateTimeField("تاريخ الإضافة", auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        verbose_name = "إضافة رصيد داخلية"
        verbose_name_plural = "إضافات الرصيد الداخلية"

    def __str__(self):
        return f"{self.user.phone} — {self.amount} USDT"


class ReferralCommission(models.Model):
    class Source(models.TextChoices):
        DEPOSIT = "deposit", "إيداع"
        PROFIT = "profit", "أرباح استثمار"

    class Wallet(models.TextChoices):
        BALANCE = "balance", "الرصيد"
        EARNINGS = "earnings", "الأرباح"

    referrer = models.ForeignKey(User, verbose_name="صاحب كود الدعوة", on_delete=models.CASCADE, related_name="referral_commissions")
    referred_user = models.ForeignKey(User, verbose_name="المستخدم المدعو", on_delete=models.CASCADE, related_name="referral_commissions_received")
    source = models.CharField("مصدر العمولة", max_length=12, choices=Source.choices)
    source_id = models.PositiveBigIntegerField("رقم العملية")
    wallet = models.CharField("المحفظة", max_length=12, choices=Wallet.choices)
    percent = models.DecimalField("النسبة وقت الاحتساب (%)", max_digits=5, decimal_places=2)
    amount = models.DecimalField("قيمة العمولة", max_digits=14, decimal_places=2)
    created_at = models.DateTimeField("تاريخ الاحتساب", auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [models.UniqueConstraint(fields=("source", "source_id"), name="unique_referral_commission_source")]
        verbose_name = "عمولة دعوة"
        verbose_name_plural = "عمولات الدعوات"

    def __str__(self):
        return f"{self.referrer.phone} — {self.amount} USDT"


class WithdrawalRequest(models.Model):
    DISPLAY_NUMBER_OFFSET = 34262

    class Status(models.TextChoices):
        PENDING = "pending", "قيد المراجعة"
        PAID = "paid", "مدفوع"
        REJECTED = "rejected", "مرفوض"

    user = models.ForeignKey(User, verbose_name="المستخدم", on_delete=models.CASCADE, related_name="withdrawals")
    amount = models.DecimalField("المبلغ قبل الضريبة", max_digits=14, decimal_places=2, validators=[MinValueValidator(0.01)])
    tax_percent = models.DecimalField("نسبة الضريبة وقت الطلب (%)", max_digits=5, decimal_places=2, default=0)
    tax_amount = models.DecimalField("قيمة الضريبة", max_digits=14, decimal_places=2, default=0)
    net_amount = models.DecimalField("المبلغ الصافي", max_digits=14, decimal_places=2, default=0)
    wallet_address = models.CharField(
        "عنوان USDT TRC20",
        max_length=64,
        validators=[RegexValidator(r"^T[1-9A-HJ-NP-Za-km-z]{33}$", "أدخل عنوان TRON TRC20 صحيحاً.")],
    )
    status = models.CharField("الحالة", max_length=12, choices=Status.choices, default=Status.PENDING)
    requested_at = models.DateTimeField("تاريخ الطلب", auto_now_add=True)
    processed_at = models.DateTimeField("تاريخ المعالجة", null=True, blank=True)
    admin_note = models.CharField("ملاحظة الإدارة", max_length=240, blank=True)

    class Meta:
        ordering = ("-requested_at",)
        verbose_name = "طلب سحب"
        verbose_name_plural = "طلبات السحب"

    @property
    def display_number(self):
        return self.pk + self.DISPLAY_NUMBER_OFFSET if self.pk else None

    def __str__(self):
        return f"#{self.display_number} — {self.user.phone} — {self.amount} USDT ({self.get_status_display()})"


class ChatGroup(models.Model):
    class MessageMode(models.TextChoices):
        EVERYONE = "everyone", "جميع الأعضاء"
        SELECTED = "selected", "أعضاء محددون"
        MODERATORS = "moderators", "المشرفون فقط"
        LOCKED = "locked", "مقفلة"

    title = models.CharField("اسم المجموعة", max_length=100)
    description = models.TextField("الوصف", max_length=1200, blank=True)
    image = models.ImageField(
        "صورة المجموعة",
        upload_to=chat_group_image_path,
        storage=PrivateApplicationStorage(),
        blank=True,
        validators=[FileExtensionValidator(("jpg", "jpeg", "png", "webp"))],
    )
    is_active = models.BooleanField("مفعّلة", default=True)
    is_public = models.BooleanField("ظاهرة في دليل المجموعات", default=True)
    max_members = models.PositiveSmallIntegerField(
        "الحد الأقصى للأعضاء (0 بلا حد)",
        default=0,
        validators=[MaxValueValidator(10000)],
    )
    demo_member_offset = models.PositiveIntegerField(
        "عدد أعضاء تجريبي إضافي",
        default=0,
        validators=[MaxValueValidator(1000000)],
        help_text="محاكاة للاختبار فقط؛ يضاف إلى العدد الحقيقي ويظهر بوسم تجريبي.",
    )
    demo_member_growth_enabled = models.BooleanField("زيادة عدد الأعضاء التجريبي تلقائياً", default=False)
    demo_member_interval_min_seconds = models.PositiveSmallIntegerField("أقل فاصل لزيادة العدد (ثانية)", default=5, validators=[MinValueValidator(1), MaxValueValidator(15)])
    demo_member_interval_max_seconds = models.PositiveSmallIntegerField("أعلى فاصل لزيادة العدد (ثانية)", default=15, validators=[MinValueValidator(1), MaxValueValidator(15)])
    demo_member_increment_min = models.PositiveSmallIntegerField("أقل زيادة تجريبية للأعضاء", default=1, validators=[MinValueValidator(1), MaxValueValidator(5)])
    demo_member_increment_max = models.PositiveSmallIntegerField("أعلى زيادة تجريبية للأعضاء", default=5, validators=[MinValueValidator(1), MaxValueValidator(5)])
    demo_member_next_growth_at = models.DateTimeField(null=True, blank=True, editable=False)
    message_mode = models.CharField(
        "من يمكنه إرسال الرسائل",
        max_length=12,
        choices=MessageMode.choices,
        default=MessageMode.EVERYONE,
    )
    notifications_muted_by_default = models.BooleanField(
        "كتم إشعارات المجموعة للأعضاء الجدد تلقائياً",
        default=False,
        help_text="يطبق على العضويات الجديدة فقط، ويمكن لكل عضو تغيير الكتم لاحقاً.",
    )
    allow_images = models.BooleanField("السماح بإرسال الصور", default=True)
    allow_files = models.BooleanField("السماح بإرفاق الملفات", default=False)
    allow_voice_messages = models.BooleanField("السماح بالرسائل الصوتية", default=True)
    allow_videos = models.BooleanField("السماح بإرسال الفيديو", default=True)
    allow_links = models.BooleanField("السماح بالروابط", default=True)
    reactions_enabled = models.BooleanField("السماح بالتفاعلات", default=True)
    allowed_reactions = models.JSONField("التفاعلات المتاحة", default=default_chat_reactions)
    slow_mode_seconds = models.PositiveSmallIntegerField(
        "الفاصل بين رسائل العضو بالثواني (0 بلا حد)",
        default=0,
        validators=[MaxValueValidator(300)],
    )
    blocked_terms = models.TextField(
        "كلمات وعبارات محظورة",
        blank=True,
        help_text="اكتب عبارة واحدة في كل سطر. تُرفض الرسالة إذا احتوت إحداها.",
    )
    created_by = models.ForeignKey(
        User,
        verbose_name="أنشأها",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_chat_groups",
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    updated_at = models.DateTimeField("آخر تعديل", auto_now=True)

    class Meta:
        ordering = ("display_order", "title", "pk")
        verbose_name = "مجموعة محادثة"
        verbose_name_plural = "مجموعات المحادثة"

    display_order = models.PositiveSmallIntegerField("ترتيب الظهور", default=0)

    def __str__(self):
        return self.title

    @property
    def member_count(self):
        return self.memberships.filter(user__is_active=True, user__approval_status="approved").count()


class AIChatSettings(models.Model):
    class RunMode(models.TextChoices):
        HUMAN_PRESENCE = "presence", "عند وجود شخص في المجموعة"
        ALWAYS = "always", "تشغيل يدوي مستمر"

    enabled = models.BooleanField("تفعيل نظام البوتات", default=False)
    run_mode = models.CharField("شرط التشغيل", max_length=12, choices=RunMode.choices, default=RunMode.HUMAN_PRESENCE)
    active_time_only = models.BooleanField(
        "احتساب عمر البوت أثناء التشغيل فقط",
        default=True,
        help_text="عند إيقاف النظام أو غياب الأشخاص، يتوقف عدّاد العمر. أزل التحديد ليُحتسب الوقت حتى أثناء التوقف.",
    )
    encrypted_openrouter_api_key = models.TextField("مفتاح OpenRouter المشفر", blank=True)
    selected_model = models.CharField("الموديل الافتراضي", max_length=200, blank=True)
    ai_text_generation_count = models.PositiveBigIntegerField(default=0)
    ai_prompt_token_count = models.PositiveBigIntegerField(default=0)
    ai_completion_token_count = models.PositiveBigIntegerField(default=0)
    ai_total_cost_usd = models.DecimalField(max_digits=24, decimal_places=12, default=0)
    ai_unpriced_generation_count = models.PositiveBigIntegerField(default=0)
    usage_period_started_at = models.DateTimeField("بداية فترة الإحصاء", default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "إعدادات بوتات المحادثة"
        verbose_name_plural = "إعدادات بوتات المحادثة"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @property
    def openrouter_api_key(self):
        if not self.encrypted_openrouter_api_key:
            return ""
        from .ai_security import decrypt_openrouter_api_key

        return decrypt_openrouter_api_key(self.encrypted_openrouter_api_key)

    @openrouter_api_key.setter
    def openrouter_api_key(self, value):
        if not value:
            self.encrypted_openrouter_api_key = ""
            return
        from .ai_security import encrypt_openrouter_api_key

        self.encrypted_openrouter_api_key = encrypt_openrouter_api_key(value)


class AIBotTemplate(models.Model):
    class Role(models.TextChoices):
        ASKER = "asker", "يسأل بوتاً آخر"
        BOT_RESPONDER = "bot_responder", "يرد على بوت محدد"
        HUMAN_RESPONDER = "human_responder", "يرد على الأشخاص"

    name = models.CharField("اسم الشخصية", max_length=80)
    role = models.CharField("وظيفة البوت", max_length=20, choices=Role.choices)
    model_id = models.CharField("موديل OpenRouter", max_length=200, blank=True)
    system_prompt = models.TextField("تعليمات الشخصية", max_length=4000)
    wait_min_seconds = models.PositiveSmallIntegerField("أقل انتظار بين الرسائل (ثانية)", default=1)
    wait_max_seconds = models.PositiveSmallIntegerField("أعلى انتظار بين الرسائل (ثانية)", default=5)
    reading_words_per_second = models.DecimalField("سرعة القراءة (كلمة/ثانية)", max_digits=4, decimal_places=1, default=4.0)
    writing_words_per_second = models.DecimalField("سرعة الكتابة (كلمة/ثانية)", max_digits=4, decimal_places=1, default=1.5)
    lifetime_minutes = models.PositiveSmallIntegerField("عمر البوت (دقيقة)", default=10)
    is_active = models.BooleanField("متاح للاستخدام", default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name", "pk")
        verbose_name = "قالب شخصية بوت"
        verbose_name_plural = "قوالب شخصيات البوتات"

    def __str__(self):
        return self.name


class AIBotPool(models.Model):
    group = models.ForeignKey(ChatGroup, on_delete=models.CASCADE, related_name="ai_bot_pools")
    template = models.ForeignKey(AIBotTemplate, on_delete=models.PROTECT, related_name="pools")
    is_enabled = models.BooleanField("تفعيل التوزيعة", default=True)
    desired_count = models.PositiveSmallIntegerField("عدد البوتات المطلوبة", default=1)
    replacement_min_seconds = models.PositiveSmallIntegerField("أقل انتظار قبل البديل (ثانية)", default=5)
    replacement_max_seconds = models.PositiveSmallIntegerField("أعلى انتظار قبل البديل (ثانية)", default=60)
    text_generation_count = models.PositiveBigIntegerField("عدد توليدات النص", default=0)
    prompt_token_count = models.PositiveBigIntegerField("رموز الإدخال", default=0)
    completion_token_count = models.PositiveBigIntegerField("رموز الإخراج", default=0)
    total_cost_usd = models.DecimalField("التكلفة بالدولار", max_digits=24, decimal_places=12, default=0)
    unpriced_generation_count = models.PositiveBigIntegerField("توليدات بلا تكلفة موثقة", default=0)
    next_replacement_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="created_ai_bot_pools"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("group__title", "template__name", "pk")
        constraints = [models.UniqueConstraint(fields=("group", "template"), name="ai_pool_group_template_uniq")]
        verbose_name = "مجموعة تشغيل بوتات"
        verbose_name_plural = "مجموعات تشغيل البوتات"


class ChatGroupPresence(models.Model):
    group = models.ForeignKey(ChatGroup, on_delete=models.CASCADE, related_name="live_presences")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="chat_live_presences")
    connection_id = models.UUIDField(default=uuid.uuid4)
    last_seen_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("group", "user", "connection_id"), name="chat_presence_conn_uniq")
        ]
        indexes = [models.Index(fields=("group", "last_seen_at"), name="chat_presence_group_seen_idx")]


class ChatMembership(models.Model):
    class Role(models.TextChoices):
        MEMBER = "member", "عضو"
        MODERATOR = "moderator", "مشرف المجموعة"

    group = models.ForeignKey(ChatGroup, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="chat_memberships")
    role = models.CharField("الدور", max_length=12, choices=Role.choices, default=Role.MEMBER)
    can_post = models.BooleanField("مسموح له بالمحادثة عند تحديد أعضاء معينين", default=False)
    notifications_muted = models.BooleanField("كتم إشعارات هذه المجموعة", default=False)
    joined_at = models.DateTimeField("تاريخ الانضمام", auto_now_add=True)
    last_read_message_id = models.PositiveBigIntegerField("آخر رسالة مقروءة", null=True, blank=True, editable=False)
    last_read_at = models.DateTimeField("وقت آخر قراءة", null=True, blank=True, editable=False)
    last_push_message_id = models.PositiveBigIntegerField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ("joined_at", "pk")
        constraints = [models.UniqueConstraint(fields=("group", "user"), name="unique_chat_group_member")]
        verbose_name = "عضوية مجموعة محادثة"
        verbose_name_plural = "أعضاء مجموعات المحادثة"

    def __str__(self):
        return f"{self.group} — {self.user}"


class ChatGroupReadState(models.Model):
    group = models.ForeignKey(ChatGroup, on_delete=models.CASCADE, related_name="read_states")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="chat_group_read_states")
    last_read_message_id = models.PositiveBigIntegerField(null=True, blank=True, editable=False)
    last_read_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("group", "user"), name="unique_chat_group_read_state")]


class ChatGroupBan(models.Model):
    group = models.ForeignKey(ChatGroup, on_delete=models.CASCADE, related_name="bans")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="chat_group_bans")
    banned_by = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="issued_chat_bans",
    )
    reason = models.CharField("سبب الحظر", max_length=500, blank=True)
    created_at = models.DateTimeField("تاريخ الحظر", auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        constraints = [models.UniqueConstraint(fields=("group", "user"), name="unique_chat_group_ban")]
        verbose_name = "حظر من مجموعة"
        verbose_name_plural = "المحظورون من المجموعات"

    def __str__(self):
        return f"{self.user} — {self.group}"


class ChatDemoAccount(models.Model):
    """A persistent chat persona for staff testing; it is not an auth.User."""

    group = models.ForeignKey(ChatGroup, on_delete=models.CASCADE, related_name="demo_accounts")
    display_name = models.CharField("الاسم والكنية", max_length=120)
    is_ai = models.BooleanField("حساب ذكاء اصطناعي", default=False)
    bot_pool = models.ForeignKey(AIBotPool, null=True, blank=True, on_delete=models.SET_NULL, related_name="accounts")
    ai_role = models.CharField(
        "وظيفة البوت", max_length=20, choices=AIBotTemplate.Role.choices, blank=True
    )
    ai_model_id = models.CharField("موديل البوت", max_length=200, blank=True)
    ai_system_prompt = models.TextField("تعليمات البوت", max_length=4000, blank=True)
    ai_wait_min_seconds = models.PositiveSmallIntegerField(default=1)
    ai_wait_max_seconds = models.PositiveSmallIntegerField(default=5)
    ai_reading_words_per_second = models.DecimalField(max_digits=4, decimal_places=1, default=4.0)
    ai_writing_words_per_second = models.DecimalField(max_digits=4, decimal_places=1, default=1.5)
    ai_text_generation_count = models.PositiveBigIntegerField(default=0)
    ai_prompt_token_count = models.PositiveBigIntegerField(default=0)
    ai_completion_token_count = models.PositiveBigIntegerField(default=0)
    ai_total_cost_usd = models.DecimalField(max_digits=24, decimal_places=12, default=0)
    ai_unpriced_generation_count = models.PositiveBigIntegerField(default=0)
    ai_lifetime_seconds = models.PositiveIntegerField(default=600)
    ai_elapsed_active_seconds = models.PositiveIntegerField(default=0)
    ai_state = models.CharField(
        "حالة البوت", max_length=8, choices=(("ACTIVE", "نشط"), ("PAUSED", "متوقف"), ("DEAD", "انتهى عمره")),
        default="ACTIVE",
    )
    ai_partner = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="ai_partnered_accounts"
    )
    ai_last_active_at = models.DateTimeField(null=True, blank=True)
    ai_next_action_at = models.DateTimeField(null=True, blank=True)
    ai_wait_remaining_seconds = models.PositiveSmallIntegerField(null=True, blank=True)
    ai_pending_text = models.TextField(blank=True, default="")
    ai_pending_reply_to = models.ForeignKey(
        "ChatMessage", null=True, blank=True, on_delete=models.SET_NULL, related_name="pending_ai_bot_replies"
    )
    ai_dead_at = models.DateTimeField(null=True, blank=True)
    demo_customer_number = models.CharField(
        "رقم العميل",
        max_length=20,
        unique=True,
        default="",
        blank=True,
        editable=False,
    )
    demo_country_code = models.CharField(
        "الدولة التجريبية",
        max_length=2,
        default=make_demo_country_code,
        editable=False,
    )
    created_at = models.DateTimeField("تاريخ الإنشاء", auto_now_add=True)
    updated_at = models.DateTimeField("آخر تعديل", auto_now=True)

    class Meta:
        ordering = ("display_name", "pk")
        constraints = [
            models.UniqueConstraint(fields=("group", "display_name"), name="unique_chat_demo_account_name_per_group"),
        ]
        verbose_name = "حساب محادثة تجريبي"
        verbose_name_plural = "حسابات المحادثة التجريبية"

    def __str__(self):
        return f"{self.display_name} — {self.group} (تجريبي)"

    def save(self, *args, **kwargs):
        generated_fields = []
        if self.demo_country_code not in DEMO_CHAT_COUNTRY_CODES:
            self.demo_country_code = make_demo_country_code()
            generated_fields.append("demo_country_code")
        if not self.demo_customer_number:
            self.demo_customer_number = make_demo_customer_number(self.demo_country_code)
            while type(self).objects.filter(demo_customer_number=self.demo_customer_number).exclude(pk=self.pk).exists():
                self.demo_customer_number = make_demo_customer_number(self.demo_country_code)
            generated_fields.append("demo_customer_number")
        if generated_fields and kwargs.get("update_fields") is not None:
            kwargs["update_fields"] = tuple(dict.fromkeys((*kwargs["update_fields"], *generated_fields)))
        super().save(*args, **kwargs)

    @property
    def demo_country_name(self):
        return COUNTRY_NAMES.get(self.demo_country_code, "")

    @property
    def demo_country_flag(self):
        return country_flag(self.demo_country_code)

    @property
    def masked_demo_customer_number(self):
        return masked_phone_number(self.demo_customer_number, self.demo_country_code, hidden_digits=5)

    @property
    def masked_phone(self):
        return self.masked_demo_customer_number

    @property
    def country_flag(self):
        return self.demo_country_flag

    @property
    def country_name(self):
        return self.demo_country_name


class DemoWithdrawalReceipt(models.Model):
    """A clearly simulated withdrawal calculation with no real account effects."""

    account = models.ForeignKey(
        ChatDemoAccount,
        on_delete=models.CASCADE,
        related_name="withdrawal_receipts",
        verbose_name="حساب المحادثة التجريبي",
    )
    amount = models.DecimalField(
        "المبلغ قبل الضريبة",
        max_digits=14,
        decimal_places=2,
        validators=[MinValueValidator(0.01)],
    )
    tax_percent = models.DecimalField("نسبة الضريبة وقت الإنشاء (%)", max_digits=5, decimal_places=2, default=0)
    tax_amount = models.DecimalField("قيمة الضريبة", max_digits=14, decimal_places=2, default=0)
    net_amount = models.DecimalField("الصافي المحسوب", max_digits=14, decimal_places=2, default=0)
    created_at = models.DateTimeField("تاريخ إنشاء الإيصال التجريبي", auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        verbose_name = "إيصال سحب تجريبي"
        verbose_name_plural = "إيصالات السحب التجريبية"

    @property
    def display_number(self):
        return f"{(self.pk+34012):08d}" if self.pk else "PENDING"

    @property
    def user(self):
        return self.account

    @property
    def requested_at(self):
        return self.created_at

    @property
    def processed_at(self):
        return None


class ChatMessage(models.Model):
    group = models.ForeignKey(ChatGroup, on_delete=models.CASCADE, related_name="messages")
    sender = models.ForeignKey(User, on_delete=models.CASCADE, related_name="chat_messages")
    demo_account = models.ForeignKey(
        ChatDemoAccount,
        verbose_name="هوية الحساب التجريبي",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="messages",
    )
    demo_sender_name = models.CharField("اسم المرسل التجريبي وقت الإرسال", max_length=120, blank=True)
    demo_sender_is_ai = models.BooleanField("رسالة مرسلة بواسطة بوت ذكاء اصطناعي", default=False)
    reply_to = models.ForeignKey(
        "self",
        verbose_name="رد على رسالة",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="replies",
    )
    reply_to_original_id = models.PositiveBigIntegerField(null=True, blank=True, editable=False)
    reply_to_sender_name = models.CharField(max_length=120, blank=True, editable=False)
    reply_to_preview = models.CharField(max_length=300, blank=True, editable=False)
    text = models.TextField("نص الرسالة", blank=True, max_length=2000)
    image = models.ImageField(
        "الصورة المرفقة",
        upload_to=chat_message_upload_path,
        storage=PrivateApplicationStorage(),
        blank=True,
        validators=[FileExtensionValidator(("jpg", "jpeg", "png", "webp"))],
    )
    attachment = models.FileField(
        "الملف المرفق",
        upload_to=chat_message_upload_path,
        storage=PrivateApplicationStorage(),
        blank=True,
        validators=[FileExtensionValidator(("pdf", "txt", "csv", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "zip"))],
    )
    voice_message = models.FileField(
        "رسالة صوتية",
        upload_to=chat_message_upload_path,
        storage=PrivateApplicationStorage(),
        blank=True,
        validators=[FileExtensionValidator(("webm", "ogg", "m4a", "mp3", "wav", "aac"))],
    )
    video = models.FileField(
        "فيديو المحادثة",
        upload_to=chat_message_upload_path,
        storage=PrivateApplicationStorage(),
        blank=True,
        validators=[FileExtensionValidator(("mp4", "m4v", "mov", "webm", "mkv", "3gp"))],
    )
    video_status = models.CharField(
        "حالة تجهيز الفيديو",
        max_length=12,
        blank=True,
        default="",
        choices=(
            ("queued", "بانتظار التجهيز"),
            ("processing", "جارٍ التجهيز"),
            ("ready", "جاهز"),
            ("failed", "تعذر التجهيز"),
        ),
    )
    video_hls_dir = models.CharField(max_length=255, blank=True, editable=False)
    attachment_name = models.CharField("اسم الملف الأصلي", max_length=255, blank=True)
    created_at = models.DateTimeField("وقت الإرسال", auto_now_add=True)
    edited_at = models.DateTimeField("وقت التعديل", null=True, blank=True)
    demo_growth_enabled = models.BooleanField("زيادة التفاعلات التجريبية تلقائياً", default=False)
    demo_growth_duration_hours = models.PositiveSmallIntegerField("مدة الزيادة التجريبية بالساعات", default=24)
    demo_growth_interval_min_seconds = models.PositiveSmallIntegerField(default=5, validators=[MinValueValidator(1), MaxValueValidator(15)])
    demo_growth_interval_max_seconds = models.PositiveSmallIntegerField(default=15, validators=[MinValueValidator(1), MaxValueValidator(15)])
    demo_growth_step_min = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1), MaxValueValidator(5)])
    demo_growth_step_max = models.PositiveSmallIntegerField(default=5, validators=[MinValueValidator(1), MaxValueValidator(5)])
    demo_like_percent = models.PositiveSmallIntegerField(default=30, validators=[MaxValueValidator(100)])
    demo_heart_percent = models.PositiveSmallIntegerField(default=40, validators=[MaxValueValidator(100)])
    demo_fire_percent = models.PositiveSmallIntegerField(default=15, validators=[MaxValueValidator(100)])
    demo_clap_percent = models.PositiveSmallIntegerField(default=10, validators=[MaxValueValidator(100)])
    demo_dislike_percent = models.PositiveSmallIntegerField(default=5, validators=[MaxValueValidator(100)])
    demo_growth_ends_at = models.DateTimeField(null=True, blank=True, editable=False)
    demo_growth_next_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ("created_at", "pk")
        indexes = [models.Index(fields=("group", "created_at"), name="chat_msg_group_created_idx")]
        verbose_name = "رسالة مجموعة"
        verbose_name_plural = "رسائل المجموعات"

    def __str__(self):
        return f"{self.group} — {self.demo_sender_name or self.sender} — {self.created_at:%Y-%m-%d %H:%M}"


class ChatReaction(models.Model):
    class Kind(models.TextChoices):
        LIKE = "like", "إعجاب"
        HEART = "heart", "قلب"
        FIRE = "fire", "نار"
        CLAP = "clap", "تصفيق"
        DISLIKE = "dislike", "عدم إعجاب"

    message = models.ForeignKey(ChatMessage, on_delete=models.CASCADE, related_name="reactions")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="chat_reactions")
    kind = models.CharField("نوع التفاعل", max_length=8, choices=Kind.choices)
    created_at = models.DateTimeField("وقت التفاعل", auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("message", "user"), name="unique_chat_message_reaction")]
        indexes = [models.Index(fields=("message", "kind"), name="chat_reaction_message_kind_idx")]
        verbose_name = "تفاعل رسالة"
        verbose_name_plural = "تفاعلات الرسائل"


class ChatDemoReaction(models.Model):
    """One persistent reaction per demo chat identity and message."""

    message = models.ForeignKey(ChatMessage, on_delete=models.CASCADE, related_name="demo_account_reactions")
    demo_account = models.ForeignKey(
        ChatDemoAccount,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reactions",
    )
    kind = models.CharField("نوع التفاعل", max_length=8, choices=ChatReaction.Kind.choices)
    created_at = models.DateTimeField("وقت التفاعل", auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("message", "demo_account"), name="unique_chat_demo_reaction")]
        indexes = [models.Index(fields=("message", "kind"), name="chat_demo_rxn_msg_kind_idx")]
        verbose_name = "تفاعل حساب محادثة تجريبي"
        verbose_name_plural = "تفاعلات حسابات المحادثة التجريبية"


class DemoChatReactionCount(models.Model):
    """Clearly marked simulation counters used only for experimental group views."""

    message = models.ForeignKey(ChatMessage, on_delete=models.CASCADE, related_name="demo_reaction_counts")
    kind = models.CharField("نوع التفاعل", max_length=8, choices=ChatReaction.Kind.choices)
    count = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("message", "kind"), name="unique_demo_chat_reaction_count")]
        verbose_name = "عداد تفاعل تجريبي"
        verbose_name_plural = "عدادات التفاعل التجريبية"


class PushDevice(models.Model):
    class Platform(models.TextChoices):
        ANDROID = "android", "Android"
        IOS = "ios", "iOS"

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="push_devices")
    token = models.CharField("رمز الإشعار", max_length=4096, unique=True)
    platform = models.CharField("النظام", max_length=12, choices=Platform.choices, default=Platform.ANDROID)
    created_at = models.DateTimeField("تاريخ التسجيل", auto_now_add=True)
    updated_at = models.DateTimeField("آخر تحديث", auto_now=True)

    class Meta:
        ordering = ("-updated_at", "-pk")
        verbose_name = "جهاز للإشعارات"
        verbose_name_plural = "أجهزة الإشعارات"

    def __str__(self):
        return f"{self.user.phone} — {self.get_platform_display()}"
