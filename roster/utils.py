from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth.models import User
from fuzzy_match import algorithims
from translitua import translit


def make_username(name, surname, uid):
    """Generate a Moodle-compatible ASCII username from name, surname, and user ID."""
    name_c = translit((name or '').lower().replace(' ', ''))
    surname_c = translit((surname or '').lower().replace(' ', ''))

    prefix = ''.join(c for c in f"{name_c[:1]}{surname_c}" if c.isascii() and c.isalpha())
    if not prefix:
        prefix = 'u'
    return f"{prefix}{uid}"


def build_google_login_url(workplace_id='', wantsurl='', email=''):
    """Build an allauth Google login URL with properly encoded `next` parameters."""
    next_params = {}
    if workplace_id:
        next_params['workplace_id'] = workplace_id
    if wantsurl:
        next_params['wantsurl'] = wantsurl
    if email:
        next_params['email'] = email

    next_url = '/google_login_complete/'
    if next_params:
        next_url = f"{next_url}?{urlencode(next_params)}"

    return f"/accounts/google/login/?{urlencode({'process': 'login', 'next': next_url})}"


def mask_email(email):
    """Mask an email address for display during account linking confirmation."""
    if not email or '@' not in email:
        return ''
    local, domain = email.split('@', 1)
    if len(local) <= 2:
        masked_local = local[0] + '*' * max(1, len(local) - 1)
    else:
        masked_local = local[:2] + '***'
    return f"{masked_local}@{domain}"


def _norm_variants(text):
    """Return lowercase original and transliterated variants for Cyrillic/Latin comparison."""
    cleaned = (text or '').strip().lower()
    if not cleaned:
        return set()
    return {cleaned, translit(cleaned).lower()}


def find_similar_users_for_google(first_name, last_name, email='', limit=5):
    """Find existing users whose name/surname or email local-part closely matches Google profile."""
    first_variants = _norm_variants(first_name)
    last_variants = _norm_variants(last_name)
    google_email = (email or '').strip().lower()
    google_local = google_email.split('@', 1)[0] if '@' in google_email else google_email

    if not first_variants and not last_variants and not google_local:
        return []

    scored = []
    for user in User.objects.exclude(username='admin').only('id', 'first_name', 'last_name', 'email'):
        u_first_variants = _norm_variants(user.first_name)
        u_last_variants = _norm_variants(user.last_name)
        u_email = (user.email or '').strip().lower()
        u_local = u_email.split('@', 1)[0] if '@' in u_email else u_email

        name_score = 0.0
        if (first_variants or last_variants) and (u_first_variants or u_last_variants):
            best_last = 0.0
            for lv in last_variants:
                for ulv in u_last_variants:
                    best_last = max(best_last, algorithims.levenshtein(lv, ulv))

            best_first = 0.0
            for fv in first_variants:
                for ufv in u_first_variants:
                    best_first = max(best_first, algorithims.levenshtein(fv, ufv))

            # Strong surname match + reasonable first name match, or swapped order (e.g. Google First/Last swapped)
            swapped_last = 0.0
            swapped_first = 0.0
            for lv in last_variants:
                for ufv in u_first_variants:
                    swapped_last = max(swapped_last, algorithims.levenshtein(lv, ufv))
            for fv in first_variants:
                for ulv in u_last_variants:
                    swapped_first = max(swapped_first, algorithims.levenshtein(fv, ulv))

            direct_score = (best_last * 0.6 + best_first * 0.4) if (best_last >= 0.65 and best_first >= 0.55) else 0.0
            swapped_score = (swapped_last * 0.6 + swapped_first * 0.4) if (swapped_last >= 0.75 and swapped_first >= 0.75) else 0.0
            name_score = max(direct_score, swapped_score)

        email_score = 0.0
        if google_local and u_local:
            local_sim = algorithims.levenshtein(google_local, u_local)
            full_sim = algorithims.levenshtein(google_email, u_email) if (google_email and u_email) else 0.0
            if local_sim >= 0.72 or full_sim >= 0.80:
                email_score = max(local_sim, full_sim)

        score = max(name_score, email_score)
        if name_score > 0 and email_score > 0:
            score = min(1.0, score + 0.05)

        if score > 0:
            scored.append((user, score))

    scored.sort(key=lambda item: item[1], reverse=True)
    return [user for user, _ in scored[:limit]]


def get_allowed_google_domain():
    return getattr(settings, 'GOOGLE_ALLOWED_DOMAIN', 'ortlyc.kyiv.ua').lower()
