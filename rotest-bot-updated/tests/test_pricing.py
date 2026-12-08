import pytest

from rotest.pricing import (
    PriceConfig,
    PricingError,
    assert_volunteer_is_free,
    calculate_total,
    validate_per_tester_payment,
    validate_tester_count,
    volunteer_breakdown,
)


def test_volunteer_is_always_free():
    b = volunteer_breakdown()
    assert b.total == 0
    assert b.instant_fee == 0
    assert b.mod_list_fee == 0
    assert b.per_tester_payment == 0
    assert_volunteer_is_free()
    with pytest.raises(PricingError, match="remain free"):
        assert_volunteer_is_free(instant=True)
    with pytest.raises(PricingError, match="remain free"):
        assert_volunteer_is_free(mod_list=True)
    with pytest.raises(PricingError, match="remain free"):
        assert_volunteer_is_free(per_tester_payment=100)
    with pytest.raises(PricingError, match="remain free"):
        calculate_total(5, 100, instant=True, test_type="volunteer")


def test_paid_tester_count_bounds():
    assert validate_tester_count(5) == 5
    assert validate_tester_count(20) == 20
    with pytest.raises(PricingError, match="between 5 and 20"):
        validate_tester_count(4)
    with pytest.raises(PricingError, match="between 5 and 20"):
        validate_tester_count(21)
    with pytest.raises(PricingError, match="integer"):
        validate_tester_count(5.0)  # type: ignore[arg-type]
    with pytest.raises(PricingError, match="integer"):
        validate_tester_count(True)  # type: ignore[arg-type]


def test_min_payment_is_100():
    assert validate_per_tester_payment(100) == 100
    assert validate_per_tester_payment(250) == 250
    with pytest.raises(PricingError, match="100"):
        validate_per_tester_payment(99)
    with pytest.raises(PricingError, match="integer"):
        validate_per_tester_payment(100.0)  # type: ignore[arg-type]


def test_paid_fees_and_total():
    base = calculate_total(5, 100)
    assert base.tester_subtotal == 500
    assert base.instant_fee == 0
    assert base.mod_list_fee == 0
    assert base.total == 500

    instant = calculate_total(10, 150, instant=True)
    assert instant.tester_subtotal == 1500
    assert instant.instant_fee == 500
    assert instant.total == 2000

    both = calculate_total(20, 100, instant=True, mod_list=True)
    assert both.mod_list_fee == 500
    assert both.instant_fee == 500
    assert both.tester_subtotal == 2000
    assert both.total == 3000


def test_mod_list_only_when_enabled():
    cfg = PriceConfig(mod_list_enabled=False)
    with pytest.raises(PricingError, match="only when enabled"):
        calculate_total(5, 100, mod_list=True, cfg=cfg)
    ok = calculate_total(5, 100, cfg=cfg)
    assert ok.total == 500


def test_private_uses_separate_config():
    cfg = PriceConfig(
        min_testers=1,
        max_testers=10,
        min_payment=50,
        instant_fee=0,
        mod_list_fee=250,
        mod_list_enabled=True,
    )
    result = calculate_total(1, 50, mod_list=True, cfg=cfg, test_type="private")
    assert result.tester_subtotal == 50
    assert result.mod_list_fee == 250
    assert result.total == 300
    with pytest.raises(PricingError):
        calculate_total(11, 50, cfg=cfg, test_type="private")


def test_vip_rules_plus_1000_fee():
    from rotest.config import VipTestConfig

    cfg = VipTestConfig().price_config()
    assert (cfg.min_testers, cfg.max_testers, cfg.min_payment) == (3, 10, 750)
    assert cfg.instant_fee == 0  # Instant is free inside VIP
    assert cfg.mod_list_fee == 500
    assert cfg.type_fee == 1000
    result = calculate_total(3, 750, instant=True, mod_list=True, cfg=cfg, test_type="vip")
    assert result.instant_fee == 0
    assert result.type_fee == 1000
    assert result.tester_subtotal == 2250
    assert result.total == 3750
    paid = calculate_total(5, 100, instant=True, mod_list=True, test_type="paid")
    assert paid.type_fee == 0
    assert paid.total == 1500
