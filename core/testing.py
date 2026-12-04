"""The test runner (settings.TEST_RUNNER): tests run on a PostgreSQL on this machine only, never on the shared one.

`manage.py test` creates a database next to the one DATABASE_URL names (test_<name>) and drops it at the end. Pointed
at the Supabase database that would happen on the live server, so this runner stops before anything else unless every
database in the settings is local: localhost, 127.0.0.1, ::1 or a socket. GitHub Actions runs the tests against its
own PostgreSQL service on localhost (.github/workflows/ci.yml). On a computer whose .env points at Supabase, give a
local database for the run; the environment wins over .env:

    DATABASE_URL=postgres://postgres:postgres@localhost:5432/arms python manage.py test

The test database is built from the models as they are now, not by replaying the migrations: the academics history
cannot build an empty database (0003 and 0004 create tables that 0001 already creates; the live database has them all
recorded as applied). No migration carries data, so the tables are the same. CI checks with `makemigrations --check`
that no model change is missing its migration.

When the suite needs the database, the two demo schools of `manage.py seed_demo` are built in it once, before the
first test: ARMS Demo National High School (four quarters, DepEd Order No. 8, s. 2015) and ARMS Demo Three-Term High
School (three terms, DepEd Order No. 015, s. 2026), each with every role. Each test's own changes are rolled back.

While the tests run, what would reach outside them is off: Poro AI's background writer (it calls Ollama), the deploy
hook that retrains the forecaster, Google account binding, the page cache, and the shared file cache that the
development server also uses (a memory cache instead). Emails go to Django's memory outbox (mail.outbox).
"""
import io
import os
import secrets

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.test.runner import DiscoverRunner
from django.test.utils import override_settings

LOCAL_HOSTS = {'', 'localhost', '127.0.0.1', '::1'}


class _NoMigrations:
    """MIGRATION_MODULES for every app: none, so the test database is created from the models."""

    def __contains__(self, app_label):
        return True

    def __getitem__(self, app_label):
        return None


TEST_SETTINGS = {
    'CACHES': {
        'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'arms-tests'},
        'local': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'arms-tests-local'},
    },
    'MIGRATION_MODULES': _NoMigrations(),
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

    def setup_databases(self, **kwargs):
        check_local(settings.DATABASES)
        old_config = super().setup_databases(**kwargs)
        if old_config:                                   # the suite has database tests: build the demo schools once
            # the demo accounts' password in the test database only (never the one in .env, which is not written)
            os.environ['DEMO_PASSWORD'] = 'Test-' + secrets.token_urlsafe(12)
            out = io.StringIO()
            call_command('seed_demo', stdout=out)
            call_command('seed_demo', '--trimestral', stdout=out)
        return old_config

    def teardown_test_environment(self, **kwargs):
        self._overrides.disable()
        super().teardown_test_environment(**kwargs)
