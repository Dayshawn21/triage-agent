import anthropic
import triage

calls = 0

class FakeMessages:
    def create(self, **kwargs):
        global calls
        calls += 1
        raise anthropic.APIConnectionError(request=None)

class FakeClient:
    messages = FakeMessages()

triage.client = FakeClient()    # every call to Claude fails

tickets = [{"id": n, "type": "bug", "subject": "Export button does nothing",
            "description": "Nothing happens."} for n in range(1, 11)]
triage.run_once("prompt", tickets, {}, False, tickets)
print("Calls to Claude:", calls)
