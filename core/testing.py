"""The test runner (settings.TEST_RUNNER): tests run on a PostgreSQL on this machine only, never on the shared one.

`manage.py test` creates a database next to the one DATABASE_URL names (test_<name>), migrates it and drops it at the
end. Pointed at the Supabase database that would happen on the live server, so this runner stops before anything else
unless every database in the settings is local: localhost, 127.0.0.1, ::1 or a socket. GitHub Actions runs the tests
against its own PostgreSQL service on localhost (.github/workflows/ci.yml). On a computer whose .env points at
Supabase, give a local database for the run; the environment wins over .env:

    DATABASE_URL=postgres://postgres:postgres@localhost:5432/arms python manage.py test

While the tests run, what would reach outside them is off: Poro AI's background writer (it calls Ollama), the deploy
hook that retrains the forecaster, Google account binding, the page cache, and the shared file cache that the
development server also uses (a memory cache instead). Emails go to Django's memory outbox (mail.outbox).
"""
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test.runner import DiscoverRunner
from django.test.utils import override_settings

LOCAL_HOSTS = {'', 'localhost', '127.0.0.1', '::1'}

TEST_SETTINGS = {
    'CACHES': {
        'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'arms-tests'},
        'local': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'arms-tests-local'},
    },
    'PAGE_CACHE_ENABLED': False,
    'VERCEL_DEPLOY_HOOK_URL': '',
    'GOOGLE_BINDING_REQUIRED': False,
    'PASSWORD_HASHERS': ['django.contrib.auth.hashers.MD5PasswordHasher'],     # test accounts only: fast to hash
}


def check_local(databases):
    """Raise unless every database of the settings' DATABASES mapping is on this machine."""
    for alias, db in databases.items():
        host = (db.get('HOST') or '').strip().lower()
        if host not in LOCAL_HOSTS:
            raise ImproperlyConfigured(
                f'Tests run only on a PostgreSQL on this machine, and the "{alias}" database is on another host. '
                'Running them there would create and drop a test database on that server. Set DATABASE_URL to a local '
                'database for the run, e.g. DATABASE_URL=postgres://postgres:postgres@localhost:5432/arms '
                '(see core/testing.py).')


class LocalDatabaseRunner(DiscoverRunner):
    """Django's runner, refusing any database that is not local and with the outside world switched off."""

    def setup_test_environment(self, **kwargs):
        check_local(settings.DATABASES)                  # before anything is discovered, created or migrated
        super().setup_test_environment(**kwargs)
        self._overrides = override_settings(**TEST_SETTINGS, PORO_AI={**settings.PORO_AI, 'ENABLED': False})
        self._overrides.enable()

    def teardown_test_environment(self, **kwargs):
        self._overrides.disable()
        super().teardown_test_environment(**kwargs)
