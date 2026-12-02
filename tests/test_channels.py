"""Channel adapters: raw payload -> NormalizedInquiry."""

import json
from pathlib import Path

import pytest

from recruit_intake.integrations.gmail import parse_gmail
from recruit_intake.integrations.webform import EmptySubmission, normalize_webform
from recruit_intake.integrations.whatsapp import parse_whatsapp

FIXTURES = Path(__file__).parent / "fixtures"


class TestWebform:
    def test_accepts_common_field_names(self):
        inq = normalize_webform(
            {
                "your-name": "Ana Silva",
                "your-email": "ana@acme.co.uk",
                "company_name": "Acme",
                "your-message": "Hi",
            }
        )
        assert inq.contact.name == "Ana Silva"
        assert inq.contact.email == "ana@acme.co.uk"
        assert inq.contact.company == "Acme"
        assert inq.body == "Hi"

    def test_uses_form_submission_id_when_present(self):
        assert normalize_webform({"message": "x", "submission_id": "abc"}).external_id == "abc"

    def test_same_content_gets_same_id(self):
        a = normalize_webform({"email": "A@x.com", "message": "Need 3 drivers"})
        b = normalize_webform({"email": "a@x.com", "message": "Need 3 drivers", "page": "/contact"})
        assert a.external_id == b.external_id

    def test_empty_submission_rejected(self):
        with pytest.raises(EmptySubmission):
            normalize_webform({"name": "Bob", "message": "  "})


class TestWhatsApp:
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "contacts": [{"wa_id": "447700900123", "profile": {"name": "Priya"}}],
                            "messages": [
                                {
                                    "id": "wamid.1",
                                    "from": "447700900123",
                                    "type": "text",
                                    "text": {"body": "Hi, I'm looking for warehouse work"},
                                },
                                {
                                    "id": "wamid.2",
                                    "from": "447700900123",
                                    "type": "document",
                                    "document": {"caption": "My CV"},
                                },
                            ],
                        }
                    },
                    {"value": {"statuses": [{"id": "wamid.0", "status": "read"}]}},
                ]
            }
        ]
    }

    def test_parses_messages_and_ignores_statuses(self):
        inquiries = parse_whatsapp(self.payload)
        assert [i.external_id for i in inquiries] == ["wamid.1", "wamid.2"]
        first = inquiries[0]
        assert first.contact.name == "Priya"
        assert first.contact.phone == "+447700900123"
        assert first.thread_ref == "447700900123"
        assert inquiries[1].body == "[document attached] My CV"

    def test_accepts_n8n_trigger_item(self):
        # n8n's WhatsApp Trigger emits each change.value as an item
        value = self.payload["entry"][0]["changes"][0]["value"]
        assert [i.external_id for i in parse_whatsapp(value)] == ["wamid.1", "wamid.2"]


def gmail_item(**overrides):
    item = json.loads((FIXTURES / "gmail_employer.json").read_text())
    return {**item, **overrides}


class TestGmail:
    def test_reply_strips_quoted_thread(self):
        inq = parse_gmail(gmail_item())
        assert inq is not None
        assert inq.external_id == inq.thread_ref == "18c2f4a9b7e1d001"  # Gmail id: dedupe key + reply target
        assert inq.contact.email == "dan.okafor@northwind.example"
        assert inq.contact.name == "Dan Okafor"
        assert inq.subject == "Temporary staff"
        assert "forklift drivers" in inq.body and "Previous message" not in inq.body
        assert inq.raw["message_id"] == "<abc123@mail.northwind.example>"

    def test_html_only_mail(self):
        inq = parse_gmail(gmail_item(text="", html="<p>Hello <b>there</b></p><style>p{}</style>"))
        assert inq is not None and inq.body == "Hello there"

    def test_ignores_automated_and_own_mail(self):
        auto = gmail_item(headers={"auto-submitted": "Auto-Submitted: auto-replied"})
        newsletter = gmail_item(headers={"list-unsubscribe": "List-Unsubscribe: <mailto:u@news.example>"})
        assert parse_gmail(auto) is None
        assert parse_gmail(newsletter) is None
        assert parse_gmail(gmail_item(), own_address="Dan.Okafor@northwind.example") is None

    def test_simplified_items_are_rejected(self):
        with pytest.raises(ValueError, match="Simplify"):
            parse_gmail({"snippet": "hi"})


def test_classifier_fixtures_are_valid():
    from recruit_intake.schemas import Classification, NormalizedInquiry

    cases = json.loads((FIXTURES / "inquiries.json").read_text())
    for case in cases:
        NormalizedInquiry.model_validate(case["inquiry"])
        assert set(case["expect"]) <= set(Classification.model_fields), case["name"]
