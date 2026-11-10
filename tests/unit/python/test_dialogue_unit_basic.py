import asyncio
from types import SimpleNamespace as NS

from capme.hitl.dialogue import Decision, DialogueState, DoubleConfirmation


class A:
    def __init__(self): self.sp = False; self.seq = 0; self.said = []
    async def say(self, t, k): self.said.append(k); return True
    def is_bot_speaking(self): return self.sp
    def current_turn_seq(self): return self.seq


class C:
    now = 0.0
    def monotonic(self): return self.now


def test_full_flow_and_late_second_yes_times_out():
    async def go():
        a, c = A(), C()
        d = DoubleConfirmation(NS(proposal_id="p", target_resource="r", state_before="b", state_after="x"), a, c)
        await d.start(); await d.on_bot_stopped("p:req")
        await d.on_transcript_answer(Decision.APPROVE, NS(turn_seq=1, during_bot=False))
        a.seq = 1; await d.on_bot_stopped("p:readback")
        c.now = 61
        await d.on_transcript_answer(Decision.APPROVE, NS(turn_seq=2, during_bot=False))
        assert d.state is DialogueState.TIMED_OUT
    asyncio.run(go())
