from ledgerline.config import Settings, get_settings, load_settings


def test_defaults_come_from_settings_toml():
    settings = get_settings()
    assert settings.payment_terms_days == 30
    assert settings.invoice_prefix == "INV"
    assert settings.default_currency == "USD"
    assert settings.tax_region == "US-NY"


def test_env_override_is_coerced_to_the_default_type():
    settings = load_settings(env={"LEDGERLINE_BILLING_PAYMENT_TERMS_DAYS": "15"})
    assert settings.payment_terms_days == 15
    assert settings.invoice_prefix == "INV"


def test_env_can_introduce_a_new_section_and_ignores_other_variables():
    settings = load_settings(env={"LEDGERLINE_LOGGING_LEVEL": "debug", "HOME": "/tmp"})
    assert settings.get("logging", "level") == "debug"
    assert "home" not in settings.raw


def test_missing_file_falls_back_to_builtin_defaults(tmp_path):
    settings = load_settings(path=tmp_path / "missing.toml", env={})
    assert settings == Settings(raw={})
    assert settings.payment_terms_days == 30
    assert settings.section("nope") == {}
