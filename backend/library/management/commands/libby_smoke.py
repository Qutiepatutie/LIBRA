import time

from django.core.management.base import BaseCommand, CommandError

from library.libby import config, llm

SMOKE_BUDGET_SECONDS = 30


class Command(BaseCommand):
    help = "Manual check with the real OpenAI key: one chat round and one embedding call (spec 12.3). Not run by tests."

    def handle(self, *args, **options):
        cfg = config.get_config()
        if not cfg.openai_api_key:
            raise CommandError("libby_smoke failed: OPENAI_API_KEY is not set")

        try:
            rounds = llm.stream_round(
                [{"role": "user", "content": "Reply with OK."}], [],
                deadline=time.monotonic() + SMOKE_BUDGET_SECONDS,
            )
            try:
                while True:
                    next(rounds)
            except StopIteration as stop:
                result = stop.value
            embedded = llm.embed(["Libby smoke test"])
        except llm.LLMError as exc:
            # Only the code is shown: SDK messages can echo request details.
            raise CommandError(f"libby_smoke failed: {exc.code}") from None

        text = " ".join(result.text.split())[:80]
        usage = result.usage
        self.stdout.write(
            f"chat_model={cfg.chat_model} text={text} input_tokens={usage.input_tokens} "
            f"output_tokens={usage.output_tokens} reasoning_tokens={usage.reasoning_tokens}"
        )
        self.stdout.write(f"embed_model={cfg.embed_model} dims={len(embedded.vectors[0])}")
