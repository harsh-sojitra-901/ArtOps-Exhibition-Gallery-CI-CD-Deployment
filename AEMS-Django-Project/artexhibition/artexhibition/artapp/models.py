import random
import secrets
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q
from django.templatetags.static import static
from django.utils import timezone

phone_validator = RegexValidator(
    regex=r'^\d{10,11}$',
    message="Phone number must be 10 or 11 digits, e.g. '9999999999'.",
)


def generate_unique_number(model, field, low=100000000, high=999999999):
    """Random 9-digit number that is guaranteed not to exist yet (retries on collision)."""
    for _ in range(50):
        number = random.randint(low, high)
        if not model.objects.filter(**{field: number}).exists():
            return number
    raise RuntimeError('Could not generate a unique number')


# ==========================================================================
# Users
# ==========================================================================
class CustomUser(AbstractUser):
    ROLE_ADMIN = '1'
    ROLE_TEAM = '2'
    USER_TYPES = [
        (ROLE_ADMIN, 'Admin'),
        (ROLE_TEAM, 'Verification team'),
    ]
    user_type = models.CharField(choices=USER_TYPES, max_length=50, default=ROLE_ADMIN)
    profile_pic = models.ImageField(upload_to='profile_pic', blank=True)

    @property
    def avatar_url(self):
        if self.profile_pic:
            return self.profile_pic.url
        return static('img/avatar.svg')


# ==========================================================================
# Core catalogue
# ==========================================================================
class Artist(models.Model):
    name = models.CharField(max_length=250)
    mobnum = models.CharField(
        validators=[phone_validator], max_length=11, verbose_name='Mobile Number',
        help_text='Enter a valid mobile number', unique=True,
    )
    email = models.EmailField(unique=True)
    edudetails = models.TextField(blank=True)
    awarddetails = models.TextField(blank=True)
    images = models.ImageField(upload_to='artistprofile_pic', blank=True)
    city = models.CharField(max_length=120, blank=True)
    portfolio_url = models.URLField(blank=True)
    is_verified = models.BooleanField(default=False)
    verified_at = models.DateTimeField(null=True, blank=True)
    creationdate = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-creationdate']

    def __str__(self):
        return self.name

    @property
    def photo_url(self):
        return self.images.url if self.images else static('img/avatar.svg')


class Arttype(models.Model):
    arttype = models.CharField(max_length=250)
    creationdate = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['arttype']

    def __str__(self):
        return self.arttype


class Artmedium(models.Model):
    artmedium = models.CharField(max_length=250)
    creationdate = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['artmedium']

    def __str__(self):
        return self.artmedium


class ArtproductQuerySet(models.QuerySet):
    def public(self):
        """
        Artworks that visitors may see:
          * approved, AND
          * either added by the house (always visible) or attached to a slot
            that is active and currently inside its start/end dates.
        Expiry is evaluated at query time, so an expired slot hides its art
        immediately - no cron job needed for correctness.
        """
        now = timezone.now()
        return self.filter(status=Artproducts.STATUS_APPROVED).filter(
            Q(source=Artproducts.SOURCE_HOUSE)
            | Q(sale_status=Artproducts.SALE_SOLD)   # sold art stays viewable after its slot ends
            | Q(
                slot__status=ArtistSlot.ACTIVE,
                slot__start_date__lte=now,
                slot__end_date__gte=now,
            )
        )

    def available(self):
        """Public art that is not sold - for the catalogue, home page and search."""
        return self.public().exclude(sale_status=Artproducts.SALE_SOLD)

    def sold(self):
        """Confirmed sales - for the public Sold section (shown even after the slot ended)."""
        return self.filter(status=Artproducts.STATUS_APPROVED, sale_status=Artproducts.SALE_SOLD)

    def enquirable(self):
        """Art a visitor can still send an enquiry for (an expired hold counts as free)."""
        now = timezone.now()
        return self.available().filter(
            Q(sale_status=Artproducts.SALE_AVAILABLE)
            | Q(sale_status=Artproducts.SALE_RESERVED, reserved_until__lt=now)
        )


class Artproducts(models.Model):
    SOURCE_HOUSE = 'house'
    SOURCE_ARTIST = 'artist'
    SOURCE_CHOICES = [
        (SOURCE_HOUSE, 'House listing (always visible)'),
        (SOURCE_ARTIST, 'Artist slot listing (visible only while a slot is active)'),
    ]
    STATUS_SAMPLE = 'sample'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'
    STATUS_CHOICES = [
        (STATUS_SAMPLE, 'Sample (under review)'),
        (STATUS_APPROVED, 'Approved'),
        (STATUS_REJECTED, 'Rejected'),
    ]
    SALE_AVAILABLE = 'available'
    SALE_RESERVED = 'reserved'   # an artist accepted an enquiry; held for a few days
    SALE_PENDING = 'pending'     # artist reported a sale, waiting for the buyer to confirm
    SALE_SOLD = 'sold'           # sale confirmed
    SALE_CHOICES = [
        (SALE_AVAILABLE, 'Available'),
        (SALE_RESERVED, 'Reserved'),
        (SALE_PENDING, 'Sale pending confirmation'),
        (SALE_SOLD, 'Sold'),
    ]
    ORIENTATIONS = [('Portrait', 'Portrait'), ('Landscape', 'Landscape'), ('Square', 'Square')]
    SIZES = [('Small', 'Small'), ('Medium', 'Medium'), ('Large', 'Large')]

    referencenumber = models.IntegerField(unique=True, editable=False)
    title = models.CharField(max_length=250)
    images = models.ImageField(upload_to='artpics/images')
    image1 = models.ImageField(upload_to='artpics/images', blank=True)
    image2 = models.ImageField(upload_to='artpics/images', blank=True)
    image3 = models.ImageField(upload_to='artpics/images', blank=True)
    image4 = models.ImageField(upload_to='artpics/images', blank=True)
    dimension = models.CharField(max_length=250)
    orientation = models.CharField(max_length=250, choices=ORIENTATIONS)
    size = models.CharField(max_length=250, choices=SIZES)
    artist = models.ForeignKey(Artist, on_delete=models.PROTECT, null=True, blank=True, related_name='artproducts')
    arttype = models.ForeignKey(Arttype, on_delete=models.SET_NULL, null=True, blank=True, related_name='artproducts')
    artmedium = models.ForeignKey(Artmedium, on_delete=models.SET_NULL, null=True, blank=True, related_name='artproducts')
    sellingprice = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0'))])
    description = models.TextField()
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default=SOURCE_HOUSE)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_APPROVED)
    slot = models.ForeignKey('ArtistSlot', on_delete=models.SET_NULL, null=True, blank=True, related_name='artworks')
    sale_status = models.CharField(max_length=10, choices=SALE_CHOICES, default=SALE_AVAILABLE, db_index=True)
    reserved_until = models.DateTimeField(null=True, blank=True)
    sold_at = models.DateTimeField(null=True, blank=True)
    creationdate = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = ArtproductQuerySet.as_manager()

    class Meta:
        ordering = ['-creationdate', '-id']

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self.referencenumber:
            self.referencenumber = generate_unique_number(Artproducts, 'referencenumber')
        super().save(*args, **kwargs)

    @property
    def gallery_images(self):
        return [f for f in (self.images, self.image1, self.image2, self.image3, self.image4) if f]

    @property
    def is_public(self):
        return Artproducts.objects.public().filter(pk=self.pk).exists()

    @property
    def display_sale_status(self):
        """'available', 'reserved' or 'sold'. A hold whose time ran out counts as available."""
        if self.sale_status == self.SALE_SOLD:
            return 'sold'
        if self.sale_status == self.SALE_PENDING:
            return 'reserved'
        if self.sale_status == self.SALE_RESERVED and self.reserved_until and self.reserved_until >= timezone.now():
            return 'reserved'
        return 'available'

    @property
    def is_sold(self):
        return self.sale_status == self.SALE_SOLD

    @property
    def can_enquire(self):
        return self.display_sale_status == 'available'


class Page(models.Model):
    pagetitle = models.CharField(max_length=250)
    address = models.CharField(max_length=250)
    aboutus = models.TextField()
    email = models.EmailField(max_length=200)
    mobilenumber = models.CharField(max_length=20, default='', blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class Enquiry(models.Model):
    STATUS_NEW = ''
    STATUS_ANSWERED = 'Answered'
    STATUS_CHOICES = [(STATUS_NEW, 'Not answered yet'), (STATUS_ANSWERED, 'Answered')]

    enquirynumber = models.IntegerField(unique=True)
    prod_id = models.ForeignKey(Artproducts, on_delete=models.SET_NULL, null=True, blank=True, related_name='enquiries')
    fullname = models.CharField(max_length=250, blank=True)
    email = models.EmailField(max_length=200, blank=True)
    mobnum = models.CharField(max_length=15, blank=True)
    message = models.TextField(blank=True)
    enquiry_date = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=250, blank=True, choices=STATUS_CHOICES, default=STATUS_NEW)
    remark = models.TextField(blank=True)
    remark_date = models.DateTimeField(null=True, blank=True)

    # --- artist routing (artist-listed art only; house art stays with the admin) ---
    ARTIST_NONE = ''           # handled by the admin, as before
    ARTIST_NEW = 'new'         # sent to the artist, no decision yet
    ARTIST_ACCEPTED = 'accepted'
    ARTIST_DECLINED = 'declined'
    ARTIST_CLOSED = 'closed'   # art was reserved/sold to someone else, or the hold ran out
    ARTIST_STATUS_CHOICES = [
        (ARTIST_NONE, 'Handled by admin'),
        (ARTIST_NEW, 'Waiting for artist'),
        (ARTIST_ACCEPTED, 'Accepted by artist'),
        (ARTIST_DECLINED, 'Declined by artist'),
        (ARTIST_CLOSED, 'Closed'),
    ]
    artist_status = models.CharField(max_length=10, blank=True, choices=ARTIST_STATUS_CHOICES,
                                     default=ARTIST_NONE, db_index=True)
    access_token = models.CharField(max_length=64, blank=True, db_index=True)   # secret link for the artist
    buyer_token = models.CharField(max_length=64, blank=True, db_index=True)    # secret link for the visitor
    accepted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-enquiry_date', '-id']

    def save(self, *args, **kwargs):
        if not self.enquirynumber:
            self.enquirynumber = generate_unique_number(Enquiry, 'enquirynumber')
        super().save(*args, **kwargs)

    @property
    def is_routed(self):
        return self.artist_status != self.ARTIST_NONE

    @property
    def thread_open(self):
        return self.artist_status in (self.ARTIST_NEW, self.ARTIST_ACCEPTED)


class EnquiryMessage(models.Model):
    """One message in the visitor <-> artist conversation (kept on the site, visible to the admin)."""
    BUYER = 'buyer'
    ARTIST = 'artist'
    SENDER_CHOICES = [(BUYER, 'Visitor'), (ARTIST, 'Artist')]

    enquiry = models.ForeignKey(Enquiry, on_delete=models.CASCADE, related_name='messages')
    sender = models.CharField(max_length=10, choices=SENDER_CHOICES)
    body = models.TextField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'{self.get_sender_display()}: {self.body[:40]}'


# ==========================================================================
# Artist onboarding -> verification -> paid slot
# ==========================================================================
class ArtistApplication(models.Model):
    PENDING = 'pending'
    INFO_NEEDED = 'info_needed'
    APPROVED = 'approved'
    REJECTED = 'rejected'
    STATUS_CHOICES = [
        (PENDING, 'Pending review'),
        (INFO_NEEDED, 'More information needed'),
        (APPROVED, 'Approved'),
        (REJECTED, 'Rejected'),
    ]

    reference = models.CharField(max_length=20, unique=True, editable=False)
    full_name = models.CharField(max_length=250)
    email = models.EmailField()
    mobnum = models.CharField(max_length=11, validators=[phone_validator], verbose_name='Mobile Number')
    city = models.CharField(max_length=120, blank=True)
    bio = models.TextField(help_text='Tell us about yourself and your art (education, awards, style).')
    portfolio_url = models.URLField(blank=True)
    instagram = models.CharField(max_length=120, blank=True)
    photo = models.ImageField(upload_to='applications/profile', blank=True)
    agreed_terms = models.BooleanField(default=False)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=PENDING)
    submitted_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # verification checklist (all four must be ticked before approval)
    chk_identity = models.BooleanField('Identity verified', default=False)
    chk_originality = models.BooleanField('Artworks are original (checked)', default=False)
    chk_portfolio = models.BooleanField('Portfolio / past work checked', default=False)
    chk_video_call = models.BooleanField('Video call / live proof done', default=False)
    internal_notes = models.TextField(blank=True, help_text='Only the team can see this.')
    public_note = models.TextField(blank=True, help_text='Shown to the applicant on the status page.')
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    artist = models.OneToOneField(Artist, on_delete=models.SET_NULL, null=True, blank=True, related_name='application')

    class Meta:
        ordering = ['-submitted_at']

    def __str__(self):
        return f'{self.reference} - {self.full_name}'

    def save(self, *args, **kwargs):
        if not self.reference:
            while True:
                ref = 'AP-%06d' % random.randint(0, 999999)
                if not ArtistApplication.objects.filter(reference=ref).exists():
                    self.reference = ref
                    break
        super().save(*args, **kwargs)

    CHECKLIST_FIELDS = ('chk_identity', 'chk_originality', 'chk_portfolio', 'chk_video_call')

    @property
    def checklist_complete(self):
        return all(getattr(self, f) for f in self.CHECKLIST_FIELDS)

    @property
    def checklist_progress(self):
        return sum(1 for f in self.CHECKLIST_FIELDS if getattr(self, f))

    @property
    def is_open(self):
        return self.status in (self.PENDING, self.INFO_NEEDED)


class ApplicationSample(models.Model):
    application = models.ForeignKey(ArtistApplication, on_delete=models.CASCADE, related_name='samples')
    title = models.CharField(max_length=250)
    image = models.ImageField(upload_to='applications/samples')
    dimension = models.CharField(max_length=120, blank=True)
    expected_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal('0'))])
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return self.title


class SlotPlan(models.Model):
    name = models.CharField(max_length=120)
    days = models.PositiveIntegerField(validators=[MinValueValidator(1)], help_text='How many days the art stays online')
    price = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0'))])
    max_artworks = models.PositiveIntegerField(default=10, validators=[MinValueValidator(1)])
    commission_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('15.00'),
        validators=[MinValueValidator(Decimal('0')), MaxValueValidator(Decimal('100'))],
        help_text='Commission (%) the site keeps from every sale made while a slot of this plan is running.',
    )
    description = models.CharField(max_length=250, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['days']

    def __str__(self):
        return f'{self.name} ({self.days} days)'


class ArtistSlot(models.Model):
    OFFERED = 'offered'
    ACTIVE = 'active'
    EXPIRED = 'expired'
    CANCELLED = 'cancelled'
    STATUS_CHOICES = [
        (OFFERED, 'Offered - awaiting payment'),
        (ACTIVE, 'Active'),
        (EXPIRED, 'Expired'),
        (CANCELLED, 'Cancelled'),
    ]

    artist = models.ForeignKey(Artist, on_delete=models.PROTECT, related_name='slots')
    plan = models.ForeignKey(SlotPlan, on_delete=models.PROTECT, related_name='slots')
    # snapshot of the plan at offer time, so editing a plan later never changes old slots
    days = models.PositiveIntegerField()
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    max_artworks = models.PositiveIntegerField()
    commission_percent = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('15.00'))
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=OFFERED)
    payment_token = models.CharField(max_length=64, unique=True, editable=False, null=True, blank=True) 
    offered_at = models.DateTimeField(auto_now_add=True)
    start_date = models.DateTimeField(null=True, blank=True)
    end_date = models.DateTimeField(null=True, blank=True)
    reminder_sent = models.BooleanField(default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    class Meta:
        ordering = ['-offered_at']

    def save(self, *args, **kwargs):
        if not self.payment_token:
            self.payment_token = secrets.token_urlsafe(32)
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.artist.name} - {self.plan.name} [{self.status}]'

    @property
    def amount_paid(self):
        total = self.payments.aggregate(t=models.Sum('amount'))['t']
        return total or Decimal('0')

    @property
    def balance(self):
        return max(self.amount - self.amount_paid, Decimal('0'))

    @property
    def is_running(self):
        now = timezone.now()
        return bool(
            self.status == self.ACTIVE and self.start_date and self.end_date
            and self.start_date <= now <= self.end_date
        )

    @property
    def days_left(self):
        if not self.end_date:
            return None
        return max((self.end_date - timezone.now()).days, 0)

    @property
    def expiring_soon(self):
        return self.status == self.ACTIVE and self.days_left is not None and self.days_left <= 7


class SlotPaymentOrder(models.Model):
    """One Razorpay order for a slot fee. A slot can have several (retries, or more than one instalment)."""
    CREATED = 'created'
    PAID = 'paid'
    FAILED = 'failed'
    STATUS_CHOICES = [(CREATED, 'Created'), (PAID, 'Paid'), (FAILED, 'Failed / abandoned')]

    slot = models.ForeignKey('ArtistSlot', on_delete=models.CASCADE, related_name='payment_orders')
    amount = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    provider = models.CharField(max_length=20, default='razorpay')
    order_id = models.CharField(max_length=80, unique=True)       # Razorpay order id (order_...)
    payment_id = models.CharField(max_length=80, blank=True)      # Razorpay payment id, filled on success
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=CREATED, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'{self.order_id} ({self.get_status_display()})'


class Payment(models.Model):
    METHODS = [('upi', 'UPI'), ('bank', 'Bank transfer'), ('cash', 'Cash'), ('card', 'Card / gateway'),
               ('online', 'Online (Razorpay)'), ('other', 'Other')]
    slot = models.ForeignKey(ArtistSlot, on_delete=models.PROTECT, related_name='payments')
    amount = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    method = models.CharField(max_length=10, choices=METHODS, default='upi')
    reference = models.CharField('Transaction / reference no.', max_length=120, blank=True)
    paid_on = models.DateTimeField(default=timezone.now)
    received_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    note = models.CharField(max_length=250, blank=True)

    class Meta:
        ordering = ['-paid_on', '-id']

    def __str__(self):
        return f'{self.slot_id}: {self.amount}'


# ==========================================================================
# Sales made through the site -> commission
# ==========================================================================
class Sale(models.Model):
    REPORTED = 'reported'            # artist says it is sold, waiting for the buyer
    CONFIRMED = 'confirmed'          # buyer (or admin) confirmed - commission is due
    DISPUTED = 'disputed'            # buyer says something is wrong - admin decides
    COMMISSION_PAID = 'commission_paid'
    CANCELLED = 'cancelled'
    STATUS_CHOICES = [
        (REPORTED, 'Waiting for buyer'),
        (CONFIRMED, 'Confirmed - commission due'),
        (DISPUTED, 'Disputed'),
        (COMMISSION_PAID, 'Commission received'),
        (CANCELLED, 'Cancelled'),
    ]

    art = models.ForeignKey(Artproducts, on_delete=models.PROTECT, related_name='sales')
    enquiry = models.ForeignKey(Enquiry, on_delete=models.SET_NULL, null=True, blank=True, related_name='sales')
    artist = models.ForeignKey(Artist, on_delete=models.PROTECT, related_name='sales')
    buyer_name = models.CharField(max_length=250, blank=True)
    buyer_email = models.EmailField(blank=True)
    buyer_mobnum = models.CharField(max_length=15, blank=True)

    agreed_price = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    # the rate is copied here at report time, so changing a plan later never changes old sales
    commission_percent = models.DecimalField(max_digits=5, decimal_places=2)
    commission_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0'))

    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=REPORTED, db_index=True)
    buyer_token = models.CharField(max_length=64, unique=True, editable=False)
    buyer_note = models.TextField(blank=True)
    reported_at = models.DateTimeField(default=timezone.now)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    confirmed_by = models.CharField(max_length=10, blank=True)   # 'buyer' or 'admin'
    commission_due_on = models.DateField(null=True, blank=True)
    commission_paid_at = models.DateTimeField(null=True, blank=True)
    commission_reference = models.CharField(max_length=120, blank=True)
    commission_note = models.CharField(max_length=250, blank=True)
    buyer_reminded = models.BooleanField(default=False)
    overdue_notified = models.BooleanField(default=False)

    class Meta:
        ordering = ['-reported_at', '-id']

    def __str__(self):
        return f'{self.reference} - {self.art.title}'

    def save(self, *args, **kwargs):
        if not self.buyer_token:
            self.buyer_token = secrets.token_urlsafe(32)
        super().save(*args, **kwargs)

    def recalculate(self):
        """commission = price x rate, rounded to paise."""
        self.commission_amount = (
            Decimal(self.agreed_price) * Decimal(self.commission_percent) / Decimal('100')
        ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    @property
    def reference(self):
        return f'SL-{self.pk:06d}' if self.pk else 'SL-new'

    @property
    def artist_amount(self):
        return Decimal(self.agreed_price) - Decimal(self.commission_amount)

    @property
    def is_overdue(self):
        return bool(self.status == self.CONFIRMED and self.commission_due_on
                    and self.commission_due_on < timezone.localdate())


class SaleLog(models.Model):
    """Who did what and when - the evidence if a sale is ever disputed."""
    sale = models.ForeignKey(Sale, on_delete=models.CASCADE, related_name='logs')
    text = models.CharField(max_length=250)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'{self.sale_id}: {self.text}'


# ==========================================================================
# Masters collection (public-domain / open-access classics, NOT for sale)
# ==========================================================================
class MasterArtist(models.Model):
    name = models.CharField(max_length=200)
    born_year = models.SmallIntegerField(null=True, blank=True)
    died_year = models.SmallIntegerField(null=True, blank=True)
    nationality = models.CharField(max_length=100, blank=True)
    bio = models.TextField(blank=True)
    is_published = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name

    @property
    def lifespan(self):
        if self.born_year and self.died_year:
            return f'{self.born_year} - {self.died_year}'
        return str(self.born_year or '')


class MasterArtwork(models.Model):
    master = models.ForeignKey(MasterArtist, on_delete=models.CASCADE, related_name='works')
    title = models.CharField(max_length=250)
    year_text = models.CharField('Year', max_length=40, blank=True, help_text='e.g. 1889 or c. 1665')
    medium = models.CharField(max_length=200, blank=True)
    museum = models.CharField('Collection / museum', max_length=200, blank=True)
    description = models.TextField(blank=True)
    image = models.ImageField(upload_to='masters', blank=True)
    source_name = models.CharField(max_length=120, blank=True, help_text='e.g. Wikimedia Commons, The Met Open Access')
    source_url = models.URLField(blank=True)
    license_note = models.CharField(max_length=200, default='Public domain - check the licence on the source page')
    is_published = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['master__name', 'year_text', 'title']

    def __str__(self):
        return f'{self.title} - {self.master.name}'
