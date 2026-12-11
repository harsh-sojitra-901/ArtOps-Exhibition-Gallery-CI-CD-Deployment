from datetime import timedelta

from django.utils import timezone

from .models import ArtistApplication, ArtistSlot, Arttype, Enquiry


def arttypes_processor(request):
    """Art types for the public menu / footer (lazy queryset - only hits the DB if used)."""
    return {'arttypes': Arttype.objects.all()}


def enquiry_processor(request):
    """
    Admin-panel notification badges. Only runs for logged-in staff, so public
    visitors no longer cost extra database queries on every page.
    """
    user = getattr(request, 'user', None)
    if not (user and user.is_authenticated):
        return {}
    new_enquiries = Enquiry.objects.filter(status=Enquiry.STATUS_NEW)
    return {
        'enq_status': new_enquiries.count(),
        'enq_details': new_enquiries[:5],
        'pending_applications': ArtistApplication.objects.filter(
            status__in=[ArtistApplication.PENDING, ArtistApplication.INFO_NEEDED]
        ).count(),
        'expiring_slots_count': ArtistSlot.objects.filter(
            status=ArtistSlot.ACTIVE,
            end_date__lte=timezone.now() + timedelta(days=7),
        ).count(),
    }
