import re
from decimal import Decimal, InvalidOperation

from django import forms
from django.conf import settings
from django.utils import timezone

from .models import (Artist, ArtistApplication, ApplicationSample, Artmedium, Artproducts, Arttype,
                     MasterArtist, MasterArtwork, Page, Payment, SlotPlan)

ALLOWED_IMAGE_FORMATS = {'JPEG', 'PNG', 'WEBP', 'GIF'}
phone_re = re.compile(r'^\+?\d{10,15}$')


def check_image(upload):
    """Size + real-format check for an uploaded image (Pillow already proved it opens as an image)."""
    if not upload or not hasattr(upload, 'size'):
        return upload
    if upload.size > settings.MAX_IMAGE_UPLOAD_BYTES:
        raise forms.ValidationError('Image is too large (max %d MB).' % (settings.MAX_IMAGE_UPLOAD_BYTES // 1048576))
    fmt = getattr(getattr(upload, 'image', None), 'format', None)
    if fmt and fmt not in ALLOWED_IMAGE_FORMATS:
        raise forms.ValidationError('Please upload a JPG, PNG, WEBP or GIF image.')
    return upload


class BootstrapMixin:
    """Adds Bootstrap classes to every widget so the generic admin form looks right."""
    def _style(self):
        for field in self.fields.values():
            w = field.widget
            if isinstance(w, forms.CheckboxInput):
                w.attrs.setdefault('class', 'form-check-input')
            elif isinstance(w, (forms.FileInput,)):
                w.attrs.setdefault('class', 'form-control-file')
            else:
                w.attrs.setdefault('class', 'form-control')


class StyledModelForm(BootstrapMixin, forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._style()


class ImageCheckMixin:
    def _clean_image(self, name):
        return check_image(self.cleaned_data.get(name))


# --------------------------------------------------------------------------
# catalogue
# --------------------------------------------------------------------------
class ArtistForm(ImageCheckMixin, StyledModelForm):
    class Meta:
        model = Artist
        fields = ['name', 'mobnum', 'email', 'edudetails', 'awarddetails', 'images', 'city', 'portfolio_url']

    def clean_email(self):
        return self.cleaned_data['email'].strip().lower()

    def clean_images(self):
        return self._clean_image('images')


class _UniqueNameForm(StyledModelForm):
    name_field = ''
    label = ''

    def clean(self):
        data = super().clean()
        value = (data.get(self.name_field) or '').strip()
        if value:
            data[self.name_field] = value
            qs = self._meta.model.objects.filter(**{f'{self.name_field}__iexact': value})
            if self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                self.add_error(self.name_field, f'This {self.label} already exists.')
        return data


class ArttypeForm(_UniqueNameForm):
    name_field = 'arttype'
    label = 'art type'

    class Meta:
        model = Arttype
        fields = ['arttype']


class ArtmediumForm(_UniqueNameForm):
    name_field = 'artmedium'
    label = 'art medium'

    class Meta:
        model = Artmedium
        fields = ['artmedium']


class ArtproductForm(ImageCheckMixin, StyledModelForm):
    class Meta:
        model = Artproducts
        fields = ['title', 'images', 'image1', 'image2', 'image3', 'image4', 'dimension', 'orientation',
                  'size', 'artist', 'arttype', 'artmedium', 'sellingprice', 'description', 'source']
        labels = {'images': 'Main image', 'image1': 'Image 2', 'image2': 'Image 3', 'image3': 'Image 4',
                  'image4': 'Image 5', 'sellingprice': 'Selling price', 'source': 'Listing type'}
        help_texts = {'source': 'House = always visible. Artist slot = visible only while the artist has an active, paid slot.'}

    def clean_images(self):
        return self._clean_image('images')

    def clean_image1(self):
        return self._clean_image('image1')

    def clean_image2(self):
        return self._clean_image('image2')

    def clean_image3(self):
        return self._clean_image('image3')

    def clean_image4(self):
        return self._clean_image('image4')

    def clean(self):
        data = super().clean()
        if data.get('source') == Artproducts.SOURCE_ARTIST and not data.get('artist'):
            self.add_error('artist', 'Choose the artist for a slot listing.')
        return data


class PageForm(StyledModelForm):
    class Meta:
        model = Page
        fields = ['pagetitle', 'address', 'aboutus', 'mobilenumber', 'email']


class ProfileForm(ImageCheckMixin, StyledModelForm):
    class Meta:
        from .models import CustomUser
        model = CustomUser
        fields = ['first_name', 'last_name', 'email', 'profile_pic']

    def clean_profile_pic(self):
        return self._clean_image('profile_pic')


# --------------------------------------------------------------------------
# public enquiry
# --------------------------------------------------------------------------
class EnquiryForm(forms.Form):
    fullname = forms.CharField(min_length=2, max_length=250)
    email = forms.EmailField(max_length=200)
    mobnum = forms.CharField(max_length=15)
    message = forms.CharField(min_length=5, max_length=2000)
    website = forms.CharField(required=False)  # honeypot - real people leave it empty

    def clean_fullname(self):
        return self.cleaned_data['fullname'].strip()

    def clean_mobnum(self):
        value = re.sub(r'[\s-]', '', self.cleaned_data['mobnum'])
        if not phone_re.match(value):
            raise forms.ValidationError('Enter a valid mobile number (10-15 digits).')
        return value

    def clean_website(self):
        if self.cleaned_data.get('website'):
            raise forms.ValidationError('Spam detected.')
        return ''


# --------------------------------------------------------------------------
# artist application (public)
# --------------------------------------------------------------------------
SAMPLE_SLOTS = 3


class ArtistApplicationForm(forms.ModelForm):
    website = forms.CharField(required=False)  # honeypot

    class Meta:
        model = ArtistApplication
        fields = ['full_name', 'email', 'mobnum', 'city', 'bio', 'portfolio_url', 'instagram', 'photo', 'agreed_terms']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['agreed_terms'].required = True
        self.fields['agreed_terms'].error_messages['required'] = 'Please accept the terms to continue.'
        for i in range(1, SAMPLE_SLOTS + 1):
            self.fields[f'sample_title_{i}'] = forms.CharField(max_length=250, required=False)
            self.fields[f'sample_image_{i}'] = forms.ImageField(required=False)
            self.fields[f'sample_dimension_{i}'] = forms.CharField(max_length=120, required=False)
            self.fields[f'sample_price_{i}'] = forms.DecimalField(max_digits=10, decimal_places=2, min_value=0, required=False)
            self.fields[f'sample_description_{i}'] = forms.CharField(required=False, max_length=1500)

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if ArtistApplication.objects.filter(
            email__iexact=email,
            status__in=[ArtistApplication.PENDING, ArtistApplication.INFO_NEEDED],
        ).exists():
            raise forms.ValidationError('You already have an application under review. Use "Check status" to follow it.')
        return email

    def clean_photo(self):
        return check_image(self.cleaned_data.get('photo'))

    def clean_website(self):
        if self.cleaned_data.get('website'):
            raise forms.ValidationError('Spam detected.')
        return ''

    def clean(self):
        data = super().clean()
        filled = 0
        for i in range(1, SAMPLE_SLOTS + 1):
            title = (data.get(f'sample_title_{i}') or '').strip()
            image = data.get(f'sample_image_{i}')
            others = any(data.get(f'sample_{k}_{i}') for k in ('dimension', 'price', 'description'))
            if title or image or others:
                if not title:
                    self.add_error(f'sample_title_{i}', f'Sample {i}: add a title.')
                if not image:
                    self.add_error(f'sample_image_{i}', f'Sample {i}: add the image.')
                else:
                    try:
                        check_image(image)
                    except forms.ValidationError as e:
                        self.add_error(f'sample_image_{i}', f'Sample {i}: {e.messages[0]}')
                filled += 1
        if filled == 0:
            raise forms.ValidationError('Please add at least one sample artwork (title + image).')
        return data

    def save(self, commit=True):
        application = super().save(commit=commit)
        if commit:
            for i in range(1, SAMPLE_SLOTS + 1):
                title = (self.cleaned_data.get(f'sample_title_{i}') or '').strip()
                image = self.cleaned_data.get(f'sample_image_{i}')
                if title and image:
                    ApplicationSample.objects.create(
                        application=application, title=title, image=image,
                        dimension=self.cleaned_data.get(f'sample_dimension_{i}') or '',
                        expected_price=self.cleaned_data.get(f'sample_price_{i}'),
                        description=self.cleaned_data.get(f'sample_description_{i}') or '',
                    )
        return application


class ApplicationStatusForm(forms.Form):
    reference = forms.CharField(max_length=20)
    email = forms.EmailField()


# --------------------------------------------------------------------------
# panel: review, slots, payments, masters
# --------------------------------------------------------------------------
class ApplicationReviewForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = ArtistApplication
        fields = list(ArtistApplication.CHECKLIST_FIELDS) + ['internal_notes', 'public_note']
        widgets = {'internal_notes': forms.Textarea(attrs={'rows': 3}), 'public_note': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._style()


class OfferSlotForm(BootstrapMixin, forms.Form):
    plan = forms.ModelChoiceField(queryset=SlotPlan.objects.none(), empty_label='Choose a plan')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['plan'].queryset = SlotPlan.objects.filter(is_active=True)
        self._style()


class SlotPlanForm(StyledModelForm):
    class Meta:
        model = SlotPlan
        fields = ['name', 'days', 'price', 'max_artworks', 'description', 'is_active']


class PaymentForm(StyledModelForm):
    """The admin's manual "Record payment" form - cash, UPI, bank transfer, card swipe, etc.

    'online' is deliberately left out of the method choices here: that status is only ever set by
    payments.verify_order()/handle_webhook_event() once Razorpay has actually verified a payment.
    Letting an admin pick "Online (Razorpay)" by hand from this form would activate a slot with no
    real payment behind it at all, which is exactly the bug this form previously allowed.
    """
    MANUAL_METHODS = [(value, label) for value, label in Payment.METHODS if value != 'online']

    method = forms.ChoiceField(choices=MANUAL_METHODS, label='Method')

    class Meta:
        model = Payment
        fields = ['amount', 'method', 'reference', 'note']

    def __init__(self, *args, slot=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.slot = slot
        if slot is not None and not self.is_bound:
            self.fields['amount'].initial = slot.balance

    def clean_amount(self):
        amount = self.cleaned_data['amount']
        if self.slot is not None and amount > self.slot.balance:
            raise forms.ValidationError(f'More than the balance due (Rs. {self.slot.balance}).')
        return amount


class MasterArtistForm(StyledModelForm):
    class Meta:
        model = MasterArtist
        fields = ['name', 'born_year', 'died_year', 'nationality', 'bio', 'is_published']

    def clean(self):
        data = super().clean()
        b, d = data.get('born_year'), data.get('died_year')
        if b and d and d < b:
            self.add_error('died_year', 'Year of death cannot be before year of birth.')
        return data


class MasterArtworkForm(ImageCheckMixin, StyledModelForm):
    class Meta:
        model = MasterArtwork
        fields = ['master', 'title', 'year_text', 'medium', 'museum', 'description', 'image',
                  'source_name', 'source_url', 'license_note', 'is_published']

    def clean_image(self):
        return self._clean_image('image')