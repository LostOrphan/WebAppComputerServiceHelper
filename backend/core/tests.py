from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APIClient, APITestCase

from .auth_views import REFRESH_COOKIE_NAME, REFRESH_COOKIE_PATH

User = get_user_model()


class AuthenticationApiTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            username='login-user',
            email='login@example.com',
            password='Strong-password-123',
            role=User.Role.TECHNICIAN,
        )

    def tearDown(self):
        cache.clear()

    def test_login_returns_access_and_sets_http_only_refresh_cookie(self):
        response = self.client.post(
            '/api/auth/token/',
            {'username': 'login-user', 'password': 'Strong-password-123'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn('access', response.data)
        self.assertNotIn('refresh', response.data)
        cookie = response.cookies[REFRESH_COOKIE_NAME]
        self.assertTrue(cookie['httponly'])
        self.assertEqual(cookie['samesite'], 'Lax')
        self.assertEqual(cookie['path'], REFRESH_COOKIE_PATH)

    def test_invalid_password_and_unknown_user_are_unauthorized(self):
        bad_password = self.client.post(
            '/api/auth/token/',
            {'username': 'login-user', 'password': 'wrong-password'},
            format='json',
        )
        unknown_user = self.client.post(
            '/api/auth/token/',
            {'username': 'missing-user', 'password': 'wrong-password'},
            format='json',
        )

        self.assertEqual(bad_password.status_code, 401)
        self.assertEqual(unknown_user.status_code, 401)

    def test_refresh_rotates_cookie_and_blacklists_previous_token(self):
        login = self.client.post(
            '/api/auth/token/',
            {'username': 'login-user', 'password': 'Strong-password-123'},
            format='json',
        )
        old_refresh = login.cookies[REFRESH_COOKIE_NAME].value

        refreshed = self.client.post(
            '/api/auth/token/refresh/',
            {},
            format='json',
        )

        self.assertEqual(refreshed.status_code, 200)
        self.assertIn('access', refreshed.data)
        self.assertNotIn('refresh', refreshed.data)
        new_refresh = refreshed.cookies[REFRESH_COOKIE_NAME].value
        self.assertNotEqual(old_refresh, new_refresh)

        replay_client = APIClient()
        replay_client.cookies[REFRESH_COOKIE_NAME] = old_refresh
        replay = replay_client.post(
            '/api/auth/token/refresh/',
            {},
            format='json',
        )
        self.assertEqual(replay.status_code, 401)

    def test_refresh_without_cookie_is_unauthorized(self):
        response = self.client.post(
            '/api/auth/token/refresh/',
            {},
            format='json',
        )

        self.assertEqual(response.status_code, 401)

    def test_logout_deletes_refresh_cookie(self):
        self.client.cookies[REFRESH_COOKIE_NAME] = 'refresh-token-value'

        response = self.client.post('/api/auth/logout/')

        self.assertEqual(response.status_code, 204)
        deleted_cookie = response.cookies[REFRESH_COOKIE_NAME]
        self.assertEqual(deleted_cookie['max-age'], 0)
        self.assertEqual(deleted_cookie['path'], REFRESH_COOKIE_PATH)

    @override_settings(REST_FRAMEWORK={
        'DEFAULT_THROTTLE_CLASSES': (
            'rest_framework.throttling.AnonRateThrottle',
            'rest_framework.throttling.UserRateThrottle',
        ),
        'DEFAULT_THROTTLE_RATES': {
            'anon': '30/minute',
            'user': '120/minute',
            'login': '5/minute',
            'token_refresh': '30/minute',
            'public_tracking': '30/minute',
            'email_verify': '10/minute',
            'device_passcode': '10/minute',
            'ready_email': '5/minute',
        },
    })
    def test_login_throttle_returns_429_after_five_attempts(self):
        for _ in range(5):
            response = self.client.post(
                '/api/auth/token/',
                {'username': 'login-user', 'password': 'wrong-password'},
                format='json',
            )
            self.assertEqual(response.status_code, 401)

        throttled = self.client.post(
            '/api/auth/token/',
            {'username': 'login-user', 'password': 'wrong-password'},
            format='json',
        )

        self.assertEqual(throttled.status_code, 429)
