import datetime
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.models import SocialAccount, SocialLogin
from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, RequestFactory, TestCase

from roster.adapters import SchoolGoogleAccountAdapter
from roster.models import UserProfile
from roster.utils import build_google_login_url, find_similar_users_for_google
from roster.views import current_lesson


def make_datetime(h, m):
    return datetime.datetime(2021, 1, 1, h, m, 0)


class AnimalTestCase(TestCase):
    def test_cur_lesson(self):
        self.assertEqual(
            current_lesson(make_datetime(8, 50)),
            0
        )

        self.assertEqual(
            current_lesson(make_datetime(9, 0)),
            1
        )

        self.assertEqual(
            current_lesson(make_datetime(9, 45)),
            1
        )

        self.assertEqual(
            current_lesson(make_datetime(9, 50)),
            1
        )

        self.assertEqual(
            current_lesson(make_datetime(9, 55)),
            2
        )

        self.assertEqual(
            current_lesson(make_datetime(12, 55)),
            4
        )

        self.assertEqual(
            current_lesson(make_datetime(20, 0)),
            8
        )


class GoogleAuthAndAccessKeyTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.factory = RequestFactory()

    def test_index_without_access_key_shows_google_and_code_button(self):
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('/accounts/google/login/', html)
        self.assertIn('show-code-login-btn', html)
        self.assertIn('id="code-login-wrapper" style="display: none;"', html)
        self.assertIn('name="access_key"', html)

    def test_index_with_valid_access_key_shows_form(self):
        resp = self.client.get(f'/?access_key={settings.ACCESS_KEY}')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('name="surname"', html)
        self.assertIn('/accounts/google/login/', html)

    def test_post_without_access_key_is_rejected(self):
        User.objects.create_user(
            username='tshevchenko1',
            first_name='Тарас',
            last_name='Шевченко',
            email='taras@ortlyc.kyiv.ua',
        )
        with patch('roster.views.moodle_auth') as mock_moodle:
            resp = self.client.post('/', {'surname': 'Шевченко', 'name': 'Тарас', 'access_key': 'WRONG'})
        self.assertEqual(resp.status_code, 200)
        mock_moodle.assert_not_called()
        self.assertIn('лише за кодом доступу', resp.content.decode('utf-8'))

    def test_build_google_login_url_encodes_next(self):
        url = build_google_login_url(
            workplace_id='12',
            wantsurl='https://moodle.rmn.pp.ua/mod/quiz/view.php?id=5',
            email='test@ortlyc.kyiv.ua',
        )
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        self.assertEqual(qs['process'], ['login'])
        next_parsed = urlparse(qs['next'][0])
        next_qs = parse_qs(next_parsed.query)
        self.assertEqual(next_qs['workplace_id'], ['12'])
        self.assertEqual(next_qs['wantsurl'], ['https://moodle.rmn.pp.ua/mod/quiz/view.php?id=5'])
        self.assertEqual(next_qs['email'], ['test@ortlyc.kyiv.ua'])

    def test_find_similar_users_cyrillic_and_latin(self):
        u = User.objects.create_user(
            username='tshevchenko1',
            first_name='Тарас',
            last_name='Шевченко',
            email='old@gmail.com',
        )
        self.assertEqual(find_similar_users_for_google('Тарас', 'Шевченко'), [u])
        self.assertEqual(find_similar_users_for_google('Taras', 'Shevchenko'), [u])

    def test_find_similar_users_by_fuzzy_email(self):
        u = User.objects.create_user(
            username='ipetrenko2',
            first_name='Іван',
            last_name='Петренко',
            email='i.petrenko@gmail.com',
        )
        # Even if Google display name is unrelated/missing, fuzzy email match finds the user
        self.assertEqual(find_similar_users_for_google('User', 'Unknown', email='i.petrenko@ortlyc.kyiv.ua'), [u])
        self.assertEqual(find_similar_users_for_google('User', 'Unknown', email='i.petrnko@ortlyc.kyiv.ua'), [u])

    def test_find_similar_users_swapped_name_and_different_email(self):
        u = User.objects.create_user(
            username='ikonovalov374',
            first_name='Іван',
            last_name='Коновалов',
            email='i.konovalov@ortlyc.kiev.ua',
        )
        self.assertEqual(
            find_similar_users_for_google('Коновалов', 'Іван', email='i.konovalov@ortlyc.kyiv.ua'),
            [u],
        )
        self.assertEqual(
            find_similar_users_for_google('Коновалов', 'Іван', email='other.student@ortlyc.kyiv.ua'),
            [u],
        )

    def test_adapter_prompts_link_when_exact_email_user_has_swapped_duplicate(self):
        old_user = User.objects.create_user(
            username='ikonovalov374',
            first_name='Іван',
            last_name='Коновалов',
            email='i.konovalov@ortlyc.kiev.ua',
        )
        dup_user = User.objects.create_user(
            username='kivan379',
            first_name='Коновалов',
            last_name='Іван',
            email='i.konovalov@ortlyc.kyiv.ua',
        )
        adapter = SchoolGoogleAccountAdapter()
        req = self.factory.get('/accounts/google/login/callback/')
        req.session = self.client.session
        sl = self._make_sociallogin('i.konovalov@ortlyc.kyiv.ua', 'Коновалов', 'Іван')
        with self.assertRaises(ImmediateHttpResponse) as ctx:
            adapter.pre_social_login(req, sl)
        self.assertEqual(ctx.exception.response.status_code, 302)
        self.assertEqual(req.session['pending_google_login']['candidate_ids'], [dup_user.id, old_user.id])

    def test_sync_moodle_avatar_uploads_once_per_picture_url(self):
        from unittest.mock import MagicMock, patch
        from roster.views import sync_moodle_avatar

        u = User.objects.create_user(
            username='kivan379',
            first_name='Іван',
            last_name='Коновалов',
            email='i.konovalov@ortlyc.kyiv.ua',
        )
        pic_url = 'https://lh3.googleusercontent.com/a/test-avatar=s96-c'
        SocialAccount.objects.create(
            user=u,
            provider='google',
            uid='g-uid-379',
            extra_data={'email': u.email, 'picture': pic_url},
        )

        img_resp = MagicMock(content=b'jpegbytes', headers={'Content-Type': 'image/jpeg'})
        users_resp = MagicMock()
        users_resp.json.return_value = [{'id': 387}]
        upload_resp = MagicMock()
        upload_resp.json.return_value = [{'itemid': 999111}]
        upd_resp = MagicMock()
        upd_resp.json.return_value = {'success': True}

        with patch.dict('os.environ', {'MOODLE_URL': 'https://moodle.rmn.pp.ua', 'MOODLE_TOKEN': 'tok'}), \
             patch('roster.views.requests.get', return_value=img_resp) as m_get, \
             patch('roster.views.requests.post', side_effect=[users_resp, upload_resp, upd_resp]) as m_post:
            self.assertTrue(sync_moodle_avatar(u))
            self.assertEqual(m_get.call_count, 1)
            self.assertEqual(m_post.call_count, 3)

            # Second call with same picture URL skips without network calls
            self.assertFalse(sync_moodle_avatar(u))
            self.assertEqual(m_get.call_count, 1)
            self.assertEqual(m_post.call_count, 3)

    def _make_sociallogin(self, email, first_name, last_name, uid='google-uid-1'):
        user = User(email=email, first_name=first_name, last_name=last_name)
        account = SocialAccount(
            provider='google',
            uid=uid,
            extra_data={
                'email': email,
                'given_name': first_name,
                'family_name': last_name,
            },
        )
        sl = SocialLogin(user=user, account=account)
        sl.provider = SimpleNamespace(serialize=lambda: 'google', id='google')
        sl.state = {'next': '/google_login_complete/'}
        return sl

    def test_adapter_rejects_non_school_domain(self):
        adapter = SchoolGoogleAccountAdapter()
        req = self.factory.get('/accounts/google/login/callback/')
        sl = self._make_sociallogin('student@gmail.com', 'Тарас', 'Шевченко')
        with self.assertRaises(ImmediateHttpResponse) as ctx:
            adapter.pre_social_login(req, sl)
        self.assertIn('ortlyc.kyiv.ua', ctx.exception.response.content.decode('utf-8'))

    def test_adapter_allows_whitelisted_external_google_email(self):
        existing = User.objects.create_user(
            username='tshevchenko19',
            first_name='Тарас',
            last_name='Шевченко',
            email='antigluk@gmail.com',
        )
        UserProfile.objects.create(
            user=existing,
            use_google_login=True,
            allow_external_google_email=True,
        )
        adapter = SchoolGoogleAccountAdapter()
        req = self.factory.get('/accounts/google/login/callback/')
        sl = self._make_sociallogin('antigluk@gmail.com', 'Тарас', 'Шевченко')
        adapter.pre_social_login(req, sl)  # Should not raise ImmediateHttpResponse

    def test_adapter_prompts_link_when_similar_user_exists(self):
        existing = User.objects.create_user(
            username='tshevchenko1',
            first_name='Тарас',
            last_name='Шевченко',
            email='taras.old@gmail.com',
        )
        adapter = SchoolGoogleAccountAdapter()
        req = self.factory.get('/accounts/google/login/callback/')
        req.session = self.client.session
        sl = self._make_sociallogin('t.shevchenko@ortlyc.kyiv.ua', 'Taras', 'Shevchenko')
        with patch.object(sl, 'serialize', return_value={'account': {'provider': 'google', 'uid': 'google-uid-1', 'extra_data': sl.account.extra_data}}):
            with self.assertRaises(ImmediateHttpResponse) as ctx:
                adapter.pre_social_login(req, sl)
        self.assertEqual(ctx.exception.response.status_code, 302)
        self.assertEqual(ctx.exception.response['Location'], '/google_link_account/')
        self.assertEqual(req.session['pending_google_login']['candidate_ids'], [existing.id])

    def test_google_link_account_links_existing_user(self):
        existing = User.objects.create_user(
            username='tshevchenko1',
            first_name='Тарас',
            last_name='Шевченко',
            email='taras.old@gmail.com',
        )
        session = self.client.session
        session['pending_google_login'] = {
            'email': 't.shevchenko@ortlyc.kyiv.ua',
            'first_name': 'Тарас',
            'last_name': 'Шевченко',
            'candidate_ids': [existing.id],
            'next': '/google_login_complete/',
            'sociallogin': {
                'account': {
                    'provider': 'google',
                    'uid': 'google-uid-1',
                    'extra_data': {'email': 't.shevchenko@ortlyc.kyiv.ua'},
                }
            },
        }
        session.save()

        resp = self.client.post('/google_link_account/', {'uid': str(existing.id)})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], '/google_login_complete/')
        existing.refresh_from_db()
        self.assertEqual(existing.email, 't.shevchenko@ortlyc.kyiv.ua')
        self.assertTrue(UserProfile.objects.get(user=existing).use_google_login)
        self.assertTrue(SocialAccount.objects.filter(user=existing, provider='google', uid='google-uid-1').exists())

    def test_google_link_account_creates_new_user_on_explicit_confirm(self):
        existing = User.objects.create_user(
            username='tshevchenko1',
            first_name='Тарас',
            last_name='Шевченко',
            email='taras.old@gmail.com',
        )
        session = self.client.session
        session['pending_google_login'] = {
            'email': 't.shevchenko2@ortlyc.kyiv.ua',
            'first_name': 'Тарас',
            'last_name': 'Шевченко',
            'candidate_ids': [existing.id],
            'next': '/google_login_complete/',
            'sociallogin': {
                'account': {
                    'provider': 'google',
                    'uid': 'google-uid-2',
                    'extra_data': {'email': 't.shevchenko2@ortlyc.kyiv.ua'},
                }
            },
        }
        session.save()

        resp = self.client.post('/google_link_account/', {
            'uid': '0',
            'first_name': 'Тарас',
            'last_name': 'Шевченко',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(User.objects.count(), 2)
        new_user = User.objects.get(email='t.shevchenko2@ortlyc.kyiv.ua')
        self.assertTrue(new_user.username.startswith('tshevchenko'))
        self.assertTrue(UserProfile.objects.get(user=new_user).use_google_login)

