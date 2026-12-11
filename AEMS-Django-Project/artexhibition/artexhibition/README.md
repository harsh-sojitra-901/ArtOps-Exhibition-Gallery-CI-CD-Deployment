# AEMS - Art Exhibition Management System

## Run it (quick demo, no MySQL needed)
    pip install -r requirements.txt
    copy .env.example .env        (Linux/Mac: cp .env.example .env)
    # in .env set DB_ENGINE=sqlite   (or fill the MySQL values)
    python manage.py migrate
    python manage.py createsuperuser
    python manage.py seed_slot_plans     # 4 placeholder slot plans (edit prices in the panel)
    python manage.py seed_masters        # Masters collection records (no images)
    python manage.py runserver

Tests (77): `python manage.py test`

## New in this version
- Artist onboarding: /apply/ -> team review (checklist) -> approve -> slot plan -> payment (manual) -> live -> auto-expire.
- Management commands: `expire_slots` (run daily, cron/Task Scheduler), `seed_masters`, `seed_slot_plans`, `normalize_media`.
- Masters Collection (/masters/): public-domain reference works, shown as NOT FOR SALE with credit.
  Upload the images yourself from the panel and check each image's license page first.
- All the bug fixes (login protection, 404 handling, POST deletes, validation, .env settings, error pages).

## Before going live
- Set DJANGO_DEBUG=0, a real DJANGO_SECRET_KEY, DJANGO_ALLOWED_HOSTS.
- Slot plan prices are placeholders.
- Demo
