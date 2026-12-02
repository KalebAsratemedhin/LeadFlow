"""External clients, built once at startup. Tests construct this with fakes."""

from dataclasses import dataclass

from .classifier import Classifier, GeminiClassifier, StubClassifier
from .config import Settings
from .n8n import N8nClient


@dataclass
class Services:
    settings: Settings
    classifier: Classifier
    n8n: N8nClient

    async def close(self) -> None:
        for client in (self.classifier, self.n8n):
            close = getattr(client, "close", None)
            if close is not None:
                await close()


def build_services(s: Settings) -> Services:
    classifier: Classifier
    if s.ai_provider == "stub":
        classifier = StubClassifier()
    else:
        classifier = GeminiClassifier(s.gemini_api_key.get_secret_value(), s.gemini_model)
    return Services(
        settings=s,
        classifier=classifier,
        n8n=N8nClient(s.n8n_send_reply_url, s.n8n_route_url, s.n8n_webhook_secret.get_secret_value()),
    )
