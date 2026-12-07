"""AI layer: strict schema, redaction, grounding (anti-hallucination) and provider error handling. No network is used."""
import json
from decimal import Decimal

import httpx
import pytest

from app.ai import LLMError, LLMExtraction, LLMOutputError
from app.ai.grounding import merge
from app.ai.providers import AnthropicExtractor, OpenAICompatibleExtractor, parse_llm_json, redact
from app.config import get_settings
from app.ocr import OCRLine
from app.services.extraction import extract_candidate, suggest_category_name

TEXT = "Paid to Bisleri\n₹460\nPayment successful\n2 Nov 2026, 2:30 pm\nUPI transaction ID\n412345678901\nPaid via Google Pay"


def lines(text):
    return [OCRLine(text=t, conf=95.0, height=60 if t.startswith("₹") else 30) for t in text.splitlines()]


def base():
    return extract_candidate(lines(TEXT))


def test_rules_extract_appendix_b_style_fields():
    c = base()
    assert str(c.amount) == "460.00" and c.transaction_date.startswith("2026-11-02") and c.direction_candidate == "DEBIT"
    assert c.counterparty == "Bisleri" and c.provider_transaction_id == "412345678901" and c.reference_id is None and c.payment_mode == "Google Pay"


def test_amount_prefers_payment_block_over_phonepe_ui_noise():
    c = extract_candidate(lines("""Contact PhonePe Support 999
Offers and cashback 250
Paid to
Ravi Kumar
₹460.00
Payment successful
2 Nov 2026, 2:30 pm
UPI transaction ID 412345678901
Paid via PhonePe"""))
    assert c.amount == Decimal("460.00")
    assert c.counterparty == "Ravi Kumar"
    assert c.direction_candidate == "DEBIT"
    assert c.evidence["amount"] == "₹460.00"


def test_amount_date_party_and_direction_from_merged_ocr_lines():
    c = extract_candidate(lines("""Transaction Successful
03:11 pm on 06 Dec 2026
Paid to
we Naveen Beta 2120
₹120
Debited from XXXXX3325
UTR: 334216337405"""))
    assert c.amount == Decimal("120.00")
    assert c.transaction_date == "2026-12-06T15:11:00" and c.time_known
    assert c.counterparty == "Naveen Beta"
    assert c.direction_candidate == "DEBIT"
    assert c.field_confidence["counterparty"] <= 0.7
    assert "counterparty" not in c.conflicts


def test_generic_currency_and_date_formats_keep_unknown_direction_unknown():
    c = extract_candidate(lines("""Amount INR 1,250.50
6 December 2026
Reference: 123456789012
Transfer complete"""))
    assert c.amount == Decimal("1250.50")
    assert c.transaction_date == "2026-12-06"
    assert c.direction_candidate == "UNKNOWN"


def test_date_split_across_ocr_lines_is_recovered():
    c = extract_candidate(lines("Completed at 03:11 pm on 06 Dec\n2026\nReference 123456789012"))
    assert c.transaction_date == "2026-12-06T15:11:00"
    assert c.time_known


def test_transaction_time_is_chosen_near_date_not_status_bar_clock():
    c = extract_candidate(lines("2:53 status bar 02:59 pm on 06 Dec 2026"))
    assert c.transaction_date == "2026-12-06T14:59:00"


def test_currency_glyph_scale_disagreement_is_flagged_for_manual_review():
    c = extract_candidate(lines("""Paid to
Naveen Beta Z600
A © ¥ 6
Debited from
+91 eeeee 08497
600"""))
    assert "600.00" in c.amount_candidates
    assert "amount" in c.conflicts
    assert c.field_confidence["amount"] <= 0.45


def test_transport_counterparty_and_references_are_reviewable():
    c = extract_candidate(lines("""Paid to Telangana State Road Transport Corporation
₹250
23-05-2026
UTR: 111122223333
PhonePe transaction ID: 999988887777
Paid via PhonePe"""))
    assert c.counterparty == "Telangana State Road Transport Corporation"
    assert suggest_category_name(c.counterparty, c.direction_candidate) == "Transport"
    assert c.transaction_date == "2026-05-23"
    assert c.reference_id == "111122223333"
    assert c.provider_transaction_id == "999988887777"
    assert "reference_id" not in c.conflicts


def test_ambiguous_numeric_date_is_flagged_for_confirmation():
    c = extract_candidate(lines("Paid to TSRTC\n₹250\n05-12-2026"))
    assert c.transaction_date == "2026-12-05"  # configured DMY candidate
    assert "transaction_date" in c.conflicts
    assert c.field_confidence["transaction_date"] <= 0.45


def test_unknown_values_stay_null():
    c = extract_candidate(lines("Thank you\nHave a nice day"))
    assert c.amount is None and c.transaction_date is None and c.direction_candidate == "UNKNOWN" and c.counterparty is None and c.reference_id is None


def test_redaction_masks_pii_but_keeps_payment_facts():
    out = redact("Ravi 9876543210 ravi.k@okaxis a@b.com 123456789012345 UPI 412345678901 ₹460 2 Nov 2026")
    assert "9876543210" not in out and "ravi.k" not in out and "a@b.com" not in out and "123456789012345" not in out
    assert "412345678901" in out and "₹460" in out and "2 Nov 2026" in out


def test_schema_rejects_garbage():
    with pytest.raises(LLMOutputError):
        parse_llm_json("I cannot help with that")
    with pytest.raises(LLMOutputError):
        parse_llm_json(json.dumps({"amount": "four hundred"}))
    ok = parse_llm_json('Sure! {"amount": "1,234.50", "direction_candidate": "DEBIT", "field_confidence": {"amount": 4}}')
    assert ok.amount == "1234.50" and ok.field_confidence["amount"] == 1.0


def test_hallucinated_values_are_discarded():
    llm = LLMExtraction(amount="999.00", transaction_date="2026-01-01", counterparty="Totally Invented Ltd", reference_id="ZZZ999", direction_candidate="DEBIT")
    c = merge(base(), llm, TEXT)
    assert str(c.amount) == "460.00" and c.transaction_date.startswith("2026-11-02") and c.counterparty == "Bisleri" and c.provider_transaction_id == "412345678901"
    assert not c.conflicts
    assert sum("does not appear in the evidence" in w for w in c.warnings) >= 2  # amount + date (rules already own counterparty/reference)


def test_grounded_disagreement_forces_manual_review():
    llm = LLMExtraction(amount="460.00", direction_candidate="CREDIT")
    c = merge(base(), llm, TEXT)
    assert "direction_candidate" in c.conflicts  # rules say DEBIT, model says CREDIT


def test_grounded_llm_fills_gap_with_capped_confidence():
    text = "Rent\n₹12,500\n3 Nov 2026"
    rules = extract_candidate(lines(text))
    llm = LLMExtraction(counterparty="Rent", direction_candidate="DEBIT", field_confidence={"direction_candidate": 0.99})
    c = merge(rules, llm, text)
    assert c.direction_candidate == "DEBIT" and c.field_confidence["direction_candidate"] <= 0.75


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    monkeypatch.setenv("OPENAI_MODEL", "some-model")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def client_returning(status, payload=None, exc=None):
    def handler(request: httpx.Request):
        if exc:
            raise exc
        assert "sk-test-not-real" in json.dumps(dict(request.headers))  # key travels only in headers
        return httpx.Response(status, json=payload or {})

    return httpx.Client(transport=httpx.MockTransport(handler))


GOOD = '{"amount":"460.00","transaction_date":"2026-11-02","direction_candidate":"DEBIT","counterparty":"Bisleri"}'


def test_anthropic_adapter_success_and_errors(keys):
    ok = AnthropicExtractor(client_returning(200, {"content": [{"type": "text", "text": GOOD}]})).extract(TEXT)
    assert ok.amount == "460.00" and ok.direction_candidate == "DEBIT"
    with pytest.raises(LLMError) as e:
        AnthropicExtractor(client_returning(503)).extract(TEXT)
    assert e.value.transient
    with pytest.raises(LLMError) as e:
        AnthropicExtractor(client_returning(401)).extract(TEXT)
    assert not e.value.transient
    with pytest.raises(LLMError) as e:
        AnthropicExtractor(client_returning(200, exc=httpx.ReadTimeout("slow"))).extract(TEXT)
    assert e.value.transient
    with pytest.raises(LLMOutputError):
        AnthropicExtractor(client_returning(200, {"content": [{"type": "text", "text": "no json"}]})).extract(TEXT)


def test_openai_compatible_adapter(keys):
    ok = OpenAICompatibleExtractor(client_returning(200, {"choices": [{"message": {"content": GOOD}}]})).extract(TEXT)
    assert ok.counterparty == "Bisleri"
    with pytest.raises(LLMOutputError):
        OpenAICompatibleExtractor(client_returning(200, {"unexpected": 1})).extract(TEXT)


def test_missing_key_is_a_clear_nontransient_error(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    get_settings.cache_clear()
    with pytest.raises(LLMError) as e:
        AnthropicExtractor()
    assert not e.value.transient and "ANTHROPIC_API_KEY" in str(e.value)
    get_settings.cache_clear()
