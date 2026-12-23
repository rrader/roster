import datetime
import logging
import os
import re
import uuid
from collections import defaultdict

import requests
from dotenv import load_dotenv

from django.contrib.auth import login as auth_login
from django.contrib.auth.models import User
from django.db import models
from django.http import JsonResponse
from django.shortcuts import render, redirect
from django.utils.translation import activate
from django.conf import settings
from allauth.socialaccount.models import SocialAccount, SocialLogin

from roster.forms import EnterForm, KeyForm

from fuzzy_match import algorithims

from roster.models import WorkplaceUserPlacement, StudentGroup, UserProfile
from roster.group_forms import StudentGroupForm, AddStudentToGroupForm
from roster.utils import (
    build_google_login_url,
    get_allowed_google_domain,
    make_username,
    mask_email,
)

logger = logging.getLogger(__name__)

load_dotenv()


def try_fuzzy_match(form):
    surname = form.cleaned_data['surname'].lower()
    if not surname:
        return []
    
    first_letter = surname[0]
    users = User.objects.all()

    matched = []
    for user in users:
        last_name_lower = (user.last_name or '').lower()
        if last_name_lower.startswith(first_letter):
            d = algorithims.levenshtein(surname, last_name_lower)
            if d >= 0.6:
                matched.append((user, d))

    # sort by distance
    return [k for k, v in sorted(matched, key=lambda item: item[1], reverse=True)]


def try_exact_match(form):
    surname = form.cleaned_data['surname']
    name = form.cleaned_data['name']
    try:
        user = User.objects.get(last_name=surname, first_name=name)
    except User.DoesNotExist:
        return None
    return user


from roster.features import check_group_constraints


def index(request):
    activate('uk')
    wantsurl = request.GET.get('wantsurl', '')
    theme = request.GET.get('theme', '')
    workplace_id = request.COOKIES.get('WorkplaceId', '')
    access_key_cookie = request.COOKIES.get('AccessKey', '')
    access_key = request.GET.get('access_key', access_key_cookie)

    if theme == 'cybermonth':
        template = 'cybermonth/index.html'
    else:
        template = 'index.html'

    if access_key != settings.ACCESS_KEY:
        access_key = ''
    has_access_key = bool(access_key)
    google_login_url = build_google_login_url(workplace_id=workplace_id, wantsurl=wantsurl)

    if request.method == "POST":
        posted_access_key = request.POST.get('access_key', '')
        if not has_access_key and posted_access_key != settings.ACCESS_KEY:
            form = EnterForm(request.POST)
            return render(request, template, {
                'error': True,
                'errortext': "Вхід за прізвищем та ім'ям доступний лише за кодом доступу. Вкажіть правильний код доступу або увійдіть через шкільний Google.",
                'form': form,
                'wantsurl': wantsurl,
                'workplace_id': workplace_id,
                'access_key': '',
                'has_access_key': False,
                'show_code_form': True,
                'google_login_url': google_login_url,
            })

        form = EnterForm(request.POST)
        if form.is_valid():
            if form.cleaned_data['uid'] and form.cleaned_data['uid'] > 0:
                the_user = User.objects.get(id=form.cleaned_data['uid'])

            elif form.cleaned_data['username'] == "__NEW__":

                return render(request, template, {
                    'form': form,
                    'ask_new_account': True,
                    'disable': True,
                    'wantsurl': wantsurl,
                    'workplace_id': workplace_id,
                    'access_key': access_key,
                })

            elif form.cleaned_data['uid'] == 0 and form.cleaned_data['username'] == "__CONFIRM__":
                if not form.cleaned_data['email']:
                    return render(request, template, {
                        'error': True,
                        'errortext': 'Потрібно вказати пошту',
                        'ask_new_account': True,
                        'form': form,
                        'disable': True,
                        'wantsurl': wantsurl,
                        'workplace_id': workplace_id,
                        'access_key': access_key,
                    })

                if User.objects.filter(email=form.cleaned_data['email']).exists():
                    propose = User.objects.filter(email=form.cleaned_data['email'])
                    return render(request, template, {
                        'error': True,
                        'errortext': 'Користувач з такою поштою вже існує',
                        'ask_new_account': True,
                        'form': form,
                        'proposed_users': propose,
                        'disable': True,
                        'wantsurl': wantsurl,
                        'workplace_id': workplace_id,
                        'access_key': access_key,
                    })

                # user should be created
                the_user = User.objects.create_user(
                    first_name=form.cleaned_data['name'],
                    last_name=form.cleaned_data['surname'],
                    username=uuid.uuid4(),
                    email=form.cleaned_data['email']
                )

                uid = the_user.id
                the_user.username = make_username(form.cleaned_data['name'], form.cleaned_data['surname'], uid)
                the_user.save()
            else:
                # try matching
                the_user = try_exact_match(form)
                if not the_user:
                    propose = try_fuzzy_match(form)

                    return render(request, template, {
                        'form': form,
                        'ask_new_account': True,
                        'proposed_users': propose,
                        'disable': True,
                        'wantsurl': wantsurl,
                        'workplace_id': workplace_id,
                        'access_key': access_key,
                        'has_access_key': has_access_key,
                        'google_login_url': google_login_url,
                    })

            if the_user.username == 'admin':
                response = redirect(f'/key_required/{the_user.id}/')
                response['Location'] += f'?wantsurl={wantsurl}'
            else:
                # create WorkplaceUserPlacement record
                if workplace_id:
                    # Check constraints
                    allowed, error_msg = check_group_constraints(the_user, workplace_id)
                    if not allowed:
                        return render(request, template, {
                            'error': True,
                            'errortext': error_msg,
                            'form': form,
                            'wantsurl': wantsurl,
                            'workplace_id': workplace_id,
                            'access_key': access_key,
                            'has_access_key': has_access_key,
                            'google_login_url': google_login_url,
                        })

                    placement = WorkplaceUserPlacement.objects.create(user=the_user, workplace_id=workplace_id)
                    placement.save()

                url = moodle_auth(the_user.first_name, the_user.last_name, the_user.username, the_user.email, wantsurl)
                response = redirect(url)

            response.set_cookie('AccessKey', form.cleaned_data['access_key'], samesite='None', secure=True)
            return response
        else:
            return render(request, template, {
                'error': form.errors.as_data(),
                'form': form,
                'wantsurl': wantsurl,
                'workplace_id': workplace_id,
                'access_key': access_key,
                'has_access_key': has_access_key,
                'google_login_url': google_login_url,
            })

    else:
        form = EnterForm()

    # Get suggested users for fast login if workplace_id is present and access key is valid
    suggested_users = []
    if workplace_id and has_access_key:
        suggested_users = get_suggested_users_for_workplace(workplace_id)
        for u in suggested_users:
            u.google_login_url = build_google_login_url(
                workplace_id=workplace_id,
                wantsurl=wantsurl,
                email=u.email,
            )

    response = render(request, template, {
        "form": form,
        'wantsurl': wantsurl,
        'workplace_id': workplace_id,
        'access_key': access_key,
        'has_access_key': has_access_key,
        'show_code_form': has_access_key,
        'google_login_url': google_login_url,
        'suggested_users': suggested_users,
    })

    # clear the cookie
    response.set_cookie('MoodleSession', '', domain=f'.{settings.BASE_DOMAIN}')
    # set the access key cookie
    response.set_cookie('AccessKey', access_key, samesite='None', secure=True)
    return response


def search_users_ajax(request):
    query = request.GET.get('surname', '').lower()
    data = []

    if query:
        users = User.objects.all()
        matched = []
        for user in users:
            first_name = (user.first_name or '').lower()
            last_name = (user.last_name or '').lower()
            full_name = f"{last_name} {first_name}"
            full_name_rev = f"{first_name} {last_name}"
            
            if (query in first_name or 
                query in last_name or 
                query in full_name or 
                query in full_name_rev):
                matched.append(user)
        
        data = [user_json(user) for user in matched]

    return JsonResponse(data, safe=False)


def user_json(user):
    return {
        'id': user.id,
        'username': user.username,
        'surname': user.last_name, 
        'name': user.first_name,
        'display': f"{user.last_name} {user.first_name}"
    }


def moodle_auth(name, surname, username, email, wantsurl):
    domainname = os.environ['MOODLE_URL']
    functionname = 'auth_userkey_request_login_url'
    # dotenv
    token = os.environ['MOODLE_TOKEN']
    serverurl = f'{domainname}/webservice/rest/server.php?wstoken={token}&wsfunction={functionname}&moodlewsrestformat=json'

    param = {
        "user[username]": username,
        "user[email]": email,
        "user[firstname]": name,
        "user[lastname]": surname,
    }

    try:
        response = requests.post(serverurl, data=param)
        resp_content = response.json()
        if resp_content and 'loginurl' in resp_content:
            logger.info("Login to Moodle was successful.")

            loginurl = resp_content['loginurl']
            if wantsurl:
                loginurl += f'&wantsurl={wantsurl}'
            return loginurl
        else:
            raise ValueError(f"Error during request to Moodle: {resp_content}")
    except Exception as e:
        logger.exception(f"Error during request to Moodle: {e}")
        raise ValueError(e)


def sync_moodle_avatar(user):
    """Sync the user's Google profile picture to Moodle if new or changed."""
    try:
        from allauth.socialaccount.models import SocialAccount

        social = SocialAccount.objects.filter(user=user, provider='google').order_by('-last_login').first()
        picture_url = ((social.extra_data or {}).get('picture') or '').strip() if social else ''
        if not picture_url:
            return False

        profile, _ = UserProfile.objects.get_or_create(user=user)
        if profile.synced_google_avatar_url == picture_url:
            return False

        domainname = os.environ.get('MOODLE_URL', '').rstrip('/')
        token = os.environ.get('MOODLE_TOKEN', '')
        if not domainname or not token:
            return False

        img_resp = requests.get(picture_url, timeout=5)
        img_resp.raise_for_status()
        content_type = img_resp.headers.get('Content-Type', 'image/jpeg')
        ext = 'png' if 'png' in content_type else 'jpg'

        users_resp = requests.post(
            f'{domainname}/webservice/rest/server.php',
            params={
                'wstoken': token,
                'wsfunction': 'core_user_get_users_by_field',
                'moodlewsrestformat': 'json',
            },
            data={'field': 'username', 'values[0]': user.username},
            timeout=5,
        )
        users_data = users_resp.json()
        if not isinstance(users_data, list) or not users_data:
            return False
        moodle_uid = users_data[0]['id']

        upload_resp = requests.post(
            f'{domainname}/webservice/upload.php',
            params={'token': token, 'filearea': 'draft'},
            files={'file_1': (f'avatar.{ext}', img_resp.content, content_type)},
            timeout=10,
        )
        upload_data = upload_resp.json()
        if not isinstance(upload_data, list) or not upload_data or 'itemid' not in upload_data[0]:
            return False
        draft_itemid = upload_data[0]['itemid']

        upd_resp = requests.post(
            f'{domainname}/webservice/rest/server.php',
            params={
                'wstoken': token,
                'wsfunction': 'core_user_update_picture',
                'moodlewsrestformat': 'json',
            },
            data={'draftitemid': draft_itemid, 'userid': moodle_uid},
            timeout=5,
        )
        upd_data = upd_resp.json()
        if isinstance(upd_data, dict) and upd_data.get('success'):
            profile.synced_google_avatar_url = picture_url
            profile.save(update_fields=['synced_google_avatar_url'])
            return True
    except Exception as e:
        logger.warning(f"Could not sync Google avatar to Moodle for {user.username}: {e}")
    return False


def key_required(request, uid):
    activate('uk')
    wantsurl = request.GET.get('wantsurl', '')
    workplace_id = request.COOKIES.get('WorkplaceId', '')
    the_user = User.objects.get(id=uid)

    if request.method == "POST":
        form = KeyForm(request.POST)
        if form.is_valid():
            if the_user.username == 'admin' and form.cleaned_data['key'] == os.environ['MOODLE_ADMIN_PASSWORD']:
                # Create WorkplaceUserPlacement record for admin
                if workplace_id:
                    placement = WorkplaceUserPlacement.objects.create(user=the_user, workplace_id=workplace_id)
                    placement.save()
                
                url = moodle_auth(the_user.first_name, the_user.last_name, the_user.username, the_user.email, wantsurl)
                return redirect(url)
            else:
                return render(request, 'key.html', {
                    'error': True,
                    'errortext': 'Невідомий користувач',
                    'form': form,
                    "the_user": the_user,
                    'wantsurl': wantsurl,
                })
        else:
            return render(request, 'key.html', {
                'wantsurl': wantsurl,
                'error': form.errors.as_data(),
                'form': form,
                "the_user": the_user,
            })

    else:
        form = KeyForm()

    return render(request, 'key.html', {"form": form, "the_user": the_user, 'wantsurl': wantsurl})


def classroom_workplace_login(request, workplace_id):
    activate('uk')
    access_key = request.GET.get('access_key', '')

    response = redirect(settings.CLASSROOM_URL)
    response.set_cookie('WorkplaceId', workplace_id, samesite='None', secure=True)
    response.set_cookie('AccessKey', access_key, samesite='None', secure=True)
    return response


def current_lesson(now):
    last = 0
    for lesson, times in settings.LESSONS_SCHEDULE.items():

        if now.time() >= times['start']:
            last = lesson

    return last


def get_suggested_users_for_workplace(workplace_id, limit=3):
    """
    Get top N users who most frequently use this workplace during the current time slot and day of week.
    Returns a list of User objects ordered by frequency of use.
    """
    if not workplace_id:
        return []
    
    now = datetime.datetime.now()
    lesson = current_lesson(now)
    current_weekday = now.weekday()  # 0 = Monday, 6 = Sunday
    
    if lesson == 0:
        return []
    
    # Get the time range for the current lesson
    lesson_data = settings.LESSONS_SCHEDULE.get(lesson)
    if not lesson_data:
        return []
    
    # Query placements for this workplace during similar time slots across all dates
    # We'll look at a broader time window to get historical data
    start_time = lesson_data['start']
    end_time = lesson_data['end']
    
    # Get users who are already seated in any workplace during this lesson
    # We shouldn't suggest users who are already present
    active_user_ids = set(WorkplaceUserPlacement.objects.filter(
        created_at__gte=datetime.datetime.combine(now.date(), start_time),
        created_at__lte=datetime.datetime.combine(now.date(), end_time)
    ).values_list('user_id', flat=True))

    # Limit to last 3 months for better performance and relevance
    three_months_ago = now - datetime.timedelta(days=90)
    
    # Get all placements for this workplace in the last 3 months
    placements = WorkplaceUserPlacement.objects.filter(
        workplace_id=workplace_id,
        created_at__gte=three_months_ago
    ).select_related('user').prefetch_related('user__profile')
    
    # Filter by time of day AND day of week (same lesson on same weekday)
    # Only count users who have used THIS workplace on the same weekday and time slot
    user_counts = defaultdict(int)
    for placement in placements:
        placement_time = placement.created_at.time()
        placement_weekday = placement.created_at.weekday()
        
        # Only count if it matches both time slot and day of week
        if start_time <= placement_time <= end_time and placement_weekday == current_weekday:
            user_counts[placement.user] += 1
    
    # Sort by frequency and filter out currently active users, then get top N
    # Only include users who have actually used this workplace on the same weekday and timeslot (count > 0)
    sorted_users = sorted(user_counts.items(), key=lambda x: x[1], reverse=True)
    top_users = [user for user, count in sorted_users if user.id not in active_user_ids and count > 0][:limit]
    
    return top_users


def sort_ukrainian(usernames):
    alphabet = "абвгґдеєжзиіїйклмнопрстуфхцчшщьюя "
    return sorted(usernames, key=lambda x: [alphabet.index(c) for c in x.lower()[:2]])


def classroom(request):
    activate('uk')
    # Render the React-based classroom page
    # The React app will fetch data from the API
    return render(request, 'classroom_react.html')



def logged_in(request):
    activate('uk')

    return render(request, 'logged_in.html')


# Student Groups Views

def groups_login(request):
    """Login page for groups management"""
    activate('uk')
    
    if request.session.get('groups_admin_authenticated'):
        return redirect('groups_list')
    
    if request.method == 'POST':
        password = request.POST.get('password', '')
        if password == os.environ.get('MOODLE_ADMIN_PASSWORD', ''):
            request.session['groups_admin_authenticated'] = True
            return redirect('groups_list')
        else:
            return render(request, 'groups_login.html', {
                'error': True,
                'errortext': 'Невірний пароль',
            })
    
    return render(request, 'groups_login.html')


def groups_logout(request):
    """Logout from groups management"""
    if 'groups_admin_authenticated' in request.session:
        del request.session['groups_admin_authenticated']
    return redirect('groups_login')


def groups_list(request):
    """Display list of all student groups"""
    activate('uk')
    
    if not request.session.get('groups_admin_authenticated'):
        return redirect('groups_login')

    groups = StudentGroup.objects.all().prefetch_related('students')
    
    return render(request, 'groups_list.html', {
        'groups': groups,
    })


def group_create(request):
    """Create a new student group"""
    activate('uk')
    
    if not request.session.get('groups_admin_authenticated'):
        return redirect('groups_login')

    if request.method == 'POST':
        form = StudentGroupForm(request.POST)
        if form.is_valid():
            group = form.save()
            return redirect('group_detail', group_id=group.id)
    else:
        form = StudentGroupForm()

    return render(request, 'group_form.html', {
        'form': form,
        'title': 'Створити нову групу',
    })


def group_detail(request, group_id):
    """Display group details and list of students"""
    activate('uk')
    
    if not request.session.get('groups_admin_authenticated'):
        return redirect('groups_login')

    try:
        group = StudentGroup.objects.prefetch_related('students').get(id=group_id)
    except StudentGroup.DoesNotExist:
        return redirect('groups_list')

    students = group.students.all().order_by('last_name', 'first_name')
    
    # Handle adding student
    add_form = AddStudentToGroupForm()
    proposed_users = []
    
    if request.method == 'POST':
        add_form = AddStudentToGroupForm(request.POST)
        if add_form.is_valid():
            if add_form.cleaned_data.get('user_id'):
                user = User.objects.get(id=add_form.cleaned_data['user_id'])
                if user not in group.students.all():
                    group.students.add(user)
                return redirect('group_detail', group_id=group.id)
            else:
                # Search for users
                surname = add_form.cleaned_data['surname'].lower()
                name = add_form.cleaned_data.get('name', '').lower()
                
                users = User.objects.all()
                proposed_users = []
                for user in users:
                    u_last = (user.last_name or '').lower()
                    u_first = (user.first_name or '').lower()
                    
                    if name:
                        if surname in u_last and name in u_first:
                            proposed_users.append(user)
                    else:
                        if surname in u_last:
                            proposed_users.append(user)
                
                # Sort and limit
                proposed_users.sort(key=lambda u: (u.last_name, u.first_name))
                proposed_users = proposed_users[:10]

    return render(request, 'group_detail.html', {
        'group': group,
        'students': students,
        'add_form': add_form,
        'proposed_users': proposed_users,
    })


def group_edit(request, group_id):
    """Edit an existing student group"""
    activate('uk')
    
    if not request.session.get('groups_admin_authenticated'):
        return redirect('groups_login')

    try:
        group = StudentGroup.objects.get(id=group_id)
    except StudentGroup.DoesNotExist:
        return redirect('groups_list')

    from roster.group_forms import StudentGroupFeatureForm
    from roster.models import StudentGroupFeature

    if request.method == 'POST':
        form = StudentGroupForm(request.POST, instance=group)
        feature_form = StudentGroupFeatureForm(request.POST)
        
        if form.is_valid() and feature_form.is_valid():
            form.save()
            
            # Save features
            # Non-sequential
            ns_enabled = feature_form.cleaned_data.get('non_sequential', False)
            min_dist = feature_form.cleaned_data.get('min_distance', 1)
            
            feature, created = StudentGroupFeature.objects.get_or_create(
                group=group,
                feature_key='non_sequential',
                defaults={'enabled': ns_enabled}
            )
            feature.enabled = ns_enabled
            feature.parameters = {'min_distance': min_dist}
            feature.save()
            
            return redirect('group_detail', group_id=group.id)
    else:
        form = StudentGroupForm(instance=group)
        # Load initial feature state
        ns_feature = group.features.filter(feature_key='non_sequential').first()
        initial_features = {
            'non_sequential': ns_feature.enabled if ns_feature else False,
            'min_distance': ns_feature.parameters.get('min_distance', 1) if ns_feature else 1
        }
        feature_form = StudentGroupFeatureForm(initial=initial_features)

    return render(request, 'group_form.html', {
        'form': form,
        'feature_form': feature_form,
        'title': f'Редагувати групу: {group.name}',
        'group': group,
    })


def group_delete(request, group_id):
    """Delete a student group"""
    activate('uk')
    
    if not request.session.get('groups_admin_authenticated'):
        return redirect('groups_login')

    try:
        group = StudentGroup.objects.get(id=group_id)
        if request.method == 'POST':
            group.delete()
            return redirect('groups_list')
    except StudentGroup.DoesNotExist:
        pass

    return redirect('groups_list')


def group_remove_student(request, group_id, user_id):
    """Remove a student from a group"""
    activate('uk')
    
    if not request.session.get('groups_admin_authenticated'):
        return redirect('groups_login')

    try:
        group = StudentGroup.objects.get(id=group_id)
        user = User.objects.get(id=user_id)
        group.students.remove(user)
    except (StudentGroup.DoesNotExist, User.DoesNotExist):
        pass

    return redirect('group_detail', group_id=group_id)


def google_login_complete(request):
    """Handle completion of Google OAuth login and redirect to Moodle."""
    activate('uk')

    workplace_id = request.GET.get('workplace_id') or request.COOKIES.get('WorkplaceId', '')
    wantsurl = request.GET.get('wantsurl', '')
    expected_email = request.GET.get('email', '')
    google_login_url = build_google_login_url(workplace_id=workplace_id, wantsurl=wantsurl)

    # Check if user is authenticated via Google
    if not request.user.is_authenticated:
        return render(request, 'index.html', {
            'error': True,
            'errortext': 'Помилка автентифікації через Google',
            'has_access_key': False,
            'workplace_id': workplace_id,
            'wantsurl': wantsurl,
            'google_login_url': google_login_url,
        })

    the_user = request.user
    allowed_domain = get_allowed_google_domain()

    # Verify this is the expected user when a specific email was requested
    if expected_email and the_user.email.lower() != expected_email.lower():
        return render(request, 'index.html', {
            'error': True,
            'errortext': f'Ви увійшли як {the_user.email}, але очікувався {expected_email}',
            'has_access_key': False,
            'workplace_id': workplace_id,
            'wantsurl': wantsurl,
            'google_login_url': google_login_url,
        })

    # Verify Google account email matches Django user email and school domain (or whitelisted external email)
    try:
        social_account = the_user.socialaccount_set.filter(provider='google').first()
        google_email = (social_account.extra_data.get('email') if social_account else '') or the_user.email
        is_whitelisted_external = bool(
            getattr(getattr(the_user, 'profile', None), 'allow_external_google_email', False)
        )
        if not google_email.lower().endswith(f'@{allowed_domain}') and not is_whitelisted_external:
            return render(request, 'index.html', {
                'error': True,
                'errortext': f'Дозволено вхід лише через шкільний Google-акаунт (@{allowed_domain}).',
                'has_access_key': False,
                'workplace_id': workplace_id,
                'wantsurl': wantsurl,
                'google_login_url': google_login_url,
            })
        if social_account and google_email and google_email.lower() != the_user.email.lower():
            return render(request, 'index.html', {
                'error': True,
                'errortext': f'Email Google акаунту ({google_email}) не співпадає з вашим email ({the_user.email})',
                'has_access_key': False,
                'workplace_id': workplace_id,
                'wantsurl': wantsurl,
                'google_login_url': google_login_url,
            })
    except Exception as e:
        logger.error(f"Error checking Google email: {e}")

    UserProfile.objects.update_or_create(user=the_user, defaults={'use_google_login': True})

    if workplace_id:
        allowed, error_msg = check_group_constraints(the_user, workplace_id)
        if not allowed:
            return render(request, 'index.html', {
                'error': True,
                'errortext': error_msg,
                'has_access_key': False,
                'workplace_id': workplace_id,
                'wantsurl': wantsurl,
                'google_login_url': google_login_url,
            })
        WorkplaceUserPlacement.objects.create(user=the_user, workplace_id=workplace_id)

    url = moodle_auth(the_user.first_name, the_user.last_name, the_user.username, the_user.email, wantsurl)
    sync_moodle_avatar(the_user)
    return redirect(url)


def google_link_account(request):
    """Prompt student to link Google login with an existing similar account or confirm new account."""
    activate('uk')
    pending = request.session.get('pending_google_login')
    if not pending:
        return redirect('index')

    candidate_ids = pending.get('candidate_ids', [])
    candidates = list(User.objects.filter(id__in=candidate_ids))
    candidates_by_id = {u.id: u for u in candidates}
    ordered_candidates = [candidates_by_id[uid] for uid in candidate_ids if uid in candidates_by_id]
    for u in ordered_candidates:
        u.masked_email = mask_email(u.email)

    error_msg = ''
    if request.method == 'POST':
        selected_raw = request.POST.get('uid', '').strip()
        try:
            selected_uid = int(selected_raw)
        except (TypeError, ValueError):
            selected_uid = -1

        if selected_uid > 0 and selected_uid in candidates_by_id:
            target_user = candidates_by_id[selected_uid]
            target_user.email = pending['email']
            target_user.save(update_fields=['email'])
            UserProfile.objects.update_or_create(user=target_user, defaults={'use_google_login': True})
        elif selected_uid == 0:
            first_name = (request.POST.get('first_name') or pending.get('first_name') or '').strip()
            last_name = (request.POST.get('last_name') or pending.get('last_name') or '').strip()
            if not first_name or not last_name:
                error_msg = "Будь ласка, вкажіть прізвище та ім'я для нового акаунта."
                return render(request, 'google_link_account.html', {
                    'pending': pending,
                    'candidates': ordered_candidates,
                    'error': True,
                    'errortext': error_msg,
                })

            target_user = User.objects.create_user(
                first_name=first_name,
                last_name=last_name,
                username=str(uuid.uuid4()),
                email=pending['email'],
            )
            target_user.username = make_username(first_name, last_name, target_user.id)
            target_user.save(update_fields=['username'])
            UserProfile.objects.update_or_create(user=target_user, defaults={'use_google_login': True})
        else:
            error_msg = 'Будь ласка, оберіть один із варіантів.'
            return render(request, 'google_link_account.html', {
                'pending': pending,
                'candidates': ordered_candidates,
                'error': True,
                'errortext': error_msg,
            })

        # Connect SocialAccount and log user in
        try:
            sociallogin = SocialLogin.deserialize(pending['sociallogin'])
            if not SocialAccount.objects.filter(
                provider=sociallogin.account.provider,
                uid=sociallogin.account.uid,
            ).exists():
                sociallogin.connect(request, target_user)
        except Exception as e:
            logger.warning(f"Failed to deserialize/connect SocialLogin, falling back to direct SocialAccount link: {e}")
            extra = (pending.get('sociallogin') or {}).get('account', {}).get('extra_data', {})
            uid_val = (pending.get('sociallogin') or {}).get('account', {}).get('uid')
            if uid_val:
                SocialAccount.objects.get_or_create(
                    provider='google',
                    uid=uid_val,
                    defaults={'user': target_user, 'extra_data': extra},
                )

        auth_login(request, target_user, backend='django.contrib.auth.backends.ModelBackend')
        next_url = pending.get('next') or '/google_login_complete/'
        request.session.pop('pending_google_login', None)
        return redirect(next_url)

    return render(request, 'google_link_account.html', {
        'pending': pending,
        'candidates': ordered_candidates,
        'error': bool(error_msg),
        'errortext': error_msg,
    })
