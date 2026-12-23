from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from django.contrib.auth.models import User
from django.shortcuts import redirect, render
from django.utils.translation import activate

from roster.models import UserProfile
from roster.utils import (
    build_google_login_url,
    find_similar_users_for_google,
    get_allowed_google_domain,
    make_username,
)


class SchoolGoogleAccountAdapter(DefaultSocialAccountAdapter):
    """Restrict Google OAuth to the school domain and prompt before creating duplicate users."""

    def pre_social_login(self, request, sociallogin):
        activate('uk')
        email = (sociallogin.account.extra_data.get('email') or sociallogin.user.email or '').strip().lower()
        allowed_domain = get_allowed_google_domain()

        if not email or not email.endswith(f'@{allowed_domain}'):
            is_whitelisted_external = bool(
                email
                and User.objects.filter(
                    email__iexact=email,
                    profile__allow_external_google_email=True,
                ).exists()
            )
            if not is_whitelisted_external:
                workplace_id = request.COOKIES.get('WorkplaceId', '')
                raise ImmediateHttpResponse(
                    render(
                        request,
                        'index.html',
                        {
                            'error': True,
                            'errortext': (
                                f'Дозволено вхід лише через шкільний Google-акаунт (@{allowed_domain}). '
                                f'Ви обрали: {email or "невідомий акаунт"}'
                            ),
                            'has_access_key': False,
                            'workplace_id': workplace_id,
                            'google_login_url': build_google_login_url(workplace_id=workplace_id),
                        },
                    )
                )

        if sociallogin.is_existing:
            return

        first_name = (sociallogin.account.extra_data.get('given_name') or sociallogin.user.first_name or '').strip()
        last_name = (sociallogin.account.extra_data.get('family_name') or sociallogin.user.last_name or '').strip()
        exact_user = User.objects.filter(email__iexact=email).first()
        candidates = find_similar_users_for_google(first_name, last_name, email=email)

        if exact_user is not None:
            other_candidates = [u for u in candidates if u.id != exact_user.id]
            if not other_candidates:
                return
            candidates = [exact_user] + other_candidates

        if candidates:
            request.session['pending_google_login'] = {
                'email': email,
                'first_name': first_name,
                'last_name': last_name,
                'candidate_ids': [u.id for u in candidates],
                'next': sociallogin.state.get('next') or '/google_login_complete/',
                'sociallogin': sociallogin.serialize(),
            }
            raise ImmediateHttpResponse(redirect('google_link_account'))

    def save_user(self, request, sociallogin, form=None):
        user = super().save_user(request, sociallogin, form=form)
        if not user.first_name:
            user.first_name = (sociallogin.account.extra_data.get('given_name') or '').strip()
        if not user.last_name:
            user.last_name = (sociallogin.account.extra_data.get('family_name') or '').strip()
        user.username = make_username(user.first_name, user.last_name, user.id)
        user.save()
        UserProfile.objects.update_or_create(user=user, defaults={'use_google_login': True})
        return user
