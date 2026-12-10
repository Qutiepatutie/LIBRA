import json
import time

from django.core.management.base import BaseCommand, CommandError

from library.libby import config, llm, tools

SMOKE_BUDGET_SECONDS = 30
CANNED_TOOL_RESULT = "<policy_text>[]</policy_text>"
FORCED_TOOL = "search_policies"


def _run_round(input_items, tool_list, **kwargs):
    """Drive one stream_round to its result."""
    rounds = llm.stream_round(input_items, tool_list, deadline=time.monotonic() + SMOKE_BUDGET_SECONDS, **kwargs)
    try:
        while True:
            next(rounds)
    except StopIteration as stop:
        return stop.value


class Command(BaseCommand):
    help = (
        "Manual check with the real OpenAI key (spec 12.3): a chat round, the real strict tool schemas with a "
        "forced tool call and a stateless second round, and an embedding call. Not run by tests."
    )

    def handle(self, *args, **options):
        cfg = config.get_config()
        if not cfg.openai_api_key:
            raise CommandError("libby_smoke failed: OPENAI_API_KEY is not set")

        try:
            result = _run_round([{"role": "user", "content": "Reply with OK."}], [])
            contract = self._check_tool_contract()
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
        self.stdout.write(
            f"tools_contract=ok forced_tool={FORCED_TOOL} input_tokens={contract.input_tokens} "
            f"output_tokens={contract.output_tokens}"
        )
        self.stdout.write(f"embed_model={cfg.embed_model} dims={len(embedded.vectors[0])}")

    def _check_tool_contract(self):
        """What the fakes hide: strict tool schemas accepted, and output items re-sent statelessly."""
        prompt = [{"role": "user", "content": "Look up the LRC lending rules."}]
        first = _run_round(prompt, tools.SCHEMAS, tool_choice={"type": "function", "name": FORCED_TOOL})
        call = next((c for c in first.function_calls if c.name == FORCED_TOOL), None)
        if call is None:
            raise CommandError("libby_smoke failed: no_tool_call")
        try:
            if not isinstance(json.loads(call.arguments), dict):
                raise ValueError
        except ValueError:
            raise CommandError("libby_smoke failed: bad_tool_arguments") from None
        follow_up = prompt + first.output_items + [
            {"type": "function_call_output", "call_id": call.call_id, "output": CANNED_TOOL_RESULT}
        ]
        second = _run_round(follow_up, tools.SCHEMAS, tool_choice="none")
        if second.status != "completed":
            raise CommandError(f"libby_smoke failed: {second.status}")
        total = llm.Usage()
        total.add(first.usage)
        total.add(second.usage)
        return total
