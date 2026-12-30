"""A real server must refuse to start with the default or a short SESSION_SECRET."""

import pytest

from app.settings import Settings

STRONG = "x" * 43


@pytest.mark.parametrize("app_env,env", [("railway", ""), ("aws", ""), ("production", ""), ("local", "production")])
@pytest.mark.parametrize("secret", ["change-me", "", "short-secret"])
def test_deployed_refuses_weak_secret(app_env, env, secret):
    s = Settings(_env_file=None, app_env=app_env, env=env, session_secret=secret)
    with pytest.raises(RuntimeError, match="SESSION_SECRET"):
        s.validate_session_secret()


@pytest.mark.parametrize("app_env", ["railway", "aws", "production"])
def test_deployed_accepts_strong_secret(app_env):
    Settings(_env_file=None, app_env=app_env, session_secret=STRONG).validate_session_secret()


@pytest.mark.parametrize("app_env", ["local", "test"])
def test_laptop_and_tests_allow_default(app_env):
    Settings(_env_file=None, app_env=app_env, session_secret="change-me").validate_session_secret()
