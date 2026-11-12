# Task 13 Builder notes (carried items)

1. Req 4.6: the Kiro backend does not clear pending_permissions on cancel. The Agent_Gateway must handle pending permission requests on cancel (Req 9.9), and this needs a unit test in tests/unit/python/.
2. validate_trusted_tools is not yet called from projects.py. Req 3.4 requires the call at Project save or in the Agent_Gateway, with a unit test.
